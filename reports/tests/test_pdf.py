"""The PDF of a version, read back from the file: every element the roadmap lists, the report
number and page number on every page, and the end of report."""

import json
import os
import re

import pytest

from reports import pdf
from reports.models import ReportVersion
from reports.tests.conftest import LAB_NAME, finish, pdf_text, release
from results.tests.conftest import write_comment


def _text(version):
    return pdf_text(ReportVersion.objects.get(pk=version.pk).pdf)


def test_every_page_carries_the_report_number_and_its_page_number_and_the_last_line_ends_it(
    accession, reviewed_order, second, releaser
):
    version = release(releaser, accession).version
    pages = _text(version)
    for number, text in enumerate(pages, start=1):
        assert version.code in text
        assert f"Page {number} of {len(pages)}" in text
        assert LAB_NAME in text
    assert _ends(pages[-1], version)
    assert not any(f"End of report {version.code}" in text for text in pages[:-1])


def _ends(text, version):
    """Whether the last page's body ends with the end of report: after it come only the page's
    head and foot, which are drawn once the number of pages is known."""
    _body, found, tail = text.partition(f"End of report {version.code}")
    head = f"{LAB_NAME} {version.get_kind_display()} report {version.code}"
    foot = re.compile(rf"Report {re.escape(version.code)} Page \d+ of \d+")
    lines = [line.strip() for line in tail.splitlines() if line.strip()]
    return bool(found) and all(line == head or foot.fullmatch(line) for line in lines)


def test_the_pdf_prints_what_the_roadmap_lists(
    accession, reviewed_order, second, releaser, tech, rex
):
    write_comment(tech, second, "Synthetic comment on the titre.")
    first = release(releaser, accession).version
    text = "\n".join(_text(first))
    accession.refresh_from_db()
    # The laboratory's name and address.
    for part in (LAB_NAME, "200 Example Way", "Springfield, IL 62701"):
        assert part in text
    # The version, preliminary, and the pending test listed as pending.
    assert f"Preliminary report {first.code}" in text
    assert "This is the first version of this report." in text
    assert "Tests pending" in text
    assert "Antibody titre (TITRE)" in text
    assert "Pending: not reviewed yet" in text
    # The submitter, the owner, the animal with species, breed, sex and age.
    content = json.loads(ReportVersion.objects.get(pk=first.pk).content)
    assert content["submitter"]["organization"] in text
    assert accession.number in text
    animal = content["animals"][0]
    for part in (rex.number, rex.name, animal["species"], animal["sex"]):
        assert part in text
    # The specimen with its collection and receipt dates.
    specimen = content["specimens"][0]
    assert specimen["code"] in text
    assert specimen["collected_on"] in text
    assert specimen["received_at"][:10] in text
    # Each test with its values, units, intervals and flags, and who reviewed it.
    assert "Biochemistry panel (BIOPANEL)" in text
    for line in content["specimens"][0]["tests"][0]["lines"]:
        assert line["value"] in text
        if line.get("unit"):
            assert line["unit"] in text
    assert "Reviewed by" in text
    # Who released it.
    assert f"Released by {releaser.username}" in text

    finish(second, tech, releaser)
    final = release(releaser, accession).version
    text = "\n".join(_text(final))
    assert f"Final report {final.code}" in text
    assert f"This final report replaces the preliminary version {first.code}." in text
    assert "Comment: Synthetic comment on the titre." in text
    assert "Pending: not reviewed yet" not in text
    assert "Tests pending: 0." in text
    assert _ends(_text(final)[-1], final)


def test_rejected_specimens_and_deviation_statements_are_printed(
    accession, reviewed_order, releaser, add, leaked, tech, edta
):
    rejected = add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Leaked.")
    deviation = add(
        specimen_type=edta.pk,
        decision="deviation",
        deviation="Under-filled tube.",
        client_consulted=True,
        client_asked=True,
        report_statement="Synthetic statement: the cell counts may read low.",
    )
    version = release(releaser, accession).version
    text = "\n".join(_text(version))
    assert "Rejected specimens: not tested" in text
    assert rejected.code in text
    assert "Container leaked in transit" in text
    assert "Deviations on receipt" in text
    assert deviation.code in text
    assert "Synthetic statement: the cell counts may read low." in text


def test_a_character_the_font_cannot_draw_is_printed_as_its_code_point():
    assert pdf.printable("Rex 中") == "Rex [U+4E2D]"
    assert pdf.printable("é") == "é"
    assert pdf.printable("́x") == "[U+0301]x"
    assert pdf.printable("a​b") == "a[U+200B]b"
    assert pdf.printable("line\nnext") == "line\nnext"


def test_the_same_copy_and_release_give_the_same_bytes(accession, reviewed_order, releaser):
    version = ReportVersion.objects.get(pk=release(releaser, accession).version.pk)
    again = pdf.render(json.loads(version.content), json.loads(version.release))
    assert again == bytes(version.pdf)


@pytest.mark.skipif(not os.environ.get("REPORTS_PDF_SAMPLE"), reason="writes a sample PDF")
def test_write_a_sample(accession, reviewed_order, second, releaser):
    version = ReportVersion.objects.get(pk=release(releaser, accession).version.pk)
    with open(os.environ["REPORTS_PDF_SAMPLE"], "wb") as handle:
        handle.write(bytes(version.pdf))
    assert re.match(rb"%PDF-", bytes(version.pdf))


def test_the_collection_premises_is_printed_as_the_accession_gives_it(
    receive, rex, cs, clinic, add, tech, panel, value, releaser
):
    from accessions.tests.order_fixtures import place
    from clients.premises import demonstration_number
    from clients.services import create_site
    from reports.tests.conftest import FULL_PANEL
    from results.tests.conftest import complete, enter, review

    number = demonstration_number("ZZ1268")
    site = create_site(
        actor=cs,
        client_id=clinic.pk,
        kind="premises",
        name="North gate",
        premises_number=number,
        location_identifier="ZZ3421",
    )
    accession = receive(
        animals=[rex.pk],
        collection_premises=site.pk,
        premises_shown=[site.name, site.premises_number, site.location_identifier],
    )
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
    )
    order = place(tech, specimen, panel)[0]
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    complete(tech, order)
    review(releaser, order)
    version = release(releaser, accession).version
    text = "\n".join(_text(version))
    assert "Collection premises" in text
    assert "North gate" in text
    assert number in text
    assert "ZZ3421" in text
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    assert content["premises"]["premises_number"] == number
    if content["premises"]["demonstration"]:
        assert "(demonstration values)" in text
