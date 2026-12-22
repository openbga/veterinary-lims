"""Which species each test has reference intervals for: catalog.intervals.coverage and the Reference
intervals by species panel of a test's page (who sees it, its rows, columns and cells, the
demonstration notice, the states with no interval, and its one query). Synthetic data only."""

import datetime
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from animals.models import Breed, Species, TaxonomicGroup
from catalog import intervals
from catalog.intervals import UNCLAIMED, coverage, create_interval
from catalog.lab_tests import add_component, create_test
from catalog.models import Component, ResultKind, Section, Unit

from .conftest import KEEPERS, NOT_KEEPERS, READERS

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


def test_a_part_is_named_only_when_the_bands_differ_in_it(add, profile, dog):
    beagle = Breed.objects.create(species=dog, name="Beagle")
    # Two bands for males, of different ages: by age, not by sex and age.
    add("CREA", sex="male", age_under=1, age_under_unit="years", low="0.3")
    add("CREA", sex="male", age_from=1, age_from_unit="years", low="0.6")
    # Two bands for Beagles, of different ages: by age, not by age and breed.
    add("BUN", breed=beagle, age_under=1, age_under_unit="years", low="7", high="26")
    add("BUN", breed=beagle, age_from=1, age_from_unit="years", low="8", high="28")
    # The same lower age with a different upper age is a different range.
    add("CA", age_from=1, age_from_unit="years", age_under=7, age_under_unit="years")
    add("CA", age_from=1, age_from_unit="years", sex="female", low="1.1")
    found = coverage(profile, intervals.today())
    by_code = {cover.intervals[0].component.code: cover for cover in found.values()}
    assert by_code["CREA"].split == "by age"
    assert by_code["CREA"].shared == ["Male, intact or castrated"]
    assert by_code["BUN"].split == "by age"
    assert by_code["BUN"].shared == ["Beagle"]
    assert by_code["CA"].split == "by sex and age"
    assert by_code["CA"].shared == []
    assert not any(cover.for_every_animal for cover in by_code.values())


# The panel


def test_every_staff_role_sees_the_panel_and_only_keepers_are_offered_new_interval(
    client, make_user, profile
):
    # Every page carries its operator help, which names the panel: look for the panel itself.
    assert set(READERS) == {*KEEPERS, *NOT_KEEPERS}
    for role in READERS:
        client.force_login(make_user(f"reader-{role}", role))
        response = page(client, profile)
        assert 'id="interval-coverage-heading"' in response.content.decode(), role
        assert [row["component"].code for row in response.context["coverage"]["rows"]] == [
            "BUN",
            "CREA",
            "CA",
            "OLD",
        ], role
        html = panel_html(response)
        assert "No reference intervals in use" in html, role
        assert ("New interval" in html) == (role in KEEPERS), role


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
    assert (bands["text"], bands["state"], bands["tone"]) == (
        "2 intervals, by sex",
        "Set",
        "success",
    )
    assert bands["note"] == ""  # one band is for every dog
    listed = client.get(bands["url"])
    assert sorted(i.low for i in listed.context["page_obj"]) == [7, 8]
    chips = {chip["label"]: chip["value"] for chip in listed.context["active_filters"]}
    assert chips == {"Test": "Example chemistry", "Species": "Dog", "Status": "In use"} | {
        "Component": "Urea"
    }

    none = found["CA", "CAT"]
    assert (none["text"], none["state"], none["tone"]) == ("", "None", "warning")

    html = panel_html(response)
    assert re.search(r'None</span>\s*<span class="visually-hidden">: Calcium, Cat</span></a>', html)
    assert "2 intervals, by sex" in html and "0.5 to 1.6 mg/dL" in html
    assert "Old line" not in html and "Comment" not in html
    assert 'data-tone="danger"' not in html  # never red
    assert "Every other species" not in html


