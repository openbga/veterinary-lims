"""Independent check (2026-12-10) of the labels item where the derived specimens integration
changed it: accession_specimens now reads in print order, which the labels page, the PDF's page
order, a reprint and the print record follow (and an accession of received specimens only keeps
its numeric order); and a demonstration specimen's identifier carries its label wherever the
labels page shows it to a person (rule 24), plain in values, codes, records and audit payloads.
Synthetic data only."""

import html as htmllib
import re
from decimal import Decimal

import pypdfium2 as pdfium
import pytest
import zxingcpp
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimen_selectors import specimens_with_lineage
from accessions.specimens import correct_specimen
from animals.models import Animal
from core.models import AuditEvent
from labels.models import LabelPrint
from labels.services import update_label_size

pytestmark = pytest.mark.django_db


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


@pytest.fixture
def roomy(make_user):
    update_label_size(
        actor=make_user("sizer", "supervisor"),
        expected_revision=1,
        width_mm=Decimal("101.6"),
        height_mm=Decimal("50.8"),
        reason="Room for long identifiers",
    )


@pytest.fixture
def printer(client, make_user):
    client.force_login(make_user("printer-cs", "client_services"))
    return client


def labels_url(accession):
    return reverse("labels:accession", args=[accession.pk])


def claim_in(page):
    return re.search(r'name="shown" value="([^"]+)"', page).group(1)


def page_text(response):
    page = htmllib.unescape(response.content.decode())
    start, end = page.find("<main"), page.find("</main>")
    return page[start:end]


def pdf_codes(response):
    assert response["Content-Type"] == "application/pdf", response.content[:2000]
    pdf = pdfium.PdfDocument(response.content)
    codes = []
    for index in range(len(pdf)):
        image = pdf[index].render(scale=600 / 72).to_pil()
        (found,) = {item.text for item in zxingcpp.read_barcodes(image)}
        codes.append(found)
    return codes


def row_codes(response):
    """The identifiers of the page's rows, in the order the page draws them."""
    return [row["specimen"].code for row in response.context["rows"]]


def html_order(response, codes):
    page = response.content.decode()
    return sorted(codes, key=lambda code: page.index(f'id="label-pick-{code}"'))


# --- Print order --------------------------------------------------------------------------------


def test_page_pdf_record_audit_and_reprint_follow_print_order_with_derived_specimens(
    printer, accession, add, derive, roomy
):
    first, second, third = (add(decision="accepted") for _ in range(3))
    second_child = derive(second)
    first_child = derive(first)
    nested = derive(first_child, DerivedKind.SLIDE)
    first_more = [derive(first) for _ in range(9)]  # first.2 ... first.10
    third_child = derive(third)
    expected = [row.specimen.code for row in specimens_with_lineage(accession)]
    assert expected == [
        first.code,
        first_child.code,
        nested.code,
        *[s.code for s in first_more],
        second.code,
        second_child.code,
        third.code,
        third_child.code,
    ]
    opened = printer.get(labels_url(accession))
    assert row_codes(opened) == expected
    assert html_order(opened, expected) == expected

    # Ticked in another order: the print still follows print order.
    everything = list(Specimen.objects.filter(accession=accession).order_by("-pk"))
    shown = claim_in(opened.content.decode())
    printed = printer.post(
        labels_url(accession),
        {"specimens": [s.pk for s in everything], "copies": "1", "shown": shown},
    )
    assert pdf_codes(printed) == expected
    record = LabelPrint.objects.get()
    assert [i.code for i in record.items.order_by("position")] == expected
    assert AuditEvent.objects.get(action="labels.printed").after["specimens"] == expected

    # A reprint of some of them, two copies each, ticked in reverse.
    chosen = [third_child, nested, first]
    shown = claim_in(printer.get(labels_url(accession)).content.decode())
    again = printer.post(
        labels_url(accession), {"specimens": [s.pk for s in chosen], "copies": "2", "shown": shown}
    )
    wanted = [first.code, first.code, nested.code, nested.code, third_child.code, third_child.code]
    assert pdf_codes(again) == wanted
    newest = LabelPrint.objects.order_by("-printed_at", "-pk").first()
    assert [i.code for i in newest.items.order_by("position")] == wanted[::2]
    events = AuditEvent.objects.filter(action="labels.printed").order_by("occurred_at")
    assert events.last().after["specimens"] == wanted[::2]
    page = printer.get(labels_url(accession))
    assert row_codes(page) == expected
    earlier = page_text(page)[page_text(page).index('id="label-prints-heading"') :]
    assert earlier.index(first.code) < earlier.index(nested.code) < earlier.index(third_child.code)


