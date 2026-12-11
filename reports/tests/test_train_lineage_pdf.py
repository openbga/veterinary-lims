"""Independent checks of lineage, line placement and frozen panel names on issued reports."""

import hashlib
import json
from datetime import timedelta
from html.parser import HTMLParser

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.days import laboratory_date, laboratory_today
from accessions.derived import PARENT_INELIGIBLE, add_derived_specimen, correct_derived_specimen
from accessions.orders import order_panel
from accessions.specimen_models import Decision, DerivedKind, Specimen
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import cancel, place, shown
from catalog.intervals import UnitShown, create_interval
from catalog.models import Component
from catalog.panels import create_panel, update_panel
from catalog.services import update_specimen_type
from reports.models import Kind, ReportVersion
from reports.tests.conftest import FULL_PANEL, finish, pdf_text, release
from results.tests.conftest import write_comment

WARM = "Synthetic receipt statement A: warm container."
DELAYED = "Synthetic receipt statement B: transport delay."
NEW_STATEMENT = "Synthetic receipt statement C: correction to receipt observation."
OLD_PANEL = "Synthetic receipt workup"
NEW_PANEL = "Synthetic renamed workup"
NEW_TYPE = "Synthetic renamed specimen type"


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def flat(text):
    return " ".join(text.replace("\u00ad", "").split())


def section(text, first, last):
    start = text.index(first) + len(first)
    return text[start : text.index(last, start)]


def rendered_version(client, version):
    page = client.get(reverse("reports:version", args=[version.pk]))
    assert page.status_code == 200
    parser = VisibleText()
    parser.feed(
        section(page.content.decode(), 'id="version-content-heading">', 'id="versions-heading"')
    )
    return flat(" ".join(parser.parts)), page


def download(client, version):
    response = client.get(reverse("reports:version-pdf", args=[version.pk]))
    assert response.status_code == 200
    assert response.headers["Content-Type"] == "application/pdf"
    data = response.content
    assert len(data) == version.pdf_size
    assert hashlib.sha256(data).hexdigest() == version.pdf_sha256
    return data


def derive(cs, parent, kind):
    return add_derived_specimen(
        actor=cs,
        parent_id=parent.pk,
        expected_revision=Specimen.objects.get(pk=parent.pk).revision,
        specimen_type=parent.specimen_type_id,
        type_shown=parent.specimen_type.name,
        kind=kind,
        made_on=laboratory_today(),
    )


def outcome_branch(text, specimen, next_heading):
    return section(text, f"Specimen {specimen.display_code} ·", next_heading)


