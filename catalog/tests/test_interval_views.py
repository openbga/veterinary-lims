"""The Reference intervals pages: who reads them, who changes them, what each shows (demonstration
values marked on every one), the preview's answer, stale forms and the list's query budget.
Synthetic data only."""

import datetime
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from animals.models import Breed
from catalog.interval_models import ReferenceInterval
from catalog.intervals import INTERVAL_CHANGED, UNCLAIMED, create_interval, update_interval
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS, READERS

pytestmark = pytest.mark.django_db
DEMO = "Demonstration values"


@pytest.fixture
def numeric(antibody_test):
    return antibody_test.components.get(code="TITRE-IDX")


@pytest.fixture
def interval(keeper, numeric, dog):
    return create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=numeric,
        species=dog,
        low="0.50",
        high="2.25",
        source="Synthetic laboratory study",
        valid_from=datetime.date(2026, 1, 1),
    )


def urls(interval):
    return {
        "list": reverse("catalog:interval-list"),
        "preview": reverse("catalog:interval-preview"),
        "detail": reverse("catalog:interval-detail", args=[interval.pk]),
        "create": reverse("catalog:interval-create"),
        "edit": reverse("catalog:interval-edit", args=[interval.pk]),
    }


READ_PAGES = ("list", "preview", "detail")
CHANGE_PAGES = ("create", "edit")


def body(response):
    return response.content.decode()


def main(response):
    """The page's own content, without the Help drawer (which explains demonstration values)."""
    page = body(response)
    return page[page.index("<main") : page.index("</main>")]


def new_interval(numeric, dog, **changes):
    unit = numeric.unit
    data = {
        "component": f"{numeric.pk}:{unit.pk if unit else ''}",
        "units_shown": f"{unit.pk}:{unit.revision}" if unit else "",
        "species": dog.pk,
        "sex": "",
        "age_from": "",
        "age_from_unit": "",
        "age_under": "",
        "age_under_unit": "",
        "breed": "",
        "low": "0.40",
        "high": "1.80",
        "source": "Synthetic study of 60 dogs",
        "valid_from": "2026-01-01",
        "valid_to": "",
    }
    return data | changes


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_reads_and_only_keepers_see_the_controls(
    client, make_user, interval, role
):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(interval)
    for name in READ_PAGES:
        response = client.get(page[name])
        assert response.status_code == 200, name
    listed = body(client.get(page["list"]))
    assert "Antibody index" in listed and "0.50 to 2.25 mmol/L" in listed
    detail = body(client.get(page["detail"]))
    keeps = role in KEEPERS
    assert (f'href="{page["create"]}"' in listed) is keeps
    assert (f'href="{page["edit"]}"' in detail) is keeps


@pytest.mark.parametrize("who", ("portal", "no role", "visitor"))
def test_portal_accounts_accounts_without_a_role_and_visitors_are_refused(
    client, make_user, interval, clinic, numeric, dog, who
):
    if who != "visitor":
        client.force_login(
            make_user("portal", client=clinic)
            if who == "portal"
            else make_user("owner", is_superuser=True)
        )
    for name, url in urls(interval).items():
        response = client.get(url)
        if who == "visitor":
            assert response.status_code == 302, name
            assert reverse("account_login") in response["Location"], name
        else:
            assert response.status_code == 403, name
        if name in CHANGE_PAGES:
            posted = client.post(url, new_interval(numeric, dog, sex="male"))
            assert posted.status_code == (302 if who == "visitor" else 403), name
    assert ReferenceInterval.objects.count() == 1
    assert AuditEvent.objects.filter(object_type="catalog.referenceinterval").count() == 1


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_roles_that_only_read_cannot_open_or_submit_a_change(
    client, make_user, interval, numeric, dog, role
):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(interval)
    for name in CHANGE_PAGES:
        assert client.get(page[name]).status_code == 403, name
    data = new_interval(numeric, dog, sex="male")
    assert client.post(page["create"], data).status_code == 403
    edit = {"source": "Changed", "reason": "x", "expected_revision": 1, "valid_to": ""}
    assert client.post(page["edit"], edit).status_code == 403
    interval.refresh_from_db()
    assert interval.source == "Synthetic laboratory study"
    assert ReferenceInterval.objects.count() == 1


