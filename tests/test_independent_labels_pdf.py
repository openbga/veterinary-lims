"""Independent checks of the print endpoint and its generated PDF."""

import os
import re
import subprocess
import sys
import time
from ctypes import c_ushort  # noqa: F401  Ruled (L12): restored as adopted; the link check that used it was replaced
from decimal import Decimal

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
import pytest
import zxingcpp
from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.numbering import format_number, format_specimen_code
from animals.services import create_animal, update_animal
from catalog.services import update_specimen_type
from core.models import AuditEvent
from labels.content import LabelContent
from labels.layout import LabelTooSmall, Stock
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen
from labels.render import pdf
from labels.services import update_label_size
from labels.tests.conftest import *  # noqa: F403

LARGE_STOCK = Stock(Decimal("101.6"), Decimal("50.8"))
# Ruled (Question 1): the smallest size the settings accept is now one at which both codes, in whole
# dots of a 203 dpi printer, decode at 203 dpi; for the laboratory's longest identifier with no
# prefix (26-000123-99) that is 47.1 x 16.3 mm (it was 44.9 x 16.3 for WXYZ26-000123-99).
EDGE_STOCK = Stock(Decimal("47.1"), Decimal("16.3"))
FALLBACK_NOTICE = b"The label font cannot draw some names as written"
PDF_SCRIPT = """
import sys
from decimal import Decimal
from labels.content import LabelContent
from labels.layout import Stock
from labels.render import pdf

sys.stdout.buffer.write(pdf([LabelContent(1, '26-000123-1', 'Éclair', 'Serum')],
    Stock(Decimal('50.8'), Decimal('25.4')), copies=2))
"""


def label(code, animal="AN-000901", specimen_type="Serum", specimen_id=1):
    return LabelContent(specimen_id, code, animal, specimen_type)


def read_page_text(page):
    return page.get_textpage().get_text_range().splitlines()


def read_pdf_codes(page, dpi=600):
    pixels = page.render(scale=dpi / 72).to_pil()
    return {(match.format.name, match.bytes) for match in zxingcpp.read_barcodes(pixels)}


def endpoint(accession):
    return reverse("labels:accession", args=[accession.pk])


def form_token(response):
    assert response.status_code == 200
    return response.context["form"]["shown"].value()


def post_print(client, url, shown, specimens, copies="1"):
    return client.post(url, {"shown": shown, "specimens": specimens, "copies": copies})


def set_animal_name(actor, animal, name):
    return update_animal(
        actor=actor,
        animal_id=animal.pk,
        expected_revision=animal.revision,
        reason="Corrected the synthetic test record",
        name=name,
    )


def set_type_name(actor, specimen_type, name):
    return update_specimen_type(
        actor=actor,
        specimen_type_id=specimen_type.pk,
        expected_revision=specimen_type.revision,
        reason="Corrected the synthetic test record",
        name=name,
    )


def assert_nothing_printed():
    assert not LabelPrint.objects.exists()
    assert not PrintedSpecimen.objects.exists()
    assert not AuditEvent.objects.filter(action="labels.printed").exists()


@pytest.mark.parametrize(
    ("prefix", "serial", "place"),
    [
        ("", 1, 1),
        ("N", 99, 9),
        ("AB", 123_456, 10),
        ("ABC", 999_999, 99),
        ("WXYZ", 1_000_012, 100),
        ("WWWW", 2_147_483_647, 2_147_483_647),
    ],
)
def test_codes_and_text_agree_for_issued_identifier_shapes(prefix, serial, place):
    code = format_specimen_code(format_number(prefix, 2026, serial), place)
    source = label(code, "Éclair · AN-000901", "Synthetic fluid")
    with pdfium.PdfDocument(pdf([source], LARGE_STOCK)) as document:
        assert len(document) == 1
        page = document[0]
        assert page.get_size() == pytest.approx((288, 144), abs=0.001)
        assert read_page_text(page) == [code, source.animal, source.specimen_type]
        assert read_pdf_codes(page) == {("QRCode", code.encode()), ("Code128", code.encode())}


