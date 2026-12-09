"""The label PDF (labels.render): the codes decoded back from the page, the page size and count,
the same bytes for the same labels, and the text exactly as written or the record's own code in
its place. The PDF is read with pypdfium2 and its codes decoded with zxing-cpp."""

import math
import re
import time
from decimal import Decimal

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
import pytest
import zxingcpp

from accessions.specimen_selectors import accession_specimens
from animals.models import Animal
from catalog.models import SpecimenType
from labels import layout, render
from labels.content import LabelContent, content
from labels.layout import MM, LabelTooSmall, Stock

# Ruled (Question 1): the codes are drawn in whole dots of a 203 dpi printer, so 2 x 1 inch stock
# holds a laboratory's identifiers with no prefix (SHORT was AB26-000001-01), and the longest
# identifier (LONG, a four-letter prefix) needs 58.1 mm: LONG_SIZES are the sizes for it.
SHORT = "26-000001-1"
LONG = layout.SAMPLE_IDENTIFIER  # WXYZ26-000123-99
SIZES = ("50.8x25.4", "57x32", "101.6x50.8")
LONG_SIZES = ("63.5x25.4", "76.2x31.8", "101.6x50.8")
DPI = 600


def stock(text):
    width, height = text.split("x")
    return Stock(Decimal(width), Decimal(height))


def label(code=SHORT, animal="Rex · AN-000001", specimen_type="Serum", **extra):
    return LabelContent(1, code, animal, specimen_type, **extra)


def lines(page):
    return page.get_textpage().get_text_range().split("\r\n")


def codes(page):
    image = page.render(scale=DPI / 72).to_pil()
    return {(found.format.name, found.text) for found in zxingcpp.read_barcodes(image)}


def document(labels, size="50.8x25.4", **extra):
    data = render.pdf(labels, stock(size), **extra)
    return data, pdfium.PdfDocument(data)


# --- The codes ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "size"),
    [*((SHORT, size) for size in SIZES), *((LONG, size) for size in LONG_SIZES)],
)
def test_both_codes_decode_to_the_identifier_and_nothing_else(size, code):
    _data, pdf = document([label(code, animal="Zoë Brontë · AN-000001")], size)
    assert codes(pdf[0]) == {("QRCode", code), ("Code128", code)}


def test_the_codes_hold_no_name_and_no_address_even_when_the_label_names_the_animal():
    _data, pdf = document([label(LONG, animal="Zoë Brontë · AN-000123")], "101.6x50.8")
    found = codes(pdf[0])
    assert {text for _format, text in found} == {LONG}
    assert not any("Zo" in text or "http" in text or "/" in text for _f, text in found)


def test_each_page_of_each_label_decodes_to_its_own_identifier():
    # Ruled (Question 1): identifiers with no prefix on 2 x 1 inch stock (were AB26-00000n-01).
    first, second = label("26-000001-1"), label("26-000002-1")
    _data, pdf = document([first, second], copies=2)
    assert [codes(pdf[index]) for index in range(4)] == [
        {("QRCode", "26-000001-1"), ("Code128", "26-000001-1")},
        {("QRCode", "26-000001-1"), ("Code128", "26-000001-1")},
        {("QRCode", "26-000002-1"), ("Code128", "26-000002-1")},
        {("QRCode", "26-000002-1"), ("Code128", "26-000002-1")},
    ]