def test_an_accession_of_received_specimens_only_keeps_numeric_order(
    printer, accession, add, roomy
):
    made = [add(decision="accepted") for _ in range(11)]
    expected = [s.code for s in made]
    assert expected[9].endswith("-10") and expected[10].endswith("-11")
    # The order before the change (parent, then place) and after it agree.
    before = list(
        Specimen.objects.filter(accession=accession)
        .order_by("parent_id", "sequence")
        .values_list("code", flat=True)
    )
    assert before == expected
    opened = printer.get(labels_url(accession))
    assert row_codes(opened) == expected
    shown = claim_in(opened.content.decode())
    printed = printer.post(
        labels_url(accession),
        {"specimens": [s.pk for s in reversed(made)], "copies": "1", "shown": shown},
    )
    assert pdf_codes(printed) == expected
    assert [i.code for i in LabelPrint.objects.get().items.order_by("position")] == expected


# --- The demonstration label (rule 24) ---------------------------------------------------------


@pytest.fixture
def demo(add):
    return add(decision="accepted", is_demonstration=True)


def test_a_refusal_naming_a_changed_demonstration_specimen_shows_its_label(
    printer, cs, accession, demo, derive
):
    child = derive(demo)
    shown = claim_in(printer.get(labels_url(accession)).content.decode())
    row = Specimen.objects.get(pk=demo.pk)
    correct_specimen(
        actor=cs,
        specimen_id=row.pk,
        expected_revision=row.revision,
        reason="Two tubes came in",
        containers=2,
    )
    refused = printer.post(
        labels_url(accession), {"specimens": [demo.pk, child.pk], "copies": "1", "shown": shown}
    )
    assert refused.status_code == 200 and refused["Content-Type"] != "application/pdf"
    text = page_text(refused)
    assert "A specimen changed since this page was drawn" in text
    message = text[text.index("A specimen changed since this page was drawn") :][:200]
    assert demo.display_code in message, message
    assert not LabelPrint.objects.exists()


def test_a_refusal_naming_a_renamed_label_of_a_demonstration_specimen_shows_its_label(
    printer, accession, demo, derive, rex
):
    child = derive(demo)
    shown = claim_in(printer.get(labels_url(accession)).content.decode())
    Animal.objects.filter(pk=rex.pk).update(name="Rexie")  # a rename: what the label says changed
    refused = printer.post(
        labels_url(accession), {"specimens": [child.pk], "copies": "1", "shown": shown}
    )
    text = page_text(refused)
    assert "What a label says changed since this page was drawn" in text, text[:3000]
    message = text[text.index("What a label says changed") :][:200]
    assert child.display_code in message, message


def test_a_too_long_demonstration_identifier_is_refused_naming_it_with_its_label(
    printer, accession, demo, derive
):
    nested = derive(derive(demo))
    shown = claim_in(printer.get(labels_url(accession)).content.decode())
    refused = printer.post(
        labels_url(accession), {"specimens": [nested.pk], "copies": "1", "shown": shown}
    )
    text = page_text(refused)
    assert "would print too small to read" in text
    message = text[text.index("The barcode of") :][:120]
    assert nested.display_code in message, message


def test_the_tick_boxes_accessible_names_carry_the_demonstration_label(
    printer, accession, demo, derive
):
    child = derive(demo)
    page = htmllib.unescape(printer.get(labels_url(accession)).content.decode())
    names = re.findall(r'<input[^>]*name="specimens"[^>]*aria-label="([^"]+)"', page)
    assert len(names) == 2
    # The value stays the id; the name a screen reader reads is what the row shows.
    assert names == [f"Print {demo.display_code}", f"Print {child.display_code}"], names