@pytest.mark.django_db
def test_stock_at_accepted_boundary_has_decodable_codes_and_required_quiet_zones(sup):
    arguments = {
        "actor": sup,
        "expected_revision": 1,  # Ruled (revision 0): the stored revision of the default
        "reason": "Trying synthetic printer stock",
    }
    # Ruled (Question 1): the boundary moves from 44.8 / 44.9 x 16.2 / 44.9 x 16.3 to 47.0 / 47.1 x
    # 16.2 / 47.1 x 16.3, and the sample is the laboratory's own longest identifier (no prefix).
    with pytest.raises(ValidationError, match="barcode.*too small"):
        update_label_size(**arguments, width_mm="47.0", height_mm="16.3")
    with pytest.raises(ValidationError, match="QR code.*too small"):
        update_label_size(**arguments, width_mm="47.1", height_mm="16.2")
    assert LabelSettings.objects.get().revision == 1  # Ruled (revision 0): the default, unchanged
    saved = update_label_size(**arguments, width_mm="47.1", height_mm="16.3")
    assert (saved.width_mm, saved.height_mm) == (EDGE_STOCK.width, EDGE_STOCK.height)

    code = "26-000123-99"  # Ruled (Question 1): was WXYZ26-000123-99
    with pdfium.PdfDocument(pdf([label(code, "A", "S")], EDGE_STOCK)) as document:
        page = document[0]
        assert read_page_text(page) == [code, "A", "S"]
        assert read_pdf_codes(page) == {("QRCode", code.encode()), ("Code128", code.encode())}
        # Ruled (Question 1): the edge stock's width is 47.1 (was 44.9).
        assert page.get_size() == pytest.approx((47.1 * 72 / 25.4, 16.3 * 72 / 25.4), abs=0.001)
        paths_mm = [
            tuple(point * 25.4 / 72 for point in obj.get_bounds())
            for obj in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_PATH])
        ]

    bars = [bounds for bounds in paths_mm if bounds[1] < 2]
    qr_dots = [bounds for bounds in paths_mm if bounds[1] >= 2]
    bar_module = min(right - left for left, _, right, _ in bars)
    qr_module = min(right - left for left, _, right, _ in qr_dots)
    assert 0.19 <= bar_module <= 0.38
    assert qr_module >= 0.25
    assert min(left for left, *_ in bars) >= 1.5 + 10 * bar_module - 0.001
    # Ruled (Question 1): the edge stock's width is 47.1 (was 44.9).
    assert 47.1 - max(right for _, _, right, _ in bars) >= 1.5 + 10 * bar_module - 0.001
    assert min(left for left, *_ in qr_dots) >= 1.5 + 4 * qr_module - 0.001
    assert 16.3 - max(top for *_, top in qr_dots) >= 1.5 + 4 * qr_module - 0.001
    assert min(bottom for _, bottom, _, _ in qr_dots) - max(top for *_, top in bars) >= (
        1 + 4 * qr_module - 0.001
    )
    assert all(
        (right - left) / bar_module == pytest.approx(round((right - left) / bar_module), abs=0.002)
        for left, _, right, _ in bars
    )
    # Ruled (Question 1): an identifier longer than the laboratory's sample is refused on it.
    with pytest.raises(LabelTooSmall, match="26-000123-100.*larger label size"):
        pdf([label("26-000123-100", "A", "S")], EDGE_STOCK)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "expected", "fallback"),
    [
        ("Zoe\u0308", "Zoë", False),
        ("Թաթիկ", "Թաթիկ", False),
        ("მურა", "მურა", False),
        ("Rex\nJunior", None, True),
        ("Re\x07x", None, True),
        ("A\u202eB", None, True),
        ("شجاع", None, True),
        ("ポチ", None, True),
    ],
)
def test_preview_and_print_agree_for_supported_and_unsupported_names(
    client, accession, add, cs, rex, sup, serum, name, expected, fallback
):
    specimen = add()
    set_animal_name(cs, rex, name)
    if fallback:
        set_type_name(sup, serum, "血清")
    client.force_login(cs)
    url = endpoint(accession)
    preview = client.get(url)
    wanted_animal = rex.number if fallback else f"{expected} · {rex.number}"
    wanted_type = "SERUM" if fallback else "Serum"
    advertised = preview.context["rows"][0]["label"]
    assert advertised.details == (wanted_animal, wanted_type)
    assert (FALLBACK_NOTICE in preview.content) is fallback
    reply = post_print(client, url, form_token(preview), [specimen.pk])
    assert reply["Content-Type"] == "application/pdf"
    with pdfium.PdfDocument(reply.content) as document:
        assert read_page_text(document[0]) == [specimen.code, wanted_animal, wanted_type]
        assert read_pdf_codes(document[0]) == {
            ("QRCode", specimen.code.encode()),
            ("Code128", specimen.code.encode()),
        }