def test_unknown_intervals_are_not_found(client, keeper):
    client.force_login(keeper)
    for name in ("interval-detail", "interval-edit"):
        assert client.get(reverse(f"catalog:{name}", args=[999999])).status_code == 404


def test_a_keeper_adds_an_interval_with_limits_kept_as_typed(client, keeper, numeric, dog):
    client.force_login(keeper)
    response = client.post(reverse("catalog:interval-create"), new_interval(numeric, dog))
    interval = ReferenceInterval.objects.get()
    assert response.status_code == 302
    assert response["Location"] == reverse("catalog:interval-detail", args=[interval.pk])
    assert str(interval.low) == "0.40" and str(interval.high) == "1.80"
    page = body(client.get(response["Location"]))
    assert "0.40 to 1.80 mmol/L" in page and "Synthetic study of 60 dogs" in page
    assert "Interval added" in page
    assert DEMO not in main(client.get(response["Location"]))


def test_the_component_can_be_chosen_in_the_address(client, keeper, numeric):
    client.force_login(keeper)
    page = body(client.get(reverse("catalog:interval-create") + f"?component={numeric.pk}"))
    # The option carries the unit its label shows, so a post says which unit was seen.
    assert re.search(rf'<option value="{numeric.pk}:{numeric.unit_id}" selected\s*>', page)
    other = body(client.get(reverse("catalog:interval-create") + "?component=abc"))
    assert not re.search(r"selected\s*>Antibody index", other)


def test_errors_are_shown_on_their_fields_and_nothing_is_saved(client, keeper, numeric, dog):
    client.force_login(keeper)
    url = reverse("catalog:interval-create")
    cases = {
        "low": {"low": "", "high": ""},
        "high": {"low": "3", "high": "2"},
        "age_from_unit": {"age_from": "6"},
        "valid_to": {"valid_to": "2026-01-01"},
        "component": {"component": "999999"},
    }
    for field, changes in cases.items():
        response = client.post(url, new_interval(numeric, dog, **changes))
        assert response.status_code == 200, field
        assert field in response.context["form"].errors, field
    assert not ReferenceInterval.objects.exists()


def test_an_equal_match_is_refused_with_the_other_named(client, keeper, interval, numeric, dog):
    client.force_login(keeper)
    response = client.post(reverse("catalog:interval-create"), new_interval(numeric, dog))
    assert response.status_code == 200
    assert "Another interval already applies" in body(response)
    assert "0.50 to 2.25 mmol/L" in body(response)
    assert ReferenceInterval.objects.count() == 1


def test_a_breed_of_another_species_is_refused_on_its_field(client, keeper, numeric, dog, cat):
    client.force_login(keeper)
    persian = Breed.objects.create(species=cat, name="Persian")
    response = client.post(
        reverse("catalog:interval-create"), new_interval(numeric, dog, breed=persian.pk)
    )
    assert "breed" in response.context["form"].errors


def test_a_keeper_corrects_the_source_and_gives_an_end(client, keeper, interval):
    client.force_login(keeper)
    url = urls(interval)["edit"]
    end = timezone.localdate() + datetime.timedelta(days=30)
    response = client.post(
        url,
        {
            "source": "Synthetic laboratory study, 2026",
            "valid_to": end.isoformat(),
            "reason": "Replaced next month",
            "expected_revision": 1,
        },
    )
    assert response.status_code == 302
    interval.refresh_from_db()
    assert interval.valid_to == end and interval.revision == 2
    page = body(client.get(urls(interval)["detail"]))
    assert "Replaced next month" in page and "Interval changed" in page


