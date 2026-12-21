"""Specimen labels and the Scan page where they meet derived specimens: the labels page lists them
(nested too) and prints them as it prints received ones, a demonstration specimen's identifier is
marked as text but plain in the codes, the print record and the audit payload, the specimen page's
Print labels link follows the accession's status, and the Scan page opens a derived specimen by its
exact identifier only."""

import html as htmllib
import re
from decimal import Decimal

import pypdfium2 as pdfium
import pytest
import zxingcpp
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.services import cancel_accession
from accessions.specimen_models import DerivedKind
from accessions.specimen_selectors import specimens_with_lineage
from accessions.tests.conftest import READERS
from core.models import AuditEvent
from labels.models import LabelPrint, PrintedSpecimen
from labels.services import CANCELLED, update_label_size
from labels.views import NOT_FOUND

from .conftest import PRINTERS

pytestmark = pytest.mark.django_db

SCAN = reverse("labels:scan")


# --- Helpers ------------------------------------------------------------------------------------


@pytest.fixture
def derive(cs, edta):
    """Make a specimen from `parent`: its own type (whole blood, EDTA), by default an aliquot."""

    def make(parent, kind=DerivedKind.ALIQUOT, specimen_type=edta):
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=specimen_type,
            type_shown=specimen_type.name,
        )

    return make


@pytest.fixture
def staff(client, make_user):
    def sign_in(role="client_services"):
        client.force_login(make_user(f"u-{role}", role))

    return sign_in


@pytest.fixture
def roomy(make_user):
    """A label size (4 x 2 inches) whatever an identifier of a derived specimen's length needs."""
    update_label_size(
        actor=make_user("sizer", "supervisor"),
        expected_revision=1,
        width_mm=Decimal("101.6"),
        height_mm=Decimal("50.8"),
        reason="Room for long identifiers",
    )


def labels_url(accession):
    return reverse("labels:accession", args=[accession.pk])


def specimen_url(specimen):
    return reverse("accessions:specimen-detail", args=[specimen.pk])


def text(response):
    """The page's main content as text."""
    page = htmllib.unescape(response.content.decode())
    start, end = page.find("<main"), page.find("</main>")
    return page[start:end] if start != -1 and end != -1 else page


def claim_in(page):
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def ticks(page):
    """{specimen id: ticked} of the checkboxes that carry a value."""
    found = {}
    for tag in re.findall(r"<input\b[^>]*>", page):
        if 'name="specimens"' in tag and 'value="' in tag:
            found[int(re.search(r'value="(\d+)"', tag).group(1))] = " checked" in tag
    return found


def post_print(client, accession, specimens, copies="1"):
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    data = {"specimens": [s.pk for s in specimens], "copies": copies, "shown": shown}
    return client.post(labels_url(accession), data)


def pdf_of(response):
    assert response["Content-Type"] == "application/pdf", response.content[:3000]
    return pdfium.PdfDocument(response.content)


def codes_of(page):
    image = page.render(scale=600 / 72).to_pil()
    return {found.text for found in zxingcpp.read_barcodes(image)}


def lines_of(page):
    return page.get_textpage().get_text_range().split("\r\n")


def scan(client, code):
    return client.get(SCAN, {"code": code})


def opened(response):
    """Where the scan's card opens the specimen (its Open specimen button), or None."""
    assert response.status_code == 200 and not response.has_header("Location")
    found = re.search(
        r'<a class="btn[^"]*" href="([^"]*)">(?:(?!</a>).)*Open specimen</a>',
        response.content.decode(),
        re.S,
    )
    return found.group(1) if found else None