def test_the_codes_are_drawn_inside_the_page_with_their_quiet_zones_light():
    # Ruled (Question 1): LONG on 63.5 x 25.4 (2.5 x 1 inches; was 50.8 x 25.4).
    _data, pdf = document([label(LONG)], "63.5x25.4")
    image = pdf[0].render(scale=DPI / 72).to_pil().convert("L")
    width, height = image.size
    plan = layout.plan(stock("63.5x25.4"), LONG)
    per_mm = DPI / 25.4
    # The margin where thermal printers may not print is all white.
    margin = int(layout.MARGIN * 0.9 * per_mm)
    for box in (
        (0, 0, width, margin),
        (0, height - margin, width, height),
        (0, 0, margin, height),
        (width - margin, 0, width, height),
    ):
        assert image.crop(box).getextrema()[0] == 255, box
    # The ten modules left and right of the bars are light, and the bars themselves are dark.
    row = height - int((plan.bar_y + plan.bar_height / 2) * per_mm)
    left = int((plan.bar_x - plan.bar_module * layout.BAR_QUIET * 0.9) * per_mm)
    right = int((plan.bar_x + (len(plan.bars) + layout.BAR_QUIET * 0.9) * plan.bar_module) * per_mm)
    assert min(image.getpixel((x, row)) for x in range(left, int(plan.bar_x * per_mm) - 2)) == 255
    assert min(image.getpixel((x, row)) for x in range(right - 2, width)) == 255
    assert (
        min(
            image.getpixel((x, row))
            for x in range(int(plan.bar_x * per_mm), int(plan.bar_x * per_mm) + 10)
        )
        == 0
    )


# --- Pages -------------------------------------------------------------------------------------


@pytest.mark.parametrize("size", [*SIZES, "45x20", "150x100"])
@pytest.mark.parametrize(("count", "copies"), [(1, 1), (1, 3), (3, 1), (2, 4), (3, 10)])
def test_one_page_per_label_and_copy_each_exactly_the_stock_size(size, count, copies):
    # Ruled (Question 1): identifiers with no prefix (were AB26-00000n-01).
    labels = [label(f"26-{number:06d}-1") for number in range(1, count + 1)]
    _data, pdf = document(labels, size, copies=copies)
    assert len(pdf) == count * copies
    wanted = (float(stock(size).width) * MM, float(stock(size).height) * MM)
    for page in pdf:
        assert page.get_size() == pytest.approx(wanted, abs=0.01)
        assert page.get_rotation() == 0


def test_copies_of_one_label_are_consecutive_in_the_order_given():
    # Ruled (Question 1): identifiers with no prefix (were AB26-00000n-01).
    labels = [label("26-000003-1"), label("26-000001-1"), label("26-000002-1")]
    _data, pdf = document(labels, copies=3)
    first_lines = [lines(page)[0] for page in pdf]
    assert first_lines == (["26-000003-1"] * 3 + ["26-000001-1"] * 3 + ["26-000002-1"] * 3)


def test_the_page_size_is_the_stock_in_points_for_a_non_metric_looking_size():
    _data, pdf = document([label()], "57.2x31.8")
    assert pdf[0].get_size() == pytest.approx((57.2 * 72 / 25.4, 31.8 * 72 / 25.4), abs=0.01)


def test_a_label_that_does_not_fit_refuses_the_whole_document_before_drawing():
    with pytest.raises(LabelTooSmall):
        render.pdf([label(), label("x" * 40)], stock("50.8x25.4"))
    with pytest.raises(LabelTooSmall):
        render.pdf([label()], stock("30x15"))
    with pytest.raises(LabelTooSmall):
        render.pdf([label("Zoë-1")], stock("101.6x50.8"))


def test_no_labels_make_a_valid_empty_request_that_does_not_crash_the_laid_out_list():
    assert render.laid_out([], stock("50.8x25.4")) == []


def test_laid_out_gives_each_label_its_plan_and_text():
    result = render.laid_out([label(SHORT), label(LONG)], stock("101.6x50.8"))
    assert [item[0].code for item in result] == [SHORT, LONG]
    assert all(plan.width == pytest.approx(101.6) for _l, plan, _t in result)
    assert all(text.identifier == item.code for item, _p, text in result)


# --- The same bytes for the same labels --------------------------------------------------------


def test_two_renders_of_the_same_labels_are_byte_identical_whatever_the_clock(monkeypatch):
    labels = [label(SHORT, "Zoë · AN-000001"), label(LONG)]
    # Ruled (Question 1): 63.5 x 31.8 holds LONG (was 57 x 32).
    first = render.pdf(labels, stock("63.5x31.8"), copies=2, title="Specimen labels ACC-1")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 400 * 86400)
    monkeypatch.setattr(time, "localtime", lambda *args: time.gmtime(real() + 400 * 86400))
    second = render.pdf(labels, stock("63.5x31.8"), copies=2, title="Specimen labels ACC-1")
    assert first == second