def test_a_stale_edit_is_refused_and_keeps_the_input(client, keeper, interval):
    client.force_login(keeper)
    update_interval(
        actor=keeper, interval_id=interval.pk, expected_revision=1, reason="x", source="First"
    )
    response = client.post(
        urls(interval)["edit"],
        {"source": "Second", "valid_to": "", "reason": "y", "expected_revision": 1},
    )
    assert response.status_code == 200
    assert INTERVAL_CHANGED in body(response) and 'value="Second"' in body(response)
    interval.refresh_from_db()
    assert interval.source == "First"


def test_an_ended_interval_shows_its_end_as_fixed(client, keeper, interval):
    today = timezone.localdate()
    ReferenceInterval.objects.filter(pk=interval.pk).update(valid_to=today)
    client.force_login(keeper)
    form = client.get(urls(interval)["edit"]).context["form"]
    assert form.fields["valid_to"].disabled
    page = body(client.get(urls(interval)["detail"]))
    assert "Ended" in page


def test_demonstration_values_are_marked_on_every_page_that_shows_them(
    client, keeper, interval, antibody_test, dog
):
    ReferenceInterval.objects.filter(pk=interval.pk).update(source="Invented")  # still not demo
    demo = ReferenceInterval.objects.get(pk=interval.pk)
    # is_demo never changes once saved: add a demonstration interval the way the seed does.
    demo = create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=interval.component,
        species=dog,
        sex="female",
        low="1",
        high="2",
        source="Invented for the demonstration",
        valid_from=datetime.date(2026, 1, 1),
        is_demo=True,
    )
    client.force_login(keeper)
    page = urls(demo)
    query = f"?test={antibody_test.pk}&species={dog.pk}&sex=female&age=&age_unit=years&breed="
    pages = {
        "list": page["list"],
        "detail": page["detail"],
        "edit": page["edit"],
        "preview": page["preview"] + query,
    }
    for name, url in pages.items():
        assert DEMO in main(client.get(url)), name
    plain = main(client.get(urls(interval)["detail"]))
    # A staff interval is not marked, nor warned about; its demonstration band beside it is.
    facts, bands = plain.split('id="bands-heading"', 1)
    assert DEMO not in facts
    rows = bands.split("<tbody>", 1)[1].split("</tr>")[:2]
    (own,) = [row for row in rows if "This interval" in row]
    (female,) = [row for row in rows if "Female, intact or spayed" in row]
    assert DEMO not in own and DEMO in female
    assert "invented for the public demonstration" not in plain


def test_the_preview_answers_with_the_most_specific_interval(
    client, keeper, interval, antibody_test, numeric, dog
):
    female = create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=numeric,
        species=dog,
        sex="female",
        low="0.6",
        high="2.0",
        source="Synthetic study, females",
        valid_from=datetime.date(2026, 1, 1),
    )
    client.force_login(keeper)
    url = reverse("catalog:interval-preview")
    asked = {"test": antibody_test.pk, "species": dog.pk, "age_unit": "years", "breed": ""}
    spayed = client.get(url, asked | {"sex": "female_spayed"})
    rows = spayed.context["rows"]
    assert [row["applies"] for row in rows] == [female]
    assert rows[0]["passed_over"] == [interval]
    unknown = client.get(url, asked | {"sex": ""})
    assert unknown.context["rows"][0]["applies"] == interval
    before = client.get(url, asked | {"sex": "", "on": "2025-12-31"})
    assert before.context["rows"][0]["applies"] is None
    assert "No interval applies" in body(before)


def test_the_preview_refuses_a_breed_of_another_species(client, keeper, antibody_test, dog, cat):
    client.force_login(keeper)
    persian = Breed.objects.create(species=cat, name="Persian")
    response = client.get(
        reverse("catalog:interval-preview"),
        {"test": antibody_test.pk, "species": dog.pk, "breed": persian.pk, "age_unit": "years"},
    )
    assert "breed" in response.context["form"].errors and not response.context["rows"]


