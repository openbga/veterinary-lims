"""Which species each test has reference intervals for: catalog.intervals.coverage and the Reference
intervals by species panel of a test's page (who sees it, its rows, columns and cells, the
demonstration notice, the states with no interval, and its one query). Synthetic data only."""

import datetime
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from animals.models import Breed, Species, TaxonomicGroup
from catalog import intervals
from catalog.intervals import UNCLAIMED, coverage, create_interval
from catalog.lab_tests import add_component, create_test
from catalog.models import Component, ResultKind, Section, Unit

from .conftest import READERS

pytestmark = pytest.mark.django_db
PANEL = "Reference intervals by species"


def days(offset):
    return intervals.today() + datetime.timedelta(days=offset)


@pytest.fixture
def section(db):
    return Section.objects.create(code="CLINPATH", name="Clinical pathology")


@pytest.fixture
def mg(db):
    return Unit.objects.create(code="MG-DL", symbol="mg/dL")


@pytest.fixture
def profile(keeper, section, dog, cat, whole_blood, mg):
    """A dog and cat test with four numeric lines (printed Urea, Creatinine, Calcium, then Old
    line, which retire() retires) and a text line."""
    test = create_test(
        actor=keeper,
        code="CHEM-X",
        name="Example chemistry",
        section=section,
        species=[dog, cat],
        specimen_types=[whole_blood],
    )
    for code, name, order in (("CREA", "Creatinine", 2), ("BUN", "Urea", 1), ("CA", "Calcium", 3)):
        add_component(
            actor=keeper,
            test_id=test.pk,
            code=code,
            name=name,
            kind=ResultKind.NUMERIC,
            unit=mg,
            decimals=1,
            order=order,
        )
    add_component(
        actor=keeper,
        test_id=test.pk,
        code="OLD",
        name="Old line",
        kind="numeric",
        unit=mg,
        decimals=1,
        order=4,
    )
    add_component(actor=keeper, test_id=test.pk, code="NOTE", name="Comment", kind="text", order=5)
    return test


def retire(profile):
    Component.objects.filter(test=profile, code="OLD").update(is_active=False)


@pytest.fixture
def add(keeper, profile, dog):
    def make(code, species=None, **details):
        details.setdefault("low", "1.0")
        details.setdefault("high", "2.0")
        details.setdefault("valid_from", days(-100))
        return create_interval(
            unit_shown=UNCLAIMED,
            actor=keeper,
            component=profile.components.get(code=code),
            species=species or dog,
            source="Synthetic study",
            **details,
        )

    return make


def page(client, test):
    response = client.get(reverse("catalog:test-detail", args=[test.pk]))
    assert response.status_code == 200
    return response


def panel_html(response):
    html = response.content.decode()
    start = html.index('aria-labelledby="interval-coverage-heading"')
    return html[start : html.index("</section>", start)]


def cells(response):
    return {
        (row["component"].code, cell["species"].code): cell
        for row in response.context["coverage"]["rows"]
        for cell in row["cells"]
    }


# The reading


def test_coverage_groups_the_intervals_in_use_most_general_first(add, profile, dog, cat):
    every = add("CREA", low="0.5", high="1.6")
    young = add("CREA", age_under=1, age_under_unit="years", low="0.3", high="1.2")
    add("BUN", species=cat)
    add("BUN", valid_from=days(-300), valid_to=days(-10))  # ended
    add("CA", valid_from=days(5))  # not yet in use
    add("OLD")
    retire(profile)  # a retired line
    with CaptureQueriesContext(connection) as queries:
        found = coverage(profile, intervals.today())
    assert len(queries) == 1
    crea, bun = (profile.components.get(code=code) for code in ("CREA", "BUN"))
    assert set(found) == {(crea.pk, dog.pk), (bun.pk, cat.pk)}
    split = found[crea.pk, dog.pk]
    assert split.intervals == (every, young)
    assert split.interval is None and split.split == "by age"
    assert found[bun.pk, cat.pk].interval is not None and found[bun.pk, cat.pk].split == ""