def test_the_creation_date_is_reportlabs_fixed_one_and_no_current_year_is_written():
    data, pdf = document([label()], title="Specimen labels ACC-1")
    assert re.findall(rb"/CreationDate \(([^)]*)\)", data) == [b"D:20000101000000+00'00'"]
    assert re.findall(rb"/ModDate \(([^)]*)\)", data) == [b"D:20000101000000+00'00'"]
    assert b"D:2000" in data
    year = str(time.gmtime().tm_year).encode()
    assert year not in data.split(b"%%EOF")[0].replace(b"20000101", b"")  # no clock reading
    metadata = pdf.get_metadata_dict()
    assert metadata["CreationDate"].startswith("D:2000")
    assert not metadata["CreationDate"].startswith(f"D:{year.decode()}")


def test_the_document_id_is_the_same_for_the_same_labels_and_the_info_names_no_person():
    first, pdf = document([label()], title="Specimen labels ACC-1")
    second, _pdf = document([label()], title="Specimen labels ACC-1")
    assert re.findall(rb"/ID\s*\[<([0-9a-f]+)><([0-9a-f]+)>\]", first) == re.findall(
        rb"/ID\s*\[<([0-9a-f]+)><([0-9a-f]+)>\]", second
    )
    metadata = pdf.get_metadata_dict()
    assert metadata["Title"] == "Specimen labels ACC-1"
    assert metadata["Author"] == "" and metadata["Subject"] == "" and metadata["Keywords"] == ""
    assert metadata["Creator"] == "OpenBGA Veterinary LIMS"
    assert b"/Author ()" in first


# --- The text ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "drawn"),
    [
        ("Zoë Brontë", "Zoë Brontë"),
        ("Zoe\u0308 Bronte\u0308", "Zoë Brontë"),  # decomposed comes back composed
        ("Ελένη", "Ελένη"),
        ("Шарик", "Шарик"),
        ("Łódź Ångström", "Łódź Ångström"),
    ],
)
@pytest.mark.parametrize("size", SIZES)
def test_a_name_in_a_script_the_font_has_comes_back_exactly_from_the_text_layer(
    size, written, drawn
):
    _data, pdf = document([label(animal=f"{written} · AN-000001")], size)
    text = "\r\n".join(lines(pdf[0]))
    assert text.replace("\r\n", " ").replace("  ", " ").startswith(SHORT)
    assert re.sub(r"\s+", " ", text) == re.sub(r"\s+", " ", f"{SHORT} {drawn} · AN-000001 Serum")


def test_the_text_layer_holds_the_identifier_the_animal_and_the_type_in_that_order():
    _data, pdf = document([label(animal="Rex · AN-000001", specimen_type="Whole blood, EDTA")])
    assert lines(pdf[0]) == [SHORT, "Rex · AN-000001", "Whole blood, EDTA"]


def test_a_long_name_wraps_onto_more_lines_and_loses_no_character():
    name = "Wolfgang Amadeus Mozart the Third of Salzburg"
    _data, pdf = document([label(animal=f"{name} · AN-000001")], "101.6x50.8")
    text = re.sub(r"\s+", " ", " ".join(lines(pdf[0])[1:-1]))
    assert text == f"{name} · AN-000001"


def test_a_word_wider_than_the_label_is_broken_between_characters_not_cut():
    name = "W" * 40
    _data, pdf = document([label(animal=name)], "101.6x50.8")
    rows = lines(pdf[0])
    assert rows[0] == SHORT and rows[-1] == "Serum"
    assert "".join(rows[1:-1]) == name
    assert len(rows) > 3


# --- Real specimens: what content() prints -----------------------------------------------------


@pytest.fixture
def specimen(add):
    return add()


def read(accession):
    return list(accession_specimens(accession))[0]


