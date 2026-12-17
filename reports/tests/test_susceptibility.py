"""A reviewed susceptibility in the frozen report, its PDF and data, and its amendment.

Invented drugs, organisms and limits throughout."""

import json

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from catalog import breakpoints
from reports.models import ReportVersion
from reports.report_data import SUSCEPTIBILITY_SCHEMA
from reports.tests.conftest import pdf_text, release
from reports.tests.test_amendments import amend
from reports.tests.test_report_data_downloads import csv_rows, route
from results.tests.conftest import complete, review
from results.tests.test_derived_specimens import derive  # noqa: F401
from results.tests.test_susceptibility import ast, identify, measure  # noqa: F401

pytestmark = pytest.mark.django_db


def test_a_reviewed_susceptibility_prints_a_table_per_isolate_and_is_amended(
    ast,  # noqa: F811
    accession,
    tech,
    releaser,
    sup,
    client,
):
    x = ast
    identify(tech, x, x.organism)
    row = measure(tech, x, (x.drug_a, "<=0.5"), (x.drug_b, "64"))
    for order in (x.culture_order, x.order):
        complete(tech, order)
        review(releaser, order)
    version = release(releaser, accession).version
    content = json.loads(ReportVersion.objects.get(pk=version.pk).content)
    lines = [
        line
        for specimen in content["specimens"]
        for test in specimen["tests"]
        for line in test.get("lines", ())
        if "susceptibility" in line
    ]
    (line,) = lines
    table = line["susceptibility"]
    assert table["organism"] == "Example organism A"
    assert [r["interpretation"] for r in table["rows"]] == ["Susceptible", "Resistant"]
    assert "Synthetic test table, Edition 1" in table["rows"][0]["breakpoint"]

    text = " ".join(" ".join(pdf_text(version.pdf)).split())
    for expected in ("Example drug A", "≤0.5", "Susceptible", "Resistant", "Breakpoint used"):
        assert expected in text

    client.force_login(releaser)
    html = client.get(reverse("reports:version", args=[version.pk])).content.decode()
    assert "Example drug B" in html and "Breakpoint: " in html

    data = json.loads(client.get(route("staff", "json", version.pk)).content)
    assert data["schema"] == SUSCEPTIBILITY_SCHEMA
    rows = csv_rows(client.get(route("staff", "csv", version.pk)).content)
    drugs = [r for r in rows if r["component_name"] in ("Example drug A", "Example drug B")]
    assert [(r["result"], r["flag"]) for r in drugs] == [
        ("≤0.5", "Susceptible"),
        ("64", "Resistant"),
    ]

    # An amendment reopens the line; completing it unchanged is refused.
    amend(sup, accession, row, reason="Value transcribed wrongly.")
    with pytest.raises(ValidationError):
        complete(tech, x.order)
    measure(tech, x, (x.drug_a, "<=0.5"), (x.drug_b, "16"), reason="Transcription corrected.")
    complete(tech, x.order)
    review(releaser, x.order)
    amended = release(releaser, accession).version
    assert ReportVersion.objects.count() == 2
    text = " ".join(" ".join(pdf_text(amended.pdf)).split())
    assert "16" in text and "Intermediate" not in text


def test_a_species_correction_works_the_susceptibility_again_for_the_new_species(
    ast,  # noqa: F811
    accession,
    subject,
    cattle,
    tech,
    releaser,
    sup,
):
    x = ast
    identify(tech, x, x.organism)
    row = measure(tech, x, (x.drug_a, "<=0.5"))
    assert row.susceptibility["rows"][0]["interpretation"] == "susceptible"
    for order in (x.culture_order, x.order):
        complete(tech, order)
        review(releaser, order)
    release(releaser, accession)
    culture = x.culture_order.results.get()
    changes = {subject.pk: {"species": cattle, "breed": None, "sex": "female"}}
    # The interpretation was worked for the species: the line must be named.
    with pytest.raises(ValidationError, match="changes the judgement"):
        amend(sup, accession, culture, animals=changes)
    instruction = amend(sup, accession, culture, row, animals=changes)
    assert instruction.targets.get(original__result=row).rejudged
    row.refresh_from_db()
    # Worked again from the value as typed: no breakpoint is kept for cattle here.
    assert row.revision == 2 and row.susceptibility["species"]["code"] == "CATTLE"
    assert row.susceptibility["rows"][0]["value"] == "≤0.5"
    assert row.susceptibility["rows"][0]["note"] == breakpoints.NO_BREAKPOINT
    assert row.revisions.get(number=1).susceptibility["rows"][0]["interpretation"] == (
        "susceptible"
    )
    complete(tech, x.order)
