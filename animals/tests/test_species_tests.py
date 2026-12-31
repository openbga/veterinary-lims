"""Which tests offered for a species have reference intervals: catalog.selectors.tests_for_species
and the Tests for <species> panel of a species' page (who sees it, its rows and their counts of
lines with an interval in use, the line under it, its empty state and its query budget). Synthetic
data only."""

import datetime

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from animals.models import Species
from catalog import intervals
from catalog.intervals import UNCLAIMED, create_interval
from catalog.lab_tests import add_component, create_test
from catalog.models import (
    ChoiceList,
    Component,
    Coolant,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    Unit,
)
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

    def make(code, name, *, species=(), numeric=(), text=False, mic=False):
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
        if mic:
            drugs = ChoiceList.objects.create(code="DRUGS", name="Example drugs")
            add_component(
                actor=keeper,
                test_id=test.pk,
                code="MIC",
                name="Example MIC",
                kind=ResultKind.MIC,
                choice_list=drugs,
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
    """Dog and cat tests: a profile with three lines (for a dog, one with an interval in use for
    every animal, one with sex bands only, one ended),
    a test for every species with one line and a cat interval only, a text-only test and a
    susceptibility test (no line takes an interval), a cat-only test, and three tests that cannot
    be ordered: a retired one, one whose only line is retired and one without a revision."""
    profile = catalog_of("PROF", "Example profile", species=[dog, cat], numeric=("A", "B", "C"))
    interval(profile, "A", dog)
    interval(profile, "B", dog, sex="male")
    interval(profile, "B", dog, sex="female")
    interval(profile, "C", dog, valid_from=days(-90), valid_to=days(-1))  # ended
    interval(profile, "A", cat)
    anyone = catalog_of("ANY", "Example any species", numeric=("X",), text=True)
    interval(anyone, "X", cat)
    words = catalog_of("WORDS", "Example narrative", species=[dog], text=True)
    catalog_of("AST", "Example susceptibility", species=[dog], mic=True)
    feline = catalog_of("FEL", "Example feline only", species=[cat], numeric=("F",))
    retired = catalog_of("OLD", "Example retired", species=[dog], numeric=("R",))
    Test.objects.filter(pk=retired.pk).update(is_active=False)
    emptied = catalog_of("EMPTIED", "Example emptied", species=[dog], numeric=("E",))
    Component.objects.filter(test=emptied).update(is_active=False)
    # Inserted without a revision, as an import may leave one: never ordered, so left out.
    draft = Test.objects.create(code="DRAFT", name="Example draft", section=profile.section)
    Component.objects.create(
        test=draft,
        code="D",
        name="Line D",
        kind=ResultKind.NUMERIC,
        unit=Unit.objects.get(code="MG-DL"),
        decimals=1,
        order=1,
    )
    return {"profile": profile, "anyone": anyone, "words": words, "feline": feline}


def test_the_selector_sorts_the_tests_for_a_species_in_two_queries(lab, dog):
    with CaptureQueriesContext(connection) as queries:
        found = tests_for_species(dog)
    assert len(queries) == 2
    assert [(r.test.code, r.lines, r.covered, r.partial, r.label) for r in found.numeric] == [
        ("ANY", 1, 0, 0, "0 of 1 line"),
        ("PROF", 3, 1, 1, "1 of 3 lines"),  # B's bands are for male and female dogs only
    ]
    assert not any(r.complete for r in found.numeric)
    # A susceptibility line reports a number, but it takes breakpoints, not an interval.
    assert [test.code for test in found.without_numeric] == ["WORDS", "AST"]
    # Retired, emptied and never-revised tests cannot be ordered: on none of the three lists.
    assert [test.code for test in found.not_offered] == ["FEL"]


def test_a_retired_lines_interval_is_not_counted_and_every_line_covered_is_complete(
    lab, interval, dog, cat
):
    # B has dog bands in use and C, besides its ended interval, one for every dog from today:
    # retired, neither counts (covered never exceeds lines), and A alone is left.
    interval(lab["profile"], "C", dog, valid_from=days(0))
    Component.objects.filter(test=lab["profile"], code__in=("B", "C")).update(is_active=False)
    profile = {r.test.code: r for r in tests_for_species(dog).numeric}["PROF"]
    assert (profile.lines, profile.covered, profile.partial, profile.complete) == (1, 1, 0, True)
    found = {r.test.code: r for r in tests_for_species(cat).numeric}
    assert found["ANY"].label == "1 of 1 line" and found["ANY"].complete
    assert found["FEL"].label == "0 of 1 line"


@pytest.mark.parametrize(
    ("starts", "ends", "counted"),
    [
        (0, None, True),  # starts today
        (1, None, False),  # starts tomorrow
        (-30, 0, False),  # its end day, the first day it no longer applies, is today
        (-30, 1, True),  # ends tomorrow: still in use today
    ],
)
def test_an_interval_counts_from_its_first_day_until_its_end_day(
    catalog_of, interval, cat, starts, ends, counted
):
    test = catalog_of("EDGE", "Example edge", species=[cat], numeric=("E",))
    interval(test, "E", cat, valid_from=days(starts), valid_to=None if ends is None else days(ends))
    (row,) = tests_for_species(cat).numeric
    assert row.covered == (1 if counted else 0)


def test_the_day_asked_about_decides_which_intervals_are_in_use(lab, dog):
    def profile(on):
        return {r.test.code: r for r in tests_for_species(dog.pk, on=on).numeric}["PROF"].covered

    assert profile(days(0)) == 1  # A (B's bands are for some dogs only)
    assert profile(days(-2)) == 2  # A, and C, which ended yesterday
    assert profile(days(-31)) == 1  # A and B started 30 days ago; C was in use
    assert profile(days(-91)) == 0  # before any of them


def test_a_line_counts_once_an_interval_is_for_every_animal(lab, interval, dog):
    def profile():
        row = {r.test.code: r for r in tests_for_species(dog).numeric}["PROF"]
        return row.covered, row.partial

    assert profile() == (1, 1)
    interval(lab["profile"], "B", dog)  # beside the sex bands, for a dog whose sex is unknown
    assert profile() == (2, 0)


def test_a_line_ending_within_30_days_still_counts_and_says_when(
    client, keeper, catalog_of, interval, cat
):
    test = catalog_of("SOON", "Example ending soon", species=[cat], numeric=("S",))
    interval(test, "S", cat, valid_to=days(10))
    (row,) = tests_for_species(cat).numeric
    assert (row.covered, row.complete, row.ending, row.ends_on) == (1, True, 1, days(10))
    client.force_login(keeper)
    html = panel_html(page(client, cat))
    assert '<span class="vr-status vr-status-plain" data-tone="success">' in html
    assert 'data-tone="warning"' not in html
    assert f'1 line ends on <time datetime="{days(10):%Y-%m-%d}">{days(10):%Y-%m-%d}</time>' in html


def test_a_demonstration_interval_brings_the_test_pages_notice(
    client, keeper, catalog_of, interval, cat
):
    test = catalog_of("DEMO", "Example demonstration", species=[cat], numeric=("M", "N"))
    interval(test, "M", cat)
    client.force_login(keeper)
    assert not tests_for_species(cat).demo
    assert "Demonstration values" not in panel_html(page(client, cat))
    interval(test, "N", cat, sex="male", is_demo=True)  # counted for some cats only
    assert tests_for_species(cat).demo
    html = panel_html(page(client, cat))
    assert "Demonstration values" in html
    assert "must not be used to interpret results" in html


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
    words = strip_tags(html)
    assert "Tests for Dog" in words
    profile = reverse("catalog:test-detail", args=[lab["profile"].pk])
    assert f'<a class="vr-row-link" href="{profile}"><bdi>Example profile</bdi></a>' in html
    assert "1 of 3 lines" in html and "0 of 1 line" in html
    assert '<span class="d-block small vr-muted">1 line for some animals only</span>' in html
    assert "Demonstration values" not in html
    assert html.count('data-tone="warning"') == 2  # missing intervals are amber
    assert "2 tests offered for Dog have no line that takes a reference interval." in words
    assert "Not offered for Dog: Example feline only." in words
    for left_out in ("Example retired", "Example emptied", "Example draft"):
        assert left_out not in html


def test_a_complete_test_is_marked_done_and_an_incomplete_one_amber(client, keeper, lab, cat):
    client.force_login(keeper)
    html = panel_html(page(client, cat))
    assert "Tests for Cat" in strip_tags(html)
    # The any-species test's one line has a cat interval: done. The profile has 1 of 3.
    assert '<span class="vr-status vr-status-plain" data-tone="success">' in html
    assert "1 of 1 line" in html and "1 of 3 lines" in html
    assert "for some animals only" not in html  # the cat intervals are for every cat
    assert html.count('data-tone="warning"') == 2  # the profile and the feline-only test
    # Every test offered for a cat has a numeric line: the note opens on the tests not offered.
    assert '<p class="small vr-muted">Not offered for <bdi>Cat</bdi>: <a ' in html


def test_a_species_with_no_test_taking_an_interval_says_so(client, keeper, lab):
    hamster = Species.objects.create(code="HAMSTER", common_name="Hamster", group="rodent")
    client.force_login(keeper)
    html = panel_html(page(client, hamster))
    assert "Example any species" in html  # offered for every species
    Component.objects.filter(test=lab["anyone"], code="X").update(is_active=False)
    html = panel_html(page(client, hamster))
    assert "No test offered for this species takes a reference interval" in html
    assert "1 test offered for Hamster has no line that takes a reference interval." in strip_tags(
        html
    )


def test_more_than_ten_tests_not_offered_are_listed_behind_a_disclosure(
    client, keeper, catalog_of, lab, dog, cat
):
    client.force_login(keeper)
    for index in range(9):  # with the feline-only test, ten not offered for a dog
        catalog_of(f"FEL{index}", f"Example feline {index}", species=[cat], text=True)
    html = panel_html(page(client, dog))
    assert "Not offered for <bdi>Dog</bdi>: <a " in html and "<details" not in html
    catalog_of("FEL9", "Example feline 9", species=[cat], text=True)
    html = panel_html(page(client, dog))
    assert "Not offered for Dog:" not in strip_tags(html)
    assert (
        "2 tests offered for Dog have no line that takes a reference interval. "
        "11 tests are not offered for Dog."
    ) in strip_tags(html)
    disclosure = html[html.index('<details class="vr-disclosure') : html.index("</details>")]
    assert "<summary>11 tests not offered for <bdi>Dog</bdi></summary>" in disclosure
    feline = reverse("catalog:test-detail", args=[lab["feline"].pk])
    assert (
        f'<a href="{feline}"><span class="vr-id-text">Example feline only</span></a>' in disclosure
    )
    assert disclosure.count("<a ") == 11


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
    assert len(response.context["species_tests"].numeric) == 7
    reads = [q["sql"] for q in after if 'FROM "catalog_referenceinterval"' in q["sql"]]
    assert len(reads) == 1, reads
    assert len(after) == len(before)