def test_a_none_cell_lists_its_own_component_not_one_with_a_similar_name(
    client, keeper, profile, add, cat, mg
):
    add_component(
        actor=keeper,
        test_id=profile.pk,
        code="ICA",
        name="Ionized calcium",
        kind=ResultKind.NUMERIC,
        unit=mg,
        decimals=2,
        order=6,
    )
    ionized = add("ICA", species=cat)
    ended = add("CA", species=cat, valid_from=days(-300), valid_to=days(-10))
    client.force_login(keeper)
    found = cells(page(client, profile))
    none = found["CA", "CAT"]
    assert (none["state"], none["tone"]) == ("None", "warning")
    assert found["ICA", "CAT"]["state"] == "Set"
    # A search for "Calcium" would also keep Ionized calcium's interval.
    searched = client.get(reverse("catalog:interval-list"), {"q": "Calcium", "species": cat.pk})
    assert ionized in list(searched.context["page_obj"])
    listed = client.get(none["url"])
    assert not listed.context["filter_form"].errors
    assert list(listed.context["page_obj"]) == [ended]  # its own, ended, interval only
    chips = {chip["label"]: chip["value"] for chip in listed.context["active_filters"]}
    assert chips["Component"] == "Calcium" and chips["Species"] == "Cat"


def test_apply_keeps_the_component_a_cell_chose_and_its_chip_removes_only_it(
    client, keeper, profile, add
):
    in_use = add("BUN")
    ended = add("BUN", sex="male", valid_from=days(-300), valid_to=days(-10))
    add("CREA")
    client.force_login(keeper)
    url = reverse("catalog:interval-list")
    urea = profile.components.get(code="BUN")
    response = client.get(url, {"component": urea.pk, "status": "in_use"})
    html = response.content.decode()
    start = html.index('<form class="vr-grid-toolbar"')
    form = html[start : html.index("</form>", start)]
    assert re.search(rf'<input type="hidden" name="component" value="{urea.pk}"', form)
    # Apply sends the toolbar form: the status changed, the component carried.
    applied = client.get(url, {"q": "", "status": "ended", "component": urea.pk})
    assert list(applied.context["page_obj"]) == [ended]
    chips = {chip["name"]: chip["remove_url"] for chip in applied.context["active_filters"]}
    assert "component=" not in chips["component"] and "status=ended" in chips["component"]
    assert f"component={urea.pk}" in chips["status"]
    # Without a component chosen the form carries none.
    html = client.get(url, {"status": "in_use"}).content.decode()
    assert 'name="component"' not in html[html.index('<form class="vr-grid-toolbar"') :]
    assert in_use in list(client.get(url, {"component": urea.pk}).context["page_obj"])


def test_the_component_chip_marks_a_retired_one_and_a_stale_link_says_what_is_wrong(
    client, keeper, profile, add
):
    add("BUN")
    retire(profile)
    old = profile.components.get(code="OLD")
    client.force_login(keeper)
    url = reverse("catalog:interval-list")
    listed = client.get(url, {"component": old.pk})
    chips = {chip["name"]: chip["value"] for chip in listed.context["active_filters"]}
    assert chips == {"component": "Old line (retired)"}
    text = profile.components.get(code="NOTE")  # reports no number
    for stale in ("999999999", "abc", str(text.pk)):
        response = client.get(url, {"component": stale, "status": "in_use"})
        html = response.content.decode()
        assert response.context["filter_form"].errors, stale
        error = html[html.index('data-kind="error"') :]
        error = error[: error.index("</div>")]
        assert "The component this link names is not a numeric component" in error, stale
        assert "Correct the highlighted filter" not in error, stale  # nothing is highlighted
        start = html.index('<form class="vr-grid-toolbar"')
        assert 'name="component"' not in html[start : html.index("</form>", start)], stale


def test_a_narrower_single_interval_says_who_it_is_for_and_an_end_says_when(
    client, keeper, profile, add
):
    add("CREA", sex="female_spayed")
    end = days(12)
    add("BUN", valid_to=end)
    client.force_login(keeper)
    response = page(client, profile)
    found = cells(response)
    narrow = found["CREA", "DOG"]
    assert (narrow["note"], narrow["state"], narrow["tone"]) == (
        "Spayed female only",
        "Not every animal",
        "warning",
    )
    assert "Spayed female only" in panel_html(response)
    ending = found["BUN", "DOG"]
    assert (ending["state"], ending["tone"]) == (f"Ends on {end:%Y-%m-%d}", "warning")