@pytest.mark.django_db
def test_pdf_and_preview_treat_markup_and_link_text_as_literal(
    client, accession, add, cs, rex, sup, serum
):
    specimen = add()
    name = "<svg onload=alert(1)>"
    type_name = "https://clinic.example.invalid/animal"
    set_animal_name(cs, rex, name)
    set_type_name(sup, serum, type_name)
    update_label_size(
        actor=sup,
        expected_revision=1,  # Ruled (revision 0)
        width_mm="150",
        height_mm="50.8",
        reason="Using synthetic wide stock",
    )
    client.force_login(cs)
    url = endpoint(accession)
    preview = client.get(url)
    assert b"&lt;svg onload=alert(1)&gt;" in preview.content
    assert name.encode() not in preview.content
    assert b'href="https://clinic.example.invalid/animal"' not in preview.content
    reply = post_print(client, url, form_token(preview), [specimen.pk])
    assert reply["Content-Type"] == "application/pdf"
    with pdfium.PdfDocument(reply.content) as document:
        page = document[0]
        assert read_page_text(page) == [specimen.code, f"{name} · {rex.number}", type_name]
        assert pdfium_raw.FPDFPage_GetAnnotCount(page) == 0
    assert not re.search(rb"/(?:OpenAction|AA|AcroForm|JavaScript|JS|Launch|URI)\b", reply.content)


def test_url_shaped_label_text_is_not_recognized_as_a_reader_hyperlink():
    # Ruled (L12): the file holds no link, action or annotation; what a reader's own detector does
    # with text (PDFium's FPDFLink_LoadWebLinks found the address in the text) is the reader's.
    # The case asserts the file's own content instead of the reader's detector.
    specimen = label("26-000123-1", specimen_type="https://clinic.example.invalid/animal")
    stock = Stock(Decimal("150"), Decimal("50.8"))
    data = pdf([specimen], stock)
    with pdfium.PdfDocument(data) as document:
        page = document[0]
        assert pdfium_raw.FPDFPage_GetAnnotCount(page) == 0
        assert read_page_text(page)[-1] == specimen.specimen_type
    assert not re.search(
        rb"/(?:Annots|Link|URI|OpenAction|AA|AcroForm|JavaScript|JS|Launch|GoTo\w*)\b", data
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "character", ["\u034f", "\ufe0f"], ids=["grapheme-joiner", "variation-selector"]
)
def test_invisible_formatting_characters_require_explained_fallback(
    client, accession, add, cs, rex, character
):
    add()
    set_animal_name(cs, rex, f"Re{character}x")
    client.force_login(cs)
    preview = client.get(endpoint(accession))
    advertised = preview.context["rows"][0]["label"]
    assert (advertised.animal, FALLBACK_NOTICE in preview.content) == (rex.number, True)


@pytest.mark.django_db
def test_visible_typographic_spacing_matches_preview_and_pdf(client, accession, add, cs, rex):
    specimen = add()
    name = "Rex\u2003Junior"
    set_animal_name(cs, rex, name)
    client.force_login(cs)
    url = endpoint(accession)
    preview = client.get(url)
    assert f"{name} · {rex.number}".encode() in preview.content
    reply = post_print(client, url, form_token(preview), [specimen.pk])
    assert reply["Content-Type"] == "application/pdf"
    with pdfium.PdfDocument(reply.content) as document:
        assert read_page_text(document[0])[1] == f"{name} · {rex.number}"