def test_the_list_filters_by_status_and_test(client, keeper, interval, numeric, dog):
    future = create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=numeric,
        species=dog,
        sex="male",
        low="1",
        source="Later",
        valid_from=timezone.localdate() + datetime.timedelta(days=5),
    )
    client.force_login(keeper)
    url = reverse("catalog:interval-list")
    in_use = client.get(url, {"status": "in_use"}).context["page_obj"]
    scheduled = client.get(url, {"status": "scheduled"}).context["page_obj"]
    assert list(in_use) == [interval] and list(scheduled) == [future]
    assert not list(client.get(url, {"status": "ended"}).context["page_obj"])
    assert not list(client.get(url, {"status": "nonsense"}).context["page_obj"])


def test_the_list_keeps_its_query_budget(client, keeper, numeric, dog, make_user):
    for n in range(30):
        create_interval(
            unit_shown=UNCLAIMED,
            actor=keeper,
            component=numeric,
            species=dog,
            age_from=n,
            age_from_unit="years",
            age_under=n + 1,
            age_under_unit="years",
            low="1",
            source="Synthetic",
            valid_from=datetime.date(2026, 1, 1),
        )
    client.force_login(make_user("reader-budget", "technologist"))
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse("catalog:interval-list"), {"per_page": 25})
    assert response.status_code == 200
    assert len(response.context["page_obj"]) == 25
    # A count and the page of intervals, each read with its component, test, species, breed and
    # unit; the rest is the frame's own (session, roles, preferences).
    catalog = [query["sql"] for query in queries if "catalog_" in query["sql"]]
    assert len(catalog) <= 3, catalog
    assert len(queries) <= 40


def for_intervals(keeper, numeric, dog, cat):
    """Intervals that differ only in who they are for, added out of order."""
    numeric.test.species.add(cat)
    beagle = Breed.objects.create(species=dog, name="Beagle")
    made = {}
    for name, species, extra in (
        ("dog_beagle", dog, {"breed": beagle}),
        ("dog_senior", dog, {"age_from": 7, "age_from_unit": "years"}),
        ("cat_male", cat, {"sex": "male"}),
        ("dog_female", dog, {"sex": "female"}),
        ("dog_young", dog, {"age_under": 6, "age_under_unit": "months"}),
        ("dog", dog, {}),
        (
            "dog_adult",
            dog,
            {"age_from": 1, "age_from_unit": "years", "age_under": 7, "age_under_unit": "years"},
        ),
        ("cat", cat, {}),
    ):
        made[name] = create_interval(
            unit_shown=UNCLAIMED,
            actor=keeper,
            component=numeric,
            species=species,
            low="1",
            high="2",
            source="Synthetic",
            valid_from=datetime.date(2026, 1, 1),
            **extra,
        )
    return made


def test_the_list_says_who_each_interval_is_for_on_one_line(client, keeper, numeric, dog, cat):
    made = for_intervals(keeper, numeric, dog, cat)
    client.force_login(keeper)
    page = main(client.get(reverse("catalog:interval-list"), {"sort": "for"}))
    heads = re.findall(r'data-vr-col="([a-z_]+)"', page)
    assert heads == ["component", "for", "low", "test", "valid_from", "valid_to", "status"]
    assert 'data-vr-grid-version="2"' in page and "vr-table-compact" in page
    for label in ("Dog · Under 6 months", "Cat · Male, intact or castrated", "Dog · Beagle"):
        assert f"<td>{label}</td>" in page, label
    assert "<td>Dog</td>" in page and "<td>Cat</td>" in page
    for word in ("Every sex", "Every age", "Every breed"):
        assert word not in page
    # On a phone: the status beside the component, the dates left out of the card.
    assert page.count('data-vr-compact="aside"') == len(made)
    assert page.count('data-vr-compact="hide"') == 2 * len(made)


def test_sorting_by_for_goes_by_species_then_sex_age_and_breed(client, keeper, numeric, dog, cat):
    made = for_intervals(keeper, numeric, dog, cat)
    client.force_login(keeper)
    url = reverse("catalog:interval-list")
    expected = [
        made[name]
        for name in (
            "cat",
            "cat_male",
            "dog",
            "dog_beagle",
            "dog_young",
            "dog_adult",
            "dog_senior",
            "dog_female",
        )
    ]
    assert list(client.get(url, {"sort": "for"}).context["page_obj"]) == expected
    assert list(client.get(url, {"sort": "-for"}).context["page_obj"]) == expected[::-1]
    # A sort the list no longer offers falls back to the default, by component.
    assert client.get(url, {"sort": "species"}).context["sort"] == "component"