def test_bands_none_of_which_is_for_every_animal_say_what_they_share_in_amber(
    client, keeper, profile, add, dog
):
    beagle = Breed.objects.create(species=dog, name="Beagle")
    add("CREA", breed=beagle, age_under=1, age_under_unit="years", low="0.3")
    add("CREA", breed=beagle, age_from=1, age_from_unit="years", low="0.6")
    add("BUN", age_under=1, age_under_unit="years", low="7", high="26")  # not unknown ages
    add("BUN", age_from=1, age_from_unit="years", low="8", high="28")
    add("CA", sex="male", valid_to=days(20))
    add("CA", sex="female", low="1.1")
    add("OLD", breed=beagle, valid_to=days(25))
    client.force_login(keeper)
    response = page(client, profile)
    found = cells(response)
    beagles = found["CREA", "DOG"]
    assert (beagles["text"], beagles["note"], beagles["state"], beagles["tone"]) == (
        "2 intervals, by age",
        "Beagle only",
        "Not every animal",
        "warning",
    )
    ages = found["BUN", "DOG"]
    assert (ages["text"], ages["note"], ages["state"], ages["tone"]) == (
        "2 intervals, by age",
        "",
        "Not every animal",
        "warning",
    )
    # An end soon takes the state; the note still says not every animal has an interval.
    sexes = found["CA", "DOG"]
    assert (sexes["text"], sexes["note"], sexes["state"], sexes["tone"]) == (
        "2 intervals, by sex",
        "Not every animal",
        f"Ends on {days(20):%Y-%m-%d}",
        "warning",
    )
    beagle_ending = found["OLD", "DOG"]  # what they are for says it already
    assert (beagle_ending["note"], beagle_ending["state"]) == (
        "Beagle only",
        f"Ends on {days(25):%Y-%m-%d}",
    )
    html = panel_html(response)
    assert "Beagle only" in html
    assert 'data-tone="success"' not in html


def test_the_day_an_interval_starts_counts_and_the_day_it_ends_does_not(
    client, keeper, profile, add
):
    add("CREA", valid_from=days(0))
    add("BUN", valid_to=days(0))
    add("CA", valid_to=days(1))
    client.force_login(keeper)
    found = cells(page(client, profile))
    assert (found["CREA", "DOG"]["state"], found["CREA", "DOG"]["tone"]) == ("Set", "success")
    assert found["BUN", "DOG"]["state"] == "None"  # its end is the first day it no longer applies
    assert (found["CA", "DOG"]["state"], found["CA", "DOG"]["tone"]) == (
        f"Ends on {days(1):%Y-%m-%d}",
        "warning",
    )


@pytest.mark.parametrize(("zone", "still_today"), [("America/New_York", True), ("UTC", False)])
def test_the_panel_reads_the_laboratorys_day_not_the_utc_one(
    client, keeper, profile, add, settings, monkeypatch, zone, still_today
):
    tomorrow = days(1)
    add("CREA", valid_from=tomorrow)  # starts tomorrow
    add("BUN", valid_to=tomorrow)  # ends tomorrow
    # 02:00 UTC tomorrow is still today in New York.
    stamp = datetime.datetime.combine(tomorrow, datetime.time(2), tzinfo=datetime.UTC)
    settings.TIME_ZONE = zone
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    client.force_login(keeper)  # after the clock is set, so the session outlives the page
    with timezone.override("Asia/Tokyo"):  # already tomorrow there: the thread's zone is not read
        found = cells(page(client, profile))
    if still_today:
        assert found["CREA", "DOG"]["state"] == "None"
        assert found["BUN", "DOG"]["state"] == f"Ends on {tomorrow:%Y-%m-%d}"
    else:
        assert found["CREA", "DOG"]["state"] == "Set"
        assert found["BUN", "DOG"]["state"] == "None"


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
    Species.objects.filter(pk=offered[3].pk).update(is_active=False)
    assert "Species 3 (retired), Species 4" in panel_html(page(client, test))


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