@pytest.mark.django_db
def test_animal_text_cannot_mark_the_qr_codes_quiet_zone(client, accession, add, cs, rex):
    specimen = add()
    set_animal_name(cs, rex, "\u0483Rex")
    client.force_login(cs)
    url = endpoint(accession)
    reply = post_print(client, url, form_token(client.get(url)), [specimen.pk])
    assert reply["Content-Type"] == "application/pdf"
    with pdfium.PdfDocument(reply.content) as document:
        page = document[0]
        qr_coordinates = [
            obj.get_bounds()
            for obj in page.get_objects(filter=[pdfium_raw.FPDF_PAGEOBJ_PATH])
            if obj.get_bounds()[1] > 10
        ]
        module = min(right - left for left, _, right, _ in qr_coordinates)
        right = max(right for _, _, right, _ in qr_coordinates)
        bottom = min(bottom for _, bottom, _, _ in qr_coordinates)
        top = max(top for *_, top in qr_coordinates)
        scale = 600 / 72
        bitmap = page.render(scale=scale).to_pil().convert("L")
        quiet_zone = bitmap.crop(
            (
                int((right + 0.25) * scale),
                int((page.get_height() - top) * scale),
                int((right + 4 * module) * scale),
                int((page.get_height() - bottom) * scale),
            )
        )
        assert quiet_zone.getextrema() == (255, 255)


@pytest.mark.django_db
@pytest.mark.parametrize("changed_record", ["animal", "specimen-type"])
def test_changed_label_text_must_be_reviewed_before_a_print_is_recorded(
    client, accession, add, cs, rex, sup, serum, changed_record
):
    specimen = add()
    client.force_login(cs)
    url = endpoint(accession)
    preview = client.get(url)
    assert FALLBACK_NOTICE not in preview.content
    shown = form_token(preview)
    if changed_record == "animal":
        set_animal_name(cs, rex, "ポチ")
    else:
        set_type_name(sup, serum, "血清")
    reply = post_print(client, url, shown, [specimen.pk])
    if reply["Content-Type"] == "application/pdf":
        with pdfium.PdfDocument(reply.content) as document:
            labels = LabelPrint.objects.count()
            pytest.fail(
                f"Recorded {labels} prints with different text: {read_page_text(document[0])!r}"
            )
    assert FALLBACK_NOTICE in reply.content
    assert_nothing_printed()


@pytest.mark.django_db
def test_no_partial_print_if_a_long_name_cannot_fit(client, receive, add, cs, rex, sup):
    long_name = create_animal(actor=cs, client_id=rex.client_id, species=rex.species, name="W" * 80)
    accession = receive(animals=[rex, long_name])
    first = add(accession_id=accession.pk, subject=accession.subjects.get(animal=rex).pk)
    second = add(accession_id=accession.pk, subject=accession.subjects.get(animal=long_name).pk)
    update_label_size(
        actor=sup,
        expected_revision=1,  # Ruled (revision 0)
        width_mm="47.1",  # Ruled (Question 1): 45 mm is below the smallest accepted width now
        height_mm="20",
        reason="Trying synthetic narrow stock",
    )
    client.force_login(cs)
    url = endpoint(accession)
    shown = form_token(client.get(url))
    reply = post_print(client, url, shown, [first.pk, second.pk])
    assert reply["Content-Type"].startswith("text/html")
    errors = reply.context["form"].non_field_errors()
    assert any(second.code in error and "Choose a larger label size" in error for error in errors)
    assert_nothing_printed()
    first_only = post_print(client, url, shown, [first.pk])
    assert first_only["Content-Type"] == "application/pdf"


@pytest.mark.django_db
@pytest.mark.parametrize("copies", ["0", "-1", "one", "1.5", "11"])
def test_bad_copy_counts_cannot_write_print_history(client, accession, add, cs, copies):
    specimen = add()
    client.force_login(cs)
    url = endpoint(accession)
    reply = post_print(client, url, form_token(client.get(url)), [specimen.pk], copies)
    assert reply["Content-Type"].startswith("text/html")
    assert reply.context["form"].errors["copies"] == ["Give a number of copies from 1 to 10."]
    assert_nothing_printed()