def found_text(response):
    found = re.search(r'id="scan-not-found"[^>]*>(.*?)</div>', response.content.decode(), re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", htmllib.unescape(found.group(1))).split())


@pytest.fixture
def family(add, derive):
    """An accepted received specimen (serum) with a child and a grandchild (both EDTA)."""
    root = add(decision="accepted")
    child = derive(root)
    return root, child, derive(child, DerivedKind.SLIDE)


# --- The labels page and printing ---------------------------------------------------------------


def test_the_labels_page_lists_derived_specimens_nested_ones_too_with_their_own_label_text(
    client, staff, accession, family, serum, edta
):
    root, child, grandchild = family
    staff()
    response = client.get(labels_url(accession))
    assert response.status_code == 200
    rows = {row["specimen"].pk: row for row in response.context["rows"]}
    assert set(rows) == {root.pk, child.pk, grandchild.pk}
    # The animal as copied on the accession and the derived specimen's own type, as the label says.
    assert rows[root.pk]["label"].specimen_type == serum.name
    for derived in (child, grandchild):
        label = rows[derived.pk]["label"]
        assert label.code == derived.code
        assert label.animal == "Rex · AN-000901"
        assert label.specimen_type == edta.name
        assert rows[derived.pk]["problem"] is None
    page = text(response)
    assert child.code in page and grandchild.code in page
    # Nothing is ticked when the page opens; every one of them can be ticked.
    assert ticks(response.content.decode()) == {
        root.pk: False,
        child.pk: False,
        grandchild.pk: False,
    }
    assert len(response.context["printable"]) == 3


def test_ticked_derived_specimens_are_printed_with_their_plain_codes_animal_and_own_type(
    client, staff, accession, family, edta, roomy
):
    root, child, grandchild = family
    staff()
    response = post_print(client, accession, [child, grandchild], copies="2")
    pdf = pdf_of(response)
    assert len(pdf) == 4
    assert [codes_of(pdf[i]) for i in range(4)] == [{child.code}] * 2 + [{grandchild.code}] * 2
    for index, derived in enumerate((child, child, grandchild, grandchild)):
        lines = lines_of(pdf[index])
        assert derived.code in lines
        assert "Rex · AN-000901" in lines
        assert edta.name in " ".join(lines)
        assert not any("demonstration" in line for line in lines)
    record = LabelPrint.objects.get()
    assert record.copies == 2 and record.specimen_count == 2
    assert [(i.specimen_id, i.code) for i in record.items.order_by("position")] == [
        (child.pk, child.code),
        (grandchild.pk, grandchild.code),
    ]
    event = AuditEvent.objects.get(action="labels.printed")
    assert event.after["specimens"] == [child.code, grandchild.code]
    assert event.after["labels"] == 4
    # The page then counts them printed, as for a received specimen.
    page = text(client.get(labels_url(accession)))
    assert page.count("1 time, 2 labels") == 2


def test_labels_print_a_received_specimen_then_its_whole_branch_in_numeric_order(
    client, staff, accession, add, derive, roomy
):
    first = add(decision="accepted")
    second = add(decision="accepted")
    child = derive(first)
    other_child = derive(second)
    grandchild = derive(child)
    siblings = [derive(first) for _ in range(9)]  # first-2 ... first-10
    assert siblings[-1].code == f"{first.code}.10"
    expected = [s.specimen for s in specimens_with_lineage(accession)]  # the report's print order
    assert [s.code for s in expected][:5] == [
        first.code,
        child.code,
        grandchild.code,
        siblings[0].code,
        siblings[1].code,
    ]
    assert expected[-2:] == [second, other_child]
    staff()
    response = post_print(client, accession, expected)
    pdf = pdf_of(response)
    assert [codes_of(pdf[i]) for i in range(len(pdf))] == [{s.code} for s in expected]
    record = LabelPrint.objects.get()
    assert [i.code for i in record.items.order_by("position")] == [s.code for s in expected]
    codes = [i.code for i in record.items.order_by("position")]
    assert codes.index(f"{first.code}.10") > codes.index(f"{first.code}.9")


def test_a_derived_identifier_too_long_for_the_default_size_is_refused_with_the_reason(
    client, staff, accession, add, derive
):
    # The labels item's own rule (labels.layout): a size must hold an identifier of the usual
    # shape (`-99`); a longer one is refused when printed if its codes do not fit, and nothing
    # is recorded. At the default 2 x 1 inch label a first aliquot still fits, while a nested
    # preparation or a tenth sibling needs the larger size a supervisor sets.
    root = add(decision="accepted")
    child = derive(root)
    grandchild = derive(child)
    siblings = [derive(root) for _ in range(9)]
    tenth = siblings[-1]
    assert (grandchild.code, tenth.code) == (f"{root.code}.1.1", f"{root.code}.10")
    staff()
    pdf = pdf_of(post_print(client, accession, [child]))
    assert codes_of(pdf[0]) == {child.code}
    for long in (grandchild, tenth):
        response = post_print(client, accession, [long])
        assert response.status_code == 200
        page = text(response)
        assert f"The barcode of {long.code} would print too small to read" in page
        assert "Choose a larger label size." in page
    assert PrintedSpecimen.objects.filter(specimen_id__in=[grandchild.pk, tenth.pk]).count() == 0


def test_the_labels_page_marks_a_demonstration_derived_specimens_identifier_as_text(
    client, staff, accession, add, derive
):
    root = add(is_demonstration=True, decision="accepted")
    child = derive(root)
    assert child.display_code == f"{child.code} (demonstration)"
    staff()
    page = text(client.get(labels_url(accession)))
    assert root.display_code in page and child.display_code in page
    # Each row's identifier cell carries the mark.
    cells = re.findall(r'<th scope="row">(.*?)</th>', page, re.S)
    assert len(cells) == 2
    assert all("(demonstration)" in cell for cell in cells)


def test_a_demonstration_derived_specimens_codes_print_record_and_audit_use_the_plain_code(
    client, staff, accession, add, derive
):
    root = add(is_demonstration=True, decision="accepted")
    child = derive(root)
    staff()
    pdf = pdf_of(post_print(client, accession, [root, child]))
    assert len(pdf) == 2
    # Order is checked in its own test; here each page holds one plain code and no mark.
    by_code = {}
    for index in range(2):
        (code,) = codes_of(pdf[index])
        by_code[code] = lines_of(pdf[index])
    assert set(by_code) == {root.code, child.code}
    for code, lines in by_code.items():
        assert code in lines
        assert not any("demonstration" in line for line in lines)
    assert {i.code for i in PrintedSpecimen.objects.all()} == {root.code, child.code}
    payload = AuditEvent.objects.get(action="labels.printed").after
    assert sorted(payload["specimens"]) == sorted([root.code, child.code])
    assert "demonstration" not in str(payload)


def test_the_earlier_prints_of_a_demonstration_derived_specimen_show_its_marked_identifier(
    client, staff, accession, add, derive
):
    root = add(is_demonstration=True, decision="accepted")
    child = derive(root)
    staff()
    post_print(client, accession, [child])
    page = text(client.get(labels_url(accession)))
    earlier = page[page.index('id="label-prints-heading"') :]
    assert child.display_code in earlier


def test_the_specimen_page_links_to_print_labels_for_a_derived_specimen_on_an_open_accession_only(
    client, make_user, cs, accession, family
):
    _root, child, grandchild = family
    for role in READERS:
        client.force_login(make_user(f"u-{role}", role))
        for derived in (child, grandchild):
            link = f'href="{labels_url(accession)}?specimen={derived.pk}"'
            assert (link in text(client.get(specimen_url(derived)))) is (role in PRINTERS), role
    client.force_login(make_user("u-cancelling", "client_services"))
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    for derived in (child, grandchild):
        page = text(client.get(specimen_url(derived)))
        assert labels_url(accession) not in page


def test_the_link_from_a_derived_specimens_page_marks_it_without_ticking_it(
    client, staff, accession, family
):
    root, child, grandchild = family
    staff()
    address = f"{labels_url(accession)}?specimen={grandchild.pk}"
    opened = client.get(address)
    assert ticks(opened.content.decode()) == {root.pk: False, child.pk: False, grandchild.pk: False}
    marked = {row["specimen"].pk: row["from_link"] for row in opened.context["rows"]}
    assert marked == {root.pk: False, child.pk: False, grandchild.pk: True}


def test_no_label_is_printed_for_a_derived_specimen_of_a_cancelled_accession(
    client, staff, cs, accession, family
):
    _root, child, grandchild = family
    staff()
    shown = claim_in(client.get(labels_url(accession)).content.decode())
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    data = {"specimens": [child.pk, grandchild.pk], "copies": "1", "shown": shown}
    refused = client.post(labels_url(accession), data)
    assert refused.status_code == 200 and refused["Content-Type"] != "application/pdf"
    page = text(refused)
    assert "This accession is cancelled" in page
    assert "Print labels</button>" not in page
    assert not (LabelPrint.objects.exists() or PrintedSpecimen.objects.exists())
    assert not AuditEvent.objects.filter(action="labels.printed").exists()
    # A fresh page gives every row, derived ones too, no label and no tick box.
    fresh = client.get(labels_url(accession))
    assert all(
        row["problem"] == CANCELLED and row["label"] is None for row in fresh.context["rows"]
    )
    assert len(fresh.context["rows"]) == 3
    assert fresh.context["printable"] == []
    assert page.count("No label: the accession is cancelled") == 3


# --- The Scan page ------------------------------------------------------------------------------


def test_the_scan_page_opens_a_derived_specimen_by_its_exact_identifier_with_spaces_around_it(
    client, staff, cs, accession, family
):
    root, child, grandchild = family
    staff("technologist")
    for derived in (child, grandchild):
        for raw in (derived.code, f" {derived.code} ", f"\t{derived.code}\r\n"):
            response = scan(client, raw)
            assert opened(response) == specimen_url(derived), raw
        assert client.get(specimen_url(derived)).status_code == 200
    # Also once the accession is cancelled, as for a received specimen.
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    assert opened(scan(client, f" {grandchild.code} ")) == specimen_url(grandchild)


def test_the_scan_page_does_not_open_a_derived_specimen_from_a_prefix_or_a_wrong_suffix(
    client, staff, family
):
    root, child, grandchild = family
    staff("technologist")
    assert child.code == f"{root.code}.1" and grandchild.code == f"{child.code}.1"
    wrong = [
        child.code[:-1],  # a prefix: "<received>."
        grandchild.code[:-1],  # a prefix: "<child>."
        f"{root.code}.2",  # the parent's code and a suffix no specimen has
        f"{child.code}.2",
        f"{root.code}.1.1x",
        f"{grandchild.code}.1",
        f"{root.code}.01",
        f"{root.code}..1",
        f"{root.code}.1.",
        f"{child.code}.1 .1",
        grandchild.code.upper() + "x",
    ]
    for raw in wrong:
        response = scan(client, raw)
        assert response.status_code == 200, raw
        assert found_text(response) == f"Not found {NOT_FOUND}", raw
    # The parent's own code still opens the parent, not the derived specimen.
    assert opened(scan(client, root.code)) == specimen_url(root)
    assert opened(scan(client, child.code)) == specimen_url(child)


def test_the_scan_page_opens_a_demonstration_derived_specimen_by_its_plain_code_only(
    client, staff, add, derive
):
    root = add(is_demonstration=True, decision="accepted")
    child = derive(root)
    staff("technologist")
    assert opened(scan(client, f" {child.code} ")) == specimen_url(child)
    # The marked text is for people to read; it is not an identifier to look up.
    response = scan(client, child.display_code)
    assert response.status_code == 200
    assert found_text(response) == f"Not found {NOT_FOUND}"