def sorted_by_for(client, descending=False):
    url = reverse("catalog:interval-list")
    return list(client.get(url, {"sort": "-for" if descending else "for"}).context["page_obj"])


def add_for(keeper, component, species, **extra):
    return create_interval(
        unit_shown=UNCLAIMED,
        actor=keeper,
        component=component,
        species=species,
        low="1",
        high="2",
        source="Synthetic",
        valid_from=datetime.date(2026, 1, 1),
        **extra,
    )


def test_sorting_by_for_puts_the_sexes_in_the_lists_order(client, keeper, numeric, dog):
    from catalog.interval_models import IntervalSex

    made = {sex: add_for(keeper, numeric, dog, sex=sex) for sex in reversed(IntervalSex.values)}
    client.force_login(keeper)
    # Male, Female, Castrated male, Spayed female: the order of the Sex field, not the alphabet.
    assert sorted_by_for(client) == [made[sex] for sex in IntervalSex.values]


def test_sorting_by_for_goes_by_the_upper_age_when_the_lower_ages_are_alike(
    client, keeper, numeric, dog
):
    beagle = Breed.objects.create(species=dog, name="Beagle")
    years = {"age_from": 1, "age_from_unit": "years", "age_under_unit": "years"}
    # The breed would put the adult first; the upper age, compared before it, puts the young first.
    adult = add_for(keeper, numeric, dog, age_under=7, **years)
    young_beagle = add_for(keeper, numeric, dog, age_under=2, breed=beagle, **years)
    client.force_login(keeper)
    assert sorted_by_for(client) == [young_beagle, adult]
    assert sorted_by_for(client, descending=True) == [adult, young_beagle]


def test_sorting_by_for_counts_an_open_lower_age_as_from_birth(client, keeper, numeric, dog):
    beagle = Breed.objects.create(species=dog, name="Beagle")
    # Under 1 year, from birth; 0 days to under 6 months, typed with its 0. Alike in the lower
    # age, so the upper decides, before the breed.
    open_lower = add_for(keeper, numeric, dog, age_under=1, age_under_unit="years")
    from_zero = add_for(
        keeper,
        numeric,
        dog,
        age_from=0,
        age_from_unit="days",
        age_under=6,
        age_under_unit="months",
        breed=beagle,
    )
    client.force_login(keeper)
    assert sorted_by_for(client) == [from_zero, open_lower]


def test_sorting_by_for_goes_by_component_for_the_same_subject(client, keeper, numeric, dog):
    from catalog.lab_tests import add_component

    avidity = add_component(
        actor=keeper,
        test_id=numeric.test_id,
        code="AVID-IDX",
        name="Avidity index",
        kind="numeric",
        unit=numeric.unit,
        decimals=2,
    )
    # Added first, so the creation order alone would list it first.
    later_name = add_for(keeper, avidity, dog)
    earlier_name = add_for(keeper, numeric, dog)
    client.force_login(keeper)
    assert later_name.subject_display == earlier_name.subject_display == "Dog"
    assert sorted_by_for(client) == [earlier_name, later_name]
    assert sorted_by_for(client, descending=True) == [later_name, earlier_name]


def test_the_list_keeps_its_query_budget_sorted_by_for(client, keeper, numeric, dog, cat):
    poodle = Breed.objects.create(species=dog, name="Poodle")
    add_for(keeper, numeric, dog, breed=poodle, sex="male")
    client.force_login(keeper)
    url = reverse("catalog:interval-list")
    client.get(url, {"sort": "for"})  # The first visit may keep the sort for the account.

    def visit():
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, {"sort": "for"})
        assert response.status_code == 200
        return len(response.context["page_obj"]), [query["sql"] for query in queries]

    one, few = visit()
    made = for_intervals(keeper, numeric, dog, cat)
    shown, many = visit()
    assert (one, shown) == (1, len(made) + 1)
    # No query per row, whatever its species, breed or test: nine intervals cost what one does.
    assert len(many) == len(few), many
    catalog = [sql for sql in many if "catalog_" in sql]
    assert len(catalog) <= 3, catalog
    animals = [sql for sql in many if "animals_" in sql]
    assert len(animals) == len([sql for sql in few if "animals_" in sql]), animals