def test_coverage_names_what_the_bands_split_by_and_an_end_within_thirty_days(add, dog):
    beagle = Breed.objects.create(species=dog, name="Beagle")
    add("CREA")
    add("CREA", sex="male", low="0.6")
    add("CREA", age_from=7, age_from_unit="years", low="0.7")
    add("CREA", breed=beagle, low="0.8")
    soon = add("BUN", valid_to=days(30))
    add("CA", valid_to=days(31))
    found = coverage(soon.component.test, intervals.today())
    by_code = {cover.intervals[0].component.code: cover for cover in found.values()}
    assert by_code["CREA"].split == "by sex, age and breed"
    assert by_code["BUN"].ends_on == days(30)
    assert by_code["CA"].ends_on is None
    with pytest.raises(TypeError):
        coverage(soon.component.test, datetime.datetime.now())


# The panel


def test_every_staff_role_sees_the_panel(client, make_user, profile, add):
    add("CREA")
    for role in READERS:
        client.force_login(make_user(f"reader-{role}", role))
        assert PANEL in page(client, profile).content.decode(), role


def test_rows_are_the_active_numeric_lines_in_print_order_and_columns_the_offered_species(
    client, keeper, profile, add, dog, cat
):
    single = add("CREA", low="0.5", high="1.6")
    add("BUN", low="8", high="28")
    add("BUN", sex="female", low="7", high="26")
    add("OLD")
    retire(profile)
    client.force_login(keeper)
    response = page(client, profile)
    coverage_ = response.context["coverage"]
    assert [row["component"].code for row in coverage_["rows"]] == ["BUN", "CREA", "CA"]
    assert [item.code for item in coverage_["columns"]] == ["CAT", "DOG"]
    assert not coverage_["every_species"] and not coverage_["others"]
    found = cells(response)

    one = found["CREA", "DOG"]
    assert (one["text"], one["state"], one["tone"]) == ("0.5 to 1.6 mg/dL", "Set", "success")
    assert one["url"] == reverse("catalog:interval-detail", args=[single.pk])

    bands = found["BUN", "DOG"]
    assert (bands["text"], bands["state"]) == ("2 intervals, by sex", "Set")
    listed = client.get(bands["url"])
    assert sorted(i.low for i in listed.context["page_obj"]) == [7, 8]

    none = found["CA", "CAT"]
    assert (none["text"], none["state"], none["tone"]) == ("", "None", "warning")
    listed = client.get(none["url"])
    assert not listed.context["filter_form"].errors
    assert not list(listed.context["page_obj"])

    html = panel_html(response)
    assert "2 intervals, by sex" in html and "0.5 to 1.6 mg/dL" in html
    assert "Old line" not in html and "Comment" not in html
    assert 'data-tone="danger"' not in html  # never red
    assert "Every other species" not in html


def test_a_narrower_single_interval_says_who_it_is_for_and_an_end_says_when(
    client, keeper, profile, add
):
    add("CREA", sex="female_spayed")
    end = days(12)
    add("BUN", valid_to=end)
    client.force_login(keeper)
    response = page(client, profile)
    found = cells(response)
    assert found["CREA", "DOG"]["only"] == "Spayed female"
    assert "Spayed female only" in panel_html(response)
    ending = found["BUN", "DOG"]
    assert (ending["state"], ending["tone"]) == (f"Ends on {end:%Y-%m-%d}", "warning")


def test_demonstration_values_are_named_in_the_panel(client, keeper, profile, add):
    add("CREA")
    client.force_login(keeper)
    assert "Demonstration values" not in panel_html(page(client, profile))
    add("BUN", is_demo=True)
    assert "Demonstration values" in panel_html(page(client, profile))


@pytest.fixture
def every_species_test(keeper, section, whole_blood, mg):
    test = create_test(
        actor=keeper,
        code="BILE-X",
        name="Example bile acids",
        section=section,
        specimen_types=[whole_blood],
    )
    for code, name in (("PRE", "Fasting"), ("POST", "After a meal")):
        add_component(
            actor=keeper, test_id=test.pk, code=code, name=name, kind="numeric", unit=mg, decimals=1
        )
    return test