def test_download_and_version_page_show_branch_specific_decisions_and_numeric_rows(
    client,
    accession,
    add,
    cs,
    tech,
    sup,
    reviewer,
    releaser,
    panel,
    value,
    dog,
    grams,
    mmol,
    leaked,
):
    own_collection = accession.collected_on - timedelta(days=1)
    first = add(
        decision=Decision.DEVIATION,
        collected_on=own_collection,
        deviation="Synthetic warm container.",
        report_statement=WARM,
    )
    rejected = add(
        decision=Decision.REJECTED,
        rejection_reason=leaked.pk,
        rejection_note="Synthetic broken seal.",
    )
    second = add(
        decision=Decision.DEVIATION,
        deviation="Synthetic transport delay.",
        report_statement=DELAYED,
    )
    cassette = derive(cs, first, DerivedKind.CASSETTE)
    block = derive(cs, cassette, DerivedKind.BLOCK)
    slide = derive(cs, block, DerivedKind.SLIDE)
    sibling = derive(cs, first, DerivedKind.ALIQUOT)
    aliquot = derive(cs, second, DerivedKind.ALIQUOT)

    for code, unit, low, high in (("ALB", grams, "20", "40"), ("GLU", mmol, "4", "8")):
        create_interval(
            actor=sup,
            component=Component.objects.get(test=panel, code=code),
            species=dog,
            unit_shown=UnitShown(unit.pk, unit.revision),
            valid_from=own_collection,
            low=low,
            high=high,
            source="Synthetic limits for branch attribution.",
        )
    expected_values = [
        (slide, "18.0", "9.20", "Synthetic assessment for the slide.", "Slide-only finding."),
        (aliquot, "41.0", "2.30", "Synthetic assessment for the aliquot.", "Aliquot-only finding."),
    ]
    for specimen, albumin, glucose, comment, note in expected_values:
        (order,) = place(tech, specimen, panel)
        write_comment(tech, order, comment)
        finish(
            order,
            tech,
            reviewer,
            dict(FULL_PANEL, ALB=albumin, GLU=glucose, HW=value("NEG").pk, NOTE=note),
        )

    issued = release(releaser, accession).version
    assert issued.kind == Kind.FINAL
    client.force_login(releaser)
    raw = download(client, issued)
    assert raw == bytes(ReportVersion.objects.get(pk=issued.pk).pdf)
    pages = pdf_text(raw)
    assert len(pages) > 1
    for number, page in enumerate(pages, start=1):
        assert f"Report {issued.code}" in page
        assert f"Page {number} of {len(pages)}" in page
    assert f"End of report {issued.code}" in pages[-1]
    pdf = flat(" ".join(pages))
    html, _page = rendered_version(client, issued)

    expected_specimens = [first, cassette, block, slide, sibling, rejected, second, aliquot]
    for text, start, end in ((pdf, "(", ")"), (html, "", "")):
        specimens = section(text, "Specimens", "Rejected specimens: not tested")
        identifiers = [specimen.display_code for specimen in expected_specimens]
        positions = [specimens.index(identifier) for identifier in identifiers]
        assert sorted(positions) == positions and len(set(positions)) == len(positions)
        assert f"Slide of {block.display_code}, made {slide.made_on.isoformat()}" in specimens
        assert f"Tissue cassette of {first.display_code}" in specimens
        slide_row = section(specimens, f"{slide.display_code} ", f"{sibling.display_code} ")
        assert own_collection.isoformat() in slide_row
        assert laboratory_date(accession.received_at).isoformat() in slide_row
        rejections = section(text, "Rejected specimens: not tested", "Deviations on receipt")
        assert rejected.display_code in rejections and leaked.label in rejections
        assert all(specimen.display_code not in rejections for specimen in (slide, aliquot))
        a = outcome_branch(text, slide, f"Specimen {aliquot.display_code} ·")
        b = text.split(f"Specimen {aliquot.display_code} ·", 1)[1]
        for branch, ancestor, own, other, albumin, glucose, comment, note in (
            (a, first, WARM, DELAYED, "18.0", "9.20", expected_values[0][3], expected_values[0][4]),
            (
                b,
                second,
                DELAYED,
                WARM,
                "41.0",
                "2.30",
                expected_values[1][3],
                expected_values[1][4],
            ),
        ):
            assert f"Made from {ancestor.display_code}, accepted with a deviation: {own}" in branch
            assert other not in branch
            assert albumin in branch and glucose in branch
            assert f"Comment: {comment}" in branch and note in branch
            assert f"Reviewed by {reviewer.username} on" in branch
        assert f"Specimen {rejected.display_code} ·" not in text
        alb = f"Alb line {start}ALB{end}"
        glu = f"Glu line {start}GLU{end}"
        assert f"{alb} 18.0 g/L 20 to 40 g/L Low" in a
        assert f"{glu} 9.20 mmol/L 4 to 8 mmol/L High" in a
        assert f"{alb} 41.0 g/L 20 to 40 g/L High" in b
        assert f"{glu} 2.30 mmol/L 4 to 8 mmol/L Low" in b
    assert f"Released by {releaser.username} on" in pdf


def test_rejected_specimens_cannot_have_a_branch_and_are_reported_without_results(
    client, accession, add, cs, leaked, releaser
):
    accepted = add(decision=Decision.ACCEPTED)
    child = derive(cs, accepted, DerivedKind.ALIQUOT)
    rejected = add(
        decision=Decision.REJECTED, rejection_reason=leaked.pk, rejection_note="Synthetic leak."
    )
    with pytest.raises(ValidationError, match=PARENT_INELIGIBLE):
        derive(cs, rejected, DerivedKind.ALIQUOT)
    with pytest.raises(ValidationError, match="Other specimens were made from this one"):
        correct_specimen(
            actor=cs,
            specimen_id=accepted.pk,
            expected_revision=Specimen.objects.get(pk=accepted.pk).revision,
            decision=Decision.REJECTED,
            rejection_reason=leaked.pk,
            reason_shown=leaked.label,
            rejection_note="Synthetic late observation.",
            reason="Synthetic review of receipt documentation.",
        )
    assert Specimen.objects.get(pk=accepted.pk).decision == Decision.ACCEPTED
    version = release(releaser, accession).version
    assert version.kind == Kind.FINAL
    client.force_login(releaser)
    page, _response = rendered_version(client, version)
    for text in (page, flat(" ".join(pdf_text(download(client, version))))):
        rejected_section = section(text, "Rejected specimens: not tested", "Results")
        assert rejected.display_code in rejected_section and leaked.label in rejected_section
        assert accepted.display_code not in rejected_section
        assert child.display_code not in rejected_section
        assert text.count("No tests were ordered.") == 1