def test_the_for_heading_sorts_one_components_intervals_on_the_same_budget(
    client, keeper, numeric, dog, cat
):
    from catalog.lab_tests import add_component

    avidity = add_component(
        actor=keeper,
        test_id=numeric.test_id,
        code="AVID-IDX",
        name="Avidity index",
        kind="numeric",
        unit=numeric.unit,
        decimals=2,
    )
    other = add_for(keeper, avidity, dog)
    poodle = Breed.objects.create(species=dog, name="Poodle")
    first = add_for(keeper, numeric, dog, breed=poodle, sex="male")
    client.force_login(keeper)
    url = reverse("catalog:interval-list")
    chosen = {"component": numeric.pk}
    client.get(url, chosen)  # The first visit may keep the sort for the account.

    def visit():
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, chosen)
        assert response.status_code == 200
        return response, [query["sql"] for query in queries]

    few_page, few = visit()
    made = for_intervals(keeper, numeric, dog, cat)
    many_page, many = visit()
    assert other not in list(many_page.context["page_obj"])
    assert len(many_page.context["page_obj"]) == len(made) + 1
    # The component filter's own lookup is one query, whatever the number of rows.
    assert len(many) == len(few), many

    # The For heading keeps the component the link chose, and sorts that component's intervals.
    heading = re.search(r'data-vr-col="for".*?href="([^"]+)"', main(many_page), re.S)
    link = heading.group(1).replace("&amp;", "&")
    assert f"component={numeric.pk}" in link and "sort=for" in link, link
    sorted_page = client.get(url + link)
    assert sorted_page.context["sort"] == "for"
    rows = list(sorted_page.context["page_obj"])
    assert other not in rows and len(rows) == len(made) + 1
    # A male Poodle: after the dogs of every sex, before the females.
    assert rows.index(made["dog_senior"]) < rows.index(first) < rows.index(made["dog_female"])


def test_a_tests_page_links_to_its_intervals_whatever_it_reports(client, keeper, interval):
    from catalog.lab_tests import add_component, create_test
    from catalog.models import Section, SpecimenType

    text_only = create_test(
        actor=keeper,
        code="HISTO-1",
        name="Histopathology, one site",
        section=Section.objects.create(code="HISTO", name="Histopathology"),
        specimen_types=[SpecimenType.objects.create(code="TF", name="Tissue", coolant="ambient")],
    )
    add_component(actor=keeper, test_id=text_only.pk, code="DX", name="Diagnosis", kind="text")
    client.force_login(keeper)
    for test, expected in ((interval.component.test, [interval]), (text_only, [])):
        page = body(client.get(reverse("catalog:test-detail", args=[test.pk])))
        link = f"{reverse('catalog:interval-list')}?test={test.pk}"
        assert link in page
        listed = client.get(link)
        assert not listed.context["filter_form"].errors
        assert list(listed.context["page_obj"]) == expected


def test_the_history_names_an_absent_end(client, keeper, interval):
    end = timezone.localdate() + datetime.timedelta(days=3)
    update_interval(
        actor=keeper, interval_id=interval.pk, expected_revision=1, reason="Ends", valid_to=end
    )
    client.force_login(keeper)
    history = client.get(urls(interval)["detail"]).context["history"]
    # Picked by title, not position: under the clock plugin (a fixed instant) both events share
    # one time, and events of one instant have no order of their own (their ids are UUIDs).
    assert sorted(entry["title"] for entry in history) == ["End given", "Interval added"]
    (entry,) = (entry for entry in history if entry["title"] != "Interval added")
    assert entry["title"] == "End given"
    assert entry["changes"] == [("Ends on", "No end", end.isoformat())]