def test_a_test_for_every_species_shows_the_species_with_an_interval_then_every_other(
    client, keeper, every_species_test, dog, cat
):
    client.force_login(keeper)
    response = page(client, every_species_test)
    assert not response.context["coverage"]["any"]
    html = panel_html(response)
    assert "No species has a reference interval in use today" in html
    assert "<table" not in html
    create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=every_species_test.components.get(code="PRE"),
        species=cat,
        low="0",
        high="5",
        source="Synthetic study",
        valid_from=days(-1),
    )
    response = page(client, every_species_test)
    assert [item.code for item in response.context["coverage"]["columns"]] == ["CAT"]
    html = panel_html(response)
    assert re.search(r"Every other species:\s*<span[^>]*data-tone=\"warning\"", html)
    assert cells(response)["POST", "CAT"]["state"] == "None"


def test_a_test_with_no_numeric_lines_says_so(client, keeper, section, whole_blood):
    test = create_test(
        actor=keeper,
        code="HISTO-X",
        name="Example histology",
        section=section,
        specimen_types=[whole_blood],
    )
    add_component(actor=keeper, test_id=test.pk, code="DX", name="Diagnosis", kind="text")
    client.force_login(keeper)
    assert "No numeric lines" in panel_html(page(client, test))


def more_species(count):
    return [
        Species.objects.create(
            code=f"SP{index}", common_name=f"Species {index}", group=TaxonomicGroup.OTHER
        )
        for index in range(count)
    ]


def test_five_offered_species_are_five_columns(client, keeper, section, whole_blood, mg):
    offered = more_species(5)
    test = create_test(
        actor=keeper,
        code="FIVE",
        name="Five species",
        section=section,
        specimen_types=[whole_blood],
        species=offered,
    )
    add_component(
        actor=keeper, test_id=test.pk, code="V", name="Value", kind="numeric", unit=mg, decimals=1
    )
    create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=test.components.get(),
        species=offered[0],
        low="1",
        source="Synthetic study",
        valid_from=days(-1),
    )
    client.force_login(keeper)
    response = page(client, test)
    assert len(response.context["coverage"]["columns"]) == 5
    assert not response.context["coverage"]["others"]


def test_past_six_species_only_those_with_an_interval_are_columns(
    client, keeper, section, whole_blood, mg
):
    offered = more_species(7)
    test = create_test(
        actor=keeper,
        code="SEVEN",
        name="Seven species",
        section=section,
        specimen_types=[whole_blood],
        species=offered,
    )
    add_component(
        actor=keeper, test_id=test.pk, code="V", name="Value", kind="numeric", unit=mg, decimals=1
    )
    for item in offered[:2]:
        create_interval(
            unit_shown=UNCLAIMED,
            actor=keeper,
            component=test.components.get(),
            species=item,
            low="1",
            source="Synthetic study",
            valid_from=days(-1),
        )
    client.force_login(keeper)
    response = page(client, test)
    coverage_ = response.context["coverage"]
    assert coverage_["columns"] == offered[:2]
    assert coverage_["others"] == offered[2:]
    assert "Other species (Species 2, Species 3, Species 4, Species 5, Species 6)" in (
        panel_html(response)
    )


def test_the_panel_reads_its_intervals_in_one_query(client, make_user, profile, add, cat):
    add("CREA")
    client.force_login(make_user("reader-budget", "technologist"))
    page(client, profile)  # the frame's first-request work
    with CaptureQueriesContext(connection) as before:
        page(client, profile)
    for code in ("BUN", "CA"):
        add(code)
        add(code, species=cat)
        add(code, species=cat, sex="male", low="1.1")
    with CaptureQueriesContext(connection) as after:
        response = page(client, profile)
    assert sum(cell["cover"] is not None for cell in cells(response).values()) == 5
    reads = [q["sql"] for q in after if 'FROM "catalog_referenceinterval"' in q["sql"]]
    assert len(reads) == 1, reads
    assert len(after) == len(before)
