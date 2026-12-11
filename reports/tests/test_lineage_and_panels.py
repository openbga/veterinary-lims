"""A report on the train's base, which has derived specimens and panels: the specimens are listed
as accessions.specimen_selectors.specimens_with_lineage gives them (a derived specimen under its
parent, with what it was made from), results on a derived specimen are printed under its own
identifier with the deviation statement of its received specimen, and a test ordered from a panel
names the panel as the order shows it. Read back from the PDF and from the version's page.
Synthetic data."""

import json

from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.order_models import OrderedTest
from accessions.orders import order_panel
from accessions.specimen_models import DerivedKind, Specimen
from accessions.tests.order_fixtures import place, shown
from catalog.models import Panel, Test
from catalog.panels import create_panel
from reports.models import Kind, ReportVersion
from reports.tests.conftest import FULL_PANEL, pdf_text, release
from results.tests.conftest import complete, enter, review

STATEMENT = "Synthetic statement: the serum was warm on arrival; enzyme activities may read low."


def flat(version):
    """The PDF's text with every run of white space as one space (a table cell may wrap)."""
    stored = ReportVersion.objects.get(pk=version.pk)
    return " ".join(" ".join(pdf_text(stored.pdf)).split())


def derive(actor, parent, kind=DerivedKind.ALIQUOT):
    return add_derived_specimen(
        actor=actor,
        parent_id=parent.pk,
        expected_revision=Specimen.objects.get(pk=parent.pk).revision,
        specimen_type=parent.specimen_type,
        type_shown=parent.specimen_type.name,
        kind=kind,
        made_on=laboratory_today(),
    )


def reviewed(order, tech, releaser, value):
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    complete(tech, order)
    review(releaser, order)
    return OrderedTest.objects.get(pk=order.pk)


def test_a_derived_specimen_is_listed_under_its_parent_and_its_results_carry_the_deviation(
    client, accession, add, cs, tech, releaser, panel, value, edta, rex
):
    received = add(
        decision="deviation",
        deviation="Warm on arrival.",
        client_consulted=True,
        client_asked=True,
        report_statement=STATEMENT,
    )
    aliquot = derive(cs, received)
    later = add(specimen_type=edta.pk, decision="accepted")  # after the first's branch
    reviewed(place(tech, aliquot, panel)[0], tech, releaser, value)

    version = release(releaser, accession).version
    assert version.kind == Kind.FINAL  # the aliquot has no receipt decision of its own to wait for
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    listed = [specimen["code"] for specimen in content["specimens"]]
    assert listed == [received.code, aliquot.code, later.code]
    copied = content["specimens"][1]
    assert (copied["derived"], copied["parent"], copied["received"]) == (
        "Aliquot",
        received.code,
        received.code,
    )
    assert copied["received_statement"] == STATEMENT
    assert copied["made_on"] == aliquot.made_on.isoformat()
    assert [test["state"] for test in copied["tests"]] == ["reviewed"]
    assert "parent" not in content["specimens"][0] and "parent" not in content["specimens"][2]

    text = flat(version)
    table = text[text.index("Specimens") : text.index("Deviations on receipt")]
    assert table.index(received.code) < table.index(aliquot.code) < table.index(later.code)
    assert f"Aliquot of {received.code}, made {aliquot.made_on.isoformat()}" in table
    results = text[text.index("Results") :]
    assert f"Specimen {aliquot.code} · Serum" in results
    assert f"Aliquot of {received.code}" in results
    assert f"Made from {received.code}, accepted with a deviation: {STATEMENT}" in results
    assert "Biochemistry panel (BIOPANEL)" in results

    client.force_login(releaser)
    page = client.get(reverse("reports:version", kwargs={"pk": version.pk})).content.decode()
    assert f"Aliquot of {received.code}, made {aliquot.made_on.isoformat()}" in page
    assert f"Made from {received.code}, accepted with a deviation: {STATEMENT}" in page


def test_a_slide_of_a_block_is_listed_in_its_branch_and_takes_no_statement_without_a_deviation(
    accession, specimen, cs, tech, releaser, panel, value
):
    block = derive(cs, specimen, DerivedKind.BLOCK)
    slide = derive(cs, block, DerivedKind.SLIDE)
    reviewed(place(tech, slide, panel)[0], tech, releaser, value)
    version = release(releaser, accession).version
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    assert [s["code"] for s in content["specimens"]] == [specimen.code, block.code, slide.code]
    copied = content["specimens"][2]
    assert (copied["derived"], copied["parent"], copied["received"]) == (
        "Slide",
        block.code,
        specimen.code,
    )
    assert copied["received_statement"] == ""
    text = flat(version)
    assert f"Slide of {block.code}" in text and f"Tissue block of {specimen.code}" in text
    assert "accepted with a deviation" not in text


def test_a_test_ordered_from_a_panel_names_the_panel_as_the_order_shows_it(
    client, accession, specimen, sup, tech, releaser, panel, titre, value
):
    wellness = create_panel(
        actor=sup, code="WELLNESS", name="Synthetic wellness panel", tests=[panel, titre]
    )
    revision = Panel.objects.select_related("current_revision").get(pk=wellness.pk)
    orders = order_panel(
        actor=tech,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        panel=wellness.pk,
        panel_revision_shown=revision.current_revision.number,
        revisions_shown=shown(*Test.objects.filter(pk__in=[panel.pk, titre.pk])),
    )
    biochemistry = next(order for order in orders if order.test_code == "BIOPANEL")
    assert biochemistry.panel_code == "WELLNESS"
    reviewed(biochemistry, tech, releaser, value)  # the titre stays pending: R1 is preliminary

    version = release(releaser, accession).version
    assert version.kind == Kind.PRELIMINARY
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    tests = {test["code"]: test for test in content["specimens"][0]["tests"]}
    for code in ("BIOPANEL", titre.code):
        assert (tests[code]["panel"], tests[code]["panel_name"]) == (
            "WELLNESS",
            "Synthetic wellness panel",
        )
    text = flat(version)
    assert text.count("Panel: Synthetic wellness panel (WELLNESS)") == 2  # reviewed and pending
    client.force_login(releaser)
    page = client.get(reverse("reports:version", kwargs={"pk": version.pk})).content.decode()
    assert page.count("Panel: Synthetic wellness panel (WELLNESS)") == 2


def test_a_test_ordered_on_its_own_names_no_panel(accession, reviewed_order, releaser):
    version = release(releaser, accession).version
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    assert "panel" not in content["specimens"][0]["tests"][0]
    assert "Panel:" not in flat(version)