def test_renamed_retired_panels_and_later_specimen_changes_preserve_released_bytes(
    client,
    accession,
    add,
    cs,
    tech,
    sup,
    releaser,
    panel,
    titre,
    value,
    make_test,
    clinpath,
    dog,
    serum,
):
    root = add(decision=Decision.DEVIATION, deviation="Synthetic warm tube.", report_statement=WARM)
    child = derive(cs, root, DerivedKind.ALIQUOT)
    extra = make_test("SYNTH-EXTRA", "Synthetic optional test", clinpath, [dog], [serum])
    group = create_panel(actor=sup, code="SYNTH-SET", name=OLD_PANEL, tests=[panel, titre, extra])
    orders = {
        order.test_code: order
        for order in order_panel(
            actor=tech,
            specimen_id=child.pk,
            expected_revision=child.revision,
            panel=group.pk,
            panel_revision_shown=group.current_revision.number,
            revisions_shown=shown(panel, titre, extra),
        )
    }
    finish(orders[panel.code], tech, releaser, dict(FULL_PANEL, HW=value("NEG").pk))
    cancel(cs, orders[extra.code])
    group = update_panel(
        actor=sup,
        panel_id=group.pk,
        expected_revision=group.revision,
        reason="Synthetic replacement of catalog wording.",
        name=NEW_PANEL,
        tests=[panel],
        is_active=False,
    )
    assert group.name == NEW_PANEL and not group.is_active

    client.force_login(releaser)
    first = release(releaser, accession).version
    assert first.kind == Kind.PRELIMINARY
    original_bytes = download(client, first)
    original_page, _response = rendered_version(client, first)
    record = ReportVersion.objects.get(pk=first.pk)
    original_frozen = record.content, record.release, record.content_sha256, record.pdf_sha256
    first_pdf = flat(" ".join(pdf_text(original_bytes)))
    panel_line = f"Panel: {OLD_PANEL} (SYNTH-SET)"
    for text in (original_page, first_pdf):
        assert text.count(panel_line) == 3
        assert NEW_PANEL not in text
        assert WARM in text
    for test, state in ((panel, "Reviewed"), (titre, "Pending"), (extra, "Cancelled")):
        assert f"{test.name} {test.code} {state} {panel_line}" in original_page
        assert f"{test.name} ({test.code}) {panel_line}" in first_pdf
    assert f"{titre.name} ({titre.code}) {panel_line} Pending: not reviewed yet" in first_pdf
    assert f"{extra.name} ({extra.code}) {panel_line} Cancelled: not tested" in first_pdf

    correct_specimen(
        actor=cs,
        specimen_id=root.pk,
        expected_revision=Specimen.objects.get(pk=root.pk).revision,
        report_statement=NEW_STATEMENT,
        reason="Synthetic clarification on the received specimen.",
    )
    corrected = correct_derived_specimen(
        actor=cs,
        specimen_id=child.pk,
        expected_revision=Specimen.objects.get(pk=child.pk).revision,
        parent_revision=Specimen.objects.get(pk=root.pk).revision,
        specimen_type=child.specimen_type_id,
        type_shown=child.specimen_type.name,
        kind=DerivedKind.EXTRACT,
        made_on=child.made_on,
        reason="Synthetic correction of how the derived specimen was prepared.",
    )
    assert corrected.display_code == child.display_code
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        name=NEW_TYPE,
        reason="Synthetic clarification of the catalog specimen type.",
    )
    finish(orders[titre.code], tech, releaser, {"RESULT": "Synthetic final titre finding."})
    second = release(releaser, accession).version
    assert second.kind == Kind.FINAL
    second_pdf = flat(" ".join(pdf_text(download(client, second))))
    second_page, _response = rendered_version(client, second)
    for text in (second_pdf, second_page):
        assert NEW_STATEMENT in text and WARM not in text
        assert f"Nucleic acid extract of {root.display_code}" in text
        assert f"Specimen {child.display_code} · {NEW_TYPE}" in text
        assert "Synthetic final titre finding." in text
        assert text.count(panel_line) == 3 and NEW_PANEL not in text
    assert json.loads(ReportVersion.objects.get(pk=second.pk).release)["replaces"] == [first.code]

    record.refresh_from_db()
    assert hashlib.sha256(record.content.encode()).hexdigest() == record.content_sha256
    assert (
        record.content,
        record.release,
        record.content_sha256,
        record.pdf_sha256,
    ) == original_frozen
    assert download(client, first) == bytes(record.pdf) == original_bytes
    later, replaced_page = rendered_version(client, first)
    assert later == original_page
    assert replaced_page.context["replaced_by"] == second.code