@pytest.mark.django_db
def test_print_limit_and_query_counts_through_web_endpoint(client, accession, add, cs):
    first = add()
    client.force_login(cs)
    url = endpoint(accession)
    preview = client.get(url)
    with CaptureQueriesContext(connection) as post_small:
        small = post_print(client, url, form_token(preview), [first.pk])
    small_post_count = len(post_small)
    assert small["Content-Type"] == "application/pdf"
    with CaptureQueriesContext(connection) as get_small:
        assert client.get(url).status_code == 200
    small_get_count = len(get_small)
    specimens = [first, *[add() for _ in range(20)]]

    with CaptureQueriesContext(connection) as get_large:
        preview = client.get(url)
    large_get_count = len(get_large)
    shown = form_token(preview)
    over = post_print(client, url, shown, [specimen.pk for specimen in specimens], "10")
    assert over["Content-Type"].startswith("text/html")
    assert b"Print at most 200 labels at a time" in over.content
    assert LabelPrint.objects.count() == 1
    assert PrintedSpecimen.objects.count() == 1
    assert AuditEvent.objects.filter(action="labels.printed").count() == 1

    started = time.perf_counter()
    with CaptureQueriesContext(connection) as post_large:
        reply = post_print(client, url, shown, [specimen.pk for specimen in specimens[:20]], "10")
    elapsed = time.perf_counter() - started
    large_post_count = len(post_large)
    assert reply["Content-Type"] == "application/pdf"
    with pdfium.PdfDocument(reply.content) as document:
        expected = [specimen.code for specimen in specimens[:20] for _ in range(10)]
        assert len(document) == 200
        assert [read_page_text(page)[0] for page in document] == expected
    assert LabelPrint.objects.count() == 2
    assert PrintedSpecimen.objects.count() == 21
    assert AuditEvent.objects.filter(action="labels.printed").count() == 2
    print(
        f"200 web labels in {elapsed:.3f}s, {len(reply.content):,} bytes. "
        f"GET queries: {small_get_count} -> {large_get_count}. "
        f"POST queries: {small_post_count} -> {large_post_count}."
    )
    assert 0 < large_get_count <= small_get_count + 2
    assert 0 < large_post_count <= small_post_count + 2


def test_pdf_is_deterministic_across_processes_hostnames_and_timezones():
    data = []
    for seed, timezone, hostname in [
        ("12", "Etc/UTC", "host-one"),
        ("364", "Pacific/Honolulu", "host-two"),
    ]:
        env = dict(os.environ, PYTHONHASHSEED=seed, TZ=timezone, HOSTNAME=hostname)
        env.pop("SOURCE_DATE_EPOCH", None)
        data.append(subprocess.check_output([sys.executable, "-c", PDF_SCRIPT], env=env))
    assert data[0] == data[1]
    with pdfium.PdfDocument(data[0]) as document:
        metadata = document.get_metadata_dict()
        assert metadata["Title"] == "Specimen labels"
        assert metadata["CreationDate"] == metadata["ModDate"] == "D:20000101000000+00'00'"
        assert metadata["Author"] == metadata["Subject"] == metadata["Keywords"] == ""


def test_pdf_bytes_do_not_pick_up_the_hosts_source_date_epoch():
    env = dict(os.environ)
    env.pop("SOURCE_DATE_EPOCH", None)
    first = subprocess.check_output([sys.executable, "-c", PDF_SCRIPT], env=env)
    env["SOURCE_DATE_EPOCH"] = "1700000000"
    second = subprocess.check_output([sys.executable, "-c", PDF_SCRIPT], env=env)
    with pdfium.PdfDocument(first) as initial, pdfium.PdfDocument(second) as override:
        creation_dates = [
            document.get_metadata_dict()["CreationDate"] for document in [initial, override]
        ]
        identifiers = [
            re.search(rb"/ID\s*\[(.*?)\]", data, re.DOTALL)[1] for data in [first, second]
        ]
    assert first == second, (creation_dates, identifiers)


def test_200_distinct_labels_are_in_order_and_decodable():
    examples = [
        label(format_specimen_code("WXYZ26-1000012", place), "Zoë · AN-000901", specimen_id=place)
        for place in range(1, 201)
    ]
    started = time.perf_counter()
    data = pdf(examples, LARGE_STOCK)
    elapsed = time.perf_counter() - started
    print(f"200 distinct labels rendered in {elapsed:.3f}s, {len(data):,} bytes.")
    with pdfium.PdfDocument(data) as document:
        assert len(document) == 200
        assert [read_page_text(page)[0] for page in document] == [
            example.code for example in examples
        ]
        for index in [0, 8, 9, 98, 99, 199]:
            code = examples[index].code.encode()
            assert read_pdf_codes(document[index]) == {("QRCode", code), ("Code128", code)}