@pytest.mark.django_db
def test_a_specimens_label_says_its_identifier_the_animal_and_the_type(accession, specimen, rex):
    label_content = content(read(accession))
    assert label_content == LabelContent(
        specimen_id=specimen.pk,
        code=specimen.code,
        animal=f"Rex · {rex.number}",
        specimen_type="Serum",
    )
    assert label_content.details == (f"Rex · {rex.number}", "Serum")
    assert not label_content.name_left_out and not label_content.type_left_out
    _data, pdf = document([label_content])
    assert lines(pdf[0]) == [specimen.code, f"Rex · {rex.number}", "Serum"]
    assert codes(pdf[0]) == {("QRCode", specimen.code), ("Code128", specimen.code)}


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["Zoë Brontë", "Zoe\u0308 Bronte\u0308", "Ελένη", "Шарик"])
def test_a_name_the_font_draws_is_printed_with_the_animal_number(accession, specimen, rex, name):
    Animal.objects.filter(pk=rex.pk).update(name=name)
    label_content = content(read(accession))
    assert not label_content.name_left_out
    composed = {"Zoe\u0308 Bronte\u0308": "Zoë Brontë"}.get(name, name)
    assert label_content.animal == f"{composed} · {rex.number}"
    _data, pdf = document([label_content], "101.6x50.8")
    assert re.sub(r"\s+", " ", " ".join(lines(pdf[0]))) == (
        f"{specimen.code} {composed} · {rex.number} Serum"
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name",
    [
        "ポチ",  # Japanese: the font lacks it
        "犬",
        "שושנה",  # Hebrew
        "مرحبا",  # Arabic
        "Rex\u202e",  # right-to-left override
        "Re\u200dx",  # zero-width joiner
        "Re\u200bx",
        "Rex \u2066nope",
        "Re\tx",
    ],
)
def test_a_name_the_font_cannot_draw_as_written_prints_the_animal_number_instead(
    accession, specimen, rex, name
):
    Animal.objects.filter(pk=rex.pk).update(name=name)
    label_content = content(read(accession))
    assert label_content.name_left_out is True
    assert label_content.type_left_out is False
    assert label_content.animal == rex.number
    for size in SIZES:
        _data, pdf = document([label_content], size)
        text = "\r\n".join(lines(pdf[0]))
        assert lines(pdf[0]) == [specimen.code, rex.number, "Serum"]
        for character in name.strip():
            if not character.isascii() or not character.isprintable():
                assert character not in text  # no box, no question mark, no original character
        assert "Rex" not in text and "?" not in text and "�" not in text
        assert codes(pdf[0]) == {("QRCode", specimen.code), ("Code128", specimen.code)}


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["", "   ", " "])
def test_an_animal_without_a_name_prints_its_number_alone_and_is_not_left_out(
    accession, specimen, rex, name
):
    Animal.objects.filter(pk=rex.pk).update(name=name)
    label_content = content(read(accession))
    assert label_content.animal == rex.number
    assert label_content.name_left_out is False


@pytest.mark.django_db
@pytest.mark.parametrize("type_name", ["血清", "مصل", "סרום", "Serum\u200d", "Ser\u202eum"])
def test_a_specimen_type_whose_name_the_font_lacks_prints_its_code(
    accession, specimen, serum, type_name
):
    SpecimenType.objects.filter(pk=serum.pk).update(name=type_name)
    label_content = content(read(accession))
    assert label_content.type_left_out is True
    assert label_content.name_left_out is False
    assert label_content.specimen_type == "SERUM"
    _data, pdf = document([label_content])
    assert lines(pdf[0])[-1] == "SERUM"
    assert len(lines(pdf[0])) == 3


@pytest.mark.django_db
def test_a_specimen_type_with_a_blank_name_prints_its_code(accession, specimen, serum):
    SpecimenType.objects.filter(pk=serum.pk).update(name="  ")
    label_content = content(read(accession))
    assert label_content.type_left_out is True
    assert label_content.specimen_type == "SERUM"


@pytest.mark.django_db
def test_a_specimen_type_name_that_is_drawable_is_printed_as_written(accession, specimen, serum):
    SpecimenType.objects.filter(pk=serum.pk).update(name="  Sérum de chèvre  ")
    label_content = content(read(accession))
    assert label_content.specimen_type == "Sérum de chèvre"
    assert label_content.type_left_out is False


