"""What the laboratory is ready to test for a species: catalog.selectors.tests_for_species and the
Tests for <species> panel of a species' page (who sees it, its rows and their counts of lines with
an interval in use, the line under it, its empty state and its query budget). Synthetic data
only."""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from animals.models import Species
from catalog import intervals
from catalog.intervals import UNCLAIMED, create_interval
from catalog.lab_tests import add_component, create_test
from catalog.models import Component, Coolant, ResultKind, Section, SpecimenType, Unit
from catalog.selectors import tests_for_species

from .conftest import READERS

pytestmark = pytest.mark.django_db


def days(offset):
    return intervals.today() + datetime.timedelta(days=offset)


@pytest.fixture
def cat(db):
    return Species.objects.create(code="CAT", common_name="Cat", group="feline")


@pytest.fixture
def catalog_of(keeper):
    """Make a test with numeric lines (codes) and, optionally, a text line."""
    section = Section.objects.create(code="CLINPATH", name="Clinical pathology")
    serum = SpecimenType.objects.create(code="SERUM", name="Serum", coolant=Coolant.COLD_PACKS)
    unit = Unit.objects.create(code="MG-DL", symbol="mg/dL")

    def make(code, name, *, species=(), numeric=(), text=False):
        test = create_test(
            actor=keeper,
            code=code,
            name=name,
            section=section,
            species=list(species),
            specimen_types=[serum],
        )
        for line in numeric:
            add_component(
                actor=keeper,
                test_id=test.pk,
                code=line,
                name=f"Line {line}",
                kind=ResultKind.NUMERIC,
                unit=unit,
                decimals=1,
            )
        if text:
            add_component(
                actor=keeper, test_id=test.pk, code="NOTE", name="Comment", kind=ResultKind.TEXT
            )
        return test

    return make


@pytest.fixture
def interval(keeper):
    def make(test, code, species, **details):
        details.setdefault("valid_from", days(-30))
        return create_interval(
            unit_shown=UNCLAIMED,
            actor=keeper,
            component=test.components.get(code=code),
            species=species,
            low="1",
            high="2",
            source="Synthetic study",
            **details,
        )

    return make


@pytest.fixture
def lab(catalog_of, interval, dog, cat):
    """Dog and cat tests: a profile with three lines (two with a dog interval in use, one ended),
    a test for every species with one line and a cat interval only, a text-only test, a cat-only
    test and a retired test."""
    profile = catalog_of("PROF", "Example profile", species=[dog, cat], numeric=("A", "B", "C"))
    interval(profile, "A", dog)
    interval(profile, "B", dog, sex="male")
    interval(profile, "B", dog, sex="female")
    interval(profile, "C", dog, valid_from=days(-90), valid_to=days(-1))  # ended
    interval(profile, "A", cat)
    anyone = catalog_of("ANY", "Example any species", numeric=("X",), text=True)
    interval(anyone, "X", cat)
    words = catalog_of("WORDS", "Example narrative", species=[dog], text=True)
    feline = catalog_of("FEL", "Example feline only", species=[cat], numeric=("F",))
    retired = catalog_of("OLD", "Example retired", species=[dog], numeric=("R",))
    type(retired).objects.filter(pk=retired.pk).update(is_active=False)
    return {"profile": profile, "anyone": anyone, "words": words, "feline": feline}


def test_the_selector_sorts_the_tests_for_a_species_in_two_queries(lab, dog):
    with CaptureQueriesContext(connection) as queries:
        found = tests_for_species(dog)
    assert len(queries) == 2
    assert [(r.test.code, r.lines, r.covered, r.label) for r in found.ready] == [
        ("ANY", 1, 0, "0 of 1 line"),
        ("PROF", 3, 2, "2 of 3 lines"),
    ]
    assert not any(r.complete for r in found.ready)
    assert [test.code for test in found.without_numbers] == ["WORDS"]
    assert [test.code for test in found.not_offered] == ["FEL"]


def test_a_retired_line_is_not_counted_and_every_line_covered_is_complete(lab, cat):
    Component.objects.filter(test=lab["profile"], code__in=("B", "C")).update(is_active=False)
    found = {r.test.code: r for r in tests_for_species(cat).ready}
    assert (found["PROF"].lines, found["PROF"].covered, found["PROF"].complete) == (1, 1, True)
    assert found["ANY"].label == "1 of 1 line" and found["FEL"].label == "0 of 1 line"


def page(client, species):
    response = client.get(reverse("animals:species-detail", args=[species.pk]))
    assert response.status_code == 200
    return response


def panel_html(response):
    html = response.content.decode()
    start = html.index('aria-labelledby="species-tests-heading"')
    return html[start : html.index("</section>", start)]


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_sees_the_tests_for_the_species(client, make_user, lab, dog, role):
    client.force_login(make_user(f"reader-{role}", role))
    html = panel_html(page(client, dog))
    assert "Tests for Dog" in html
    profile = reverse("catalog:test-detail", args=[lab["profile"].pk])
    assert f'<a class="vr-row-link" href="{profile}">Example profile</a>' in html
    assert "2 of 3 lines" in html and "0 of 1 line" in html
    assert "1 test offered for Dog reports no numeric results." in html
    assert "Not offered for Dog:" in html and "Example feline only" in html
    assert "Example retired" not in html
    assert 'data-tone="danger"' not in html  # missing intervals are amber, never red


def test_a_complete_test_is_marked_done_and_an_incomplete_one_amber(client, keeper, lab, cat):
    client.force_login(keeper)
    html = panel_html(page(client, cat))
    assert "Tests for Cat" in html
    # The any-species test's one line has a cat interval: done. The profile has 1 of 3.
    assert '<span class="vr-status vr-status-plain" data-tone="success">' in html
    assert "1 of 1 line" in html and "1 of 3 lines" in html
    assert html.count('data-tone="warning"') == 2  # the profile and the feline-only test


def test_a_species_with_no_test_reporting_numbers_says_so(client, keeper, lab):
    hamster = Species.objects.create(code="HAMSTER", common_name="Hamster", group="rodent")
    client.force_login(keeper)
    html = panel_html(page(client, hamster))
    assert "Example any species" in html  # offered for every species
    Component.objects.filter(test=lab["anyone"], code="X").update(is_active=False)
    html = panel_html(page(client, hamster))
    assert "No tests report numbers for this species" in html
    assert "1 test offered for Hamster reports no numeric results." in html


def test_the_panel_keeps_its_query_budget(client, make_user, catalog_of, interval, lab, dog):
    client.force_login(make_user("reader-budget", "technologist"))
    page(client, dog)  # the frame's first-request work
    with CaptureQueriesContext(connection) as before:
        page(client, dog)
    for index in range(5):
        test = catalog_of(f"MORE{index}", f"Example more {index}", species=[dog], numeric="PQ")
        interval(test, "P", dog)
    with CaptureQueriesContext(connection) as after:
        response = page(client, dog)
    assert len(response.context["species_tests"].ready) == 7
    reads = [q["sql"] for q in after if 'FROM "catalog_referenceinterval"' in q["sql"]]
    assert len(reads) == 1, reads
    assert len(after) == len(before)