@pytest.mark.django_db
def test_an_animal_name_and_a_type_name_both_left_out_still_print_a_complete_label(
    accession, specimen, rex, serum
):
    Animal.objects.filter(pk=rex.pk).update(name="ポチ")
    SpecimenType.objects.filter(pk=serum.pk).update(name="שושנה")
    label_content = content(read(accession))
    assert (label_content.name_left_out, label_content.type_left_out) == (True, True)
    _data, pdf = document([label_content])
    assert lines(pdf[0]) == [specimen.code, rex.number, "SERUM"]


# --- At 203 dpi, on the smallest label size the settings accept (Question 1) -------------------


def printed(page, dpi=203):
    """`page` as a printer of `dpi` prints it: dots of exactly 1/dpi inch from the label's top left
    corner. (pypdfium2's render(scale) rounds the page up to whole pixels and stretches it to fill
    them, which no printer does.)"""
    scale = dpi / 72
    width, height = math.ceil(page.get_width() * scale), math.ceil(page.get_height() * scale)
    bitmap = pdfium.PdfBitmap.new_native(width, height, pdfium_raw.FPDFBitmap_BGR)
    bitmap.fill_rect((255, 255, 255, 255), 0, 0, width, height)
    matrix = pdfium_raw.FS_MATRIX(scale, 0, 0, -scale, 0, page.get_height() * scale)
    pdfium_raw.FPDF_RenderPageBitmapWithMatrix(
        bitmap, page, matrix, pdfium_raw.FS_RECTF(0, 0, width, height), 0
    )
    return bitmap.to_pil()


def smallest_accepted(prefix):
    """The narrowest, then the lowest, label size check_stock accepts for `prefix`."""
    width, height = Decimal("30.0"), Decimal("15.0")
    while True:
        try:
            layout.check_stock(Stock(width, Decimal("100")), prefix)
            break
        except LabelTooSmall:
            width += Decimal("0.1")
    while True:
        try:
            layout.check_stock(Stock(width, height), prefix)
            return Stock(width, height)
        except LabelTooSmall:
            height += Decimal("0.1")


@pytest.mark.parametrize("prefix", ["", "N", "AB", "ABC", "WXYZ"])
def test_both_codes_read_at_203_dpi_on_the_smallest_size_the_settings_accept(prefix):
    smallest = smallest_accepted(prefix)
    sample = layout.sample_identifier(prefix)
    data = render.pdf([label(sample, "Zoë Brontë · AN-000001", "Whole blood, EDTA")], smallest)
    page = pdfium.PdfDocument(data)[0]
    wanted = {("QRCode", sample), ("Code128", sample)}
    for image in (printed(page), page.render(scale=203 / 72).to_pil()):
        assert {(item.format.name, item.text) for item in zxingcpp.read_barcodes(image)} == wanted
    plan = layout.plan(smallest, sample)
    assert round(plan.bar_module / layout.DOT, 9) in (2, 3)
    assert round(plan.qr_module / layout.DOT, 9) >= 2
    for edge in (plan.bar_x, plan.qr_x, plan.height - plan.qr_top):
        assert edge / layout.DOT == pytest.approx(round(edge / layout.DOT), abs=1e-6)


@pytest.mark.parametrize(("prefix", "serial", "place"), [("", 1, 1), ("AB", 999_999, 99)])
@pytest.mark.parametrize("size", ["50.8x25.4", "57.2x31.8", "76.2x25.4", "101.6x50.8"])
def test_identifiers_that_fit_read_at_203_dpi(prefix, serial, place, size):
    code = f"{prefix}26-{serial:06d}-{place}"
    try:
        data = render.pdf([label(code)], stock(size))
    except LabelTooSmall:
        assert (prefix, size) == ("AB", "50.8x25.4")
        return
    page = pdfium.PdfDocument(data)[0]
    found = {(item.format.name, item.text) for item in zxingcpp.read_barcodes(printed(page))}
    assert found == {("QRCode", code), ("Code128", code)}
