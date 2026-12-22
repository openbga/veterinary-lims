"""Reference interval regressions from the feature review, using synthetic records."""

import re
from datetime import UTC, datetime, time, timedelta
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from animals.models import Breed
from animals.services import update_breed, update_species
from catalog.interval_models import ReferenceInterval
from catalog.intervals import INTERVAL_CHANGED, UNCLAIMED, create_interval, today, update_interval
from catalog.lab_tests import add_component, create_test, update_component, update_test
from catalog.models import ResultKind, Unit
from core.models import AuditEvent

from .conftest import KEEPERS, READERS
from .method_helpers import db_today

pytestmark = pytest.mark.django_db
NO_STAFF_ROLE = ("no-role", "superuser", "portal", "inactive", "visitor")
DEMO_LABEL = "Demonstration values"


@pytest.fixture
def component(antibody_test):
    return antibody_test.components.get(code="TITRE-IDX")


@pytest.fixture
def save_interval(keeper, component, dog):
    def save(**changes):
        data = {
            "component": component,
            "species": dog,
            "low": "0.50",
            "high": "2.25",
            "source": "Synthetic reference study",
            "valid_from": today() - timedelta(days=7),
        }
        return create_interval(unit_shown=UNCLAIMED, actor=keeper, **(data | changes))

    return save


@pytest.fixture
def interval(save_interval):
    return save_interval()


@pytest.fixture
def account(make_user, clinic):
    def get(role):
        if role == "visitor":
            return AnonymousUser()
        if role == "portal":
            return make_user(role, client=clinic)
        if role == "superuser":
            return make_user(role, is_staff=True, is_superuser=True)
        if role == "inactive":
            return make_user(role, "supervisor", is_active=False)
        return make_user(role, *(role,) if role in READERS else ())

    return get


def _url(action, interval=None):
    return reverse(f"catalog:interval-{action}", args=() if interval is None else (interval.pk,))


def _create_data(numeric, species, **changes):
    # Round 3: a post claims the unit it showed (was "component": numeric.pk).
    return {
        **claimed(numeric),
        "species": species.pk,
        "sex": "male",
        "low": "0.40",
        "high": "1.80",
        "source": "Synthetic second study",
        "valid_from": today().isoformat(),
    } | changes


def claimed(component):
    """What the add form posts for `component`: its option, the component and the unit its label
    shows, and the unit's wording as shown (units_shown). The claim is required (round 3)."""
    unit = component.unit
    return {
        "component": f"{component.pk}:{unit.pk if unit else ''}",
        "units_shown": f"{unit.pk}:{unit.revision}" if unit else "",
    }


def _create_data_from_form(response, component, species, **changes):
    form = response.context["form"]
    hidden = {
        field.name: field.value() for field in form.hidden_fields() if field.value() is not None
    }
    return (
        _create_data(component, species, **hidden)
        | {"component": form["component"].value()}
        | changes
    )


def _edit_data(interval, **changes):
    return {
        "source": "Corrected synthetic source",
        "reason": "Correct a synthetic citation",
        "expected_revision": interval.revision,
        "valid_to": interval.valid_to.isoformat() if interval.valid_to else "",
    } | changes


def _events(interval=None):
    events = AuditEvent.objects.filter(object_type="catalog.referenceinterval")
    return events.filter(object_id=str(interval.pk)) if interval else events


def _main(response):
    return response.content.decode().split("<main", 1)[1].split("</main>", 1)[0]


@pytest.mark.parametrize("role", (*READERS, *NO_STAFF_ROLE))
def test_interval_route_permissions_for_get_and_post(client, account, role, interval, dog):
    actor = account(role)
    if actor.is_authenticated:
        client.force_login(actor)
    response_if_denied = 302 if role in {"visitor", "inactive"} else 403
    read_routes = (_url("list"), _url("detail", interval), _url("preview"))
    for url in read_routes:
        assert client.get(url).status_code == (200 if role in READERS else response_if_denied)
        response = client.post(url, _edit_data(interval))
        if role in READERS:
            assert response.status_code in {200, 405}
        else:
            assert response.status_code == response_if_denied
    assert _events().count() == 1

    changes = {
        _url("create"): _create_data(interval.component, dog),
        _url("edit", interval): _edit_data(interval),
    }
    for url, data in changes.items():
        assert client.get(url).status_code == (200 if role in KEEPERS else response_if_denied)
        response = client.post(url, data)
        assert response.status_code == (302 if role in KEEPERS else response_if_denied)

    interval.refresh_from_db()
    if role in KEEPERS:
        created = ReferenceInterval.objects.exclude(pk=interval.pk).get()
        assert created.created_by == actor
        assert interval.revision == 2
        assert _events(created).get().actor_id == actor.pk
        changed = _events(interval).get(action="referenceinterval.updated")
        assert changed.actor_id == actor.pk
        assert changed.reason == _edit_data(interval)["reason"]
    else:
        assert ReferenceInterval.objects.count() == 1
        assert interval.revision == 1
        assert _events().count() == 1


@pytest.mark.parametrize("action", ("create", "edit"))
def test_removed_keeper_role_refuses_an_open_form(client, make_user, interval, dog, action):
    actor = make_user("keeper-before-removal", "supervisor", "technologist")
    client.force_login(actor)
    url = _url(action, interval if action == "edit" else None)
    opened = client.get(url, {"component": interval.component_id} if action == "create" else None)
    assert opened.status_code == 200
    data = (
        _create_data_from_form(opened, interval.component, dog)
        if action == "create"
        else _edit_data(
            interval, expected_revision=opened.context["form"]["expected_revision"].value()
        )
    )
    event_count = _events().count()
    actor.groups.remove(actor.groups.get(name="supervisor"))

    response = client.post(url, data)
    assert response.status_code in {302, 403}
    if response.status_code == 302:
        assert urlsplit(response["Location"]).path == reverse("account_login")
    client.force_login(actor)
    assert client.get(_url("detail", interval)).status_code == 200
    assert client.get(url).status_code == 403
    assert client.post(url, data).status_code == 403
    assert ReferenceInterval.objects.count() == 1
    assert ReferenceInterval.objects.get().revision == 1
    assert _events().count() == event_count


@pytest.mark.parametrize("role", (*READERS, *NO_STAFF_ROLE))
def test_interval_service_permissions(account, interval, component, dog, role):
    actor = account(role)
    create = {
        "actor": actor,
        "component": component,
        "species": dog,
        "sex": "female",
        "source": "Synthetic service study",
        "low": "0.60",
        "valid_from": today(),
    }
    edit = {
        "actor": actor,
        "interval_id": interval.pk,
        "expected_revision": interval.revision,
        "source": "Corrected synthetic citation",
        "reason": "Correct the synthetic citation",
    }
    if role in KEEPERS:
        assert create_interval(unit_shown=UNCLAIMED, **create).created_by == actor
        assert update_interval(**edit).revision == 2
        assert _events().count() == 3
    else:
        with pytest.raises(PermissionDenied):
            create_interval(unit_shown=UNCLAIMED, **create)
        with pytest.raises(PermissionDenied):
            update_interval(**edit)
        assert ReferenceInterval.objects.count() == 1
        assert _events().count() == 1


def test_stale_invalid_edit_reports_both_problems(client, keeper, interval):
    client.force_login(keeper)
    url = _url("edit", interval)
    revision = client.get(url).context["form"]["expected_revision"].value()
    changed = update_interval(
        actor=keeper,
        interval_id=interval.pk,
        expected_revision=revision,
        valid_to=today(),
        reason="The interval ended while the form was open",
    )
    data = _edit_data(interval, reason="", valid_to=(today() + timedelta(days=3)).isoformat())
    response = client.post(url, data)
    assert response.status_code == 200
    form = response.context["form"]
    assert form.fields["valid_to"].disabled
    assert "reason" in form.errors
    assert INTERVAL_CHANGED in form.non_field_errors()
    assert form["source"].value() == data["source"]
    assert form["expected_revision"].value() == str(revision)
    interval.refresh_from_db()
    assert (interval.revision, interval.valid_to, interval.source) == (
        changed.revision,
        changed.valid_to,
        changed.source,
    )
    assert _events(interval).count() == 2


@pytest.mark.parametrize("bad_revision", ("", "one", "²"))
def test_invalid_revision_returns_a_form_error(client, keeper, interval, bad_revision):
    client.force_login(keeper)
    response = client.post(
        _url("edit", interval), _edit_data(interval, expected_revision=bad_revision)
    )
    assert response.status_code == 200
    assert "expected_revision" in response.context["form"].errors
    assert _events(interval).count() == 1


def test_unrecognized_component_prefill_opens_the_blank_form(client, keeper):
    client.force_login(keeper)
    response = client.get(_url("create"), {"component": "²"})
    assert response.status_code == 200
    assert not response.context["form"]["component"].value()


def test_a_form_opened_under_a_previous_unit_cannot_save_limits_in_the_new_unit(
    client, keeper, component, dog, mmol
):
    client.force_login(keeper)
    url = _url("create")
    opened = client.get(url, {"component": component.pk})
    assert f"{component.name} ({mmol.symbol})" in _main(opened)
    posted = _create_data_from_form(opened, component, dog)
    other_unit = Unit.objects.create(code="MOL-L", symbol="mol/L", description="Moles per litre")
    update_component(
        actor=keeper,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Correct the synthetic component's unit",
        unit=other_unit,
    )
    response = client.post(url, posted)
    assert response.status_code == 200
    form = response.context["form"]
    assert form.errors
    assert form["low"].value() == posted["low"]
    assert not ReferenceInterval.objects.exists()
    assert not _events().exists()


def test_edit_ignores_posted_immutable_fields_and_the_fixed_end(
    client, keeper, save_interval, dog, cat, make_user
):
    breed = Breed.objects.create(species=dog, name="Synthetic original breed")
    other_breed = Breed.objects.create(species=cat, name="Synthetic second breed")
    other_keeper = make_user("different-catalog-keeper", "supervisor")
    interval = save_interval(
        age_from="6",
        age_from_unit="months",
        age_under="2",
        age_under_unit="years",
        breed=breed,
        valid_to=today(),
    )
    client.force_login(keeper)
    response = client.post(
        _url("edit", interval),
        _edit_data(
            interval,
            component=999999,
            species=cat.pk,
            sex="female",
            age_from="1",
            age_from_days="1",
            age_from_unit="days",
            age_under="5",
            age_under_days="35",
            age_under_unit="weeks",
            breed=other_breed.pk,
            low="9.50",
            high="10.80",
            unit="",
            valid_from=(today() - timedelta(days=14)).isoformat(),
            valid_to=(today() + timedelta(days=1)).isoformat(),
            is_demo="true",
            created_at="2025-01-01T12:00:00Z",
            created_by=other_keeper.pk,
            revision=19,
        ),
    )
    assert response.status_code == 302
    current = ReferenceInterval.objects.get(pk=interval.pk)
    event = _events(interval).get(action="referenceinterval.updated")
    fixed = (
        "component",
        "species",
        "sex",
        "age_from_days",
        "age_from_unit",
        "age_under_days",
        "age_under_unit",
        "breed",
        "low",
        "high",
        "unit",
        "valid_from",
        "valid_to",
        "is_demo",
        "created_by",
    )
    assert all(getattr(current, field) == getattr(interval, field) for field in fixed)
    assert all(event.before[field] == event.after[field] for field in fixed)
    assert current.created_at == interval.created_at
    assert current.source == _edit_data(interval)["source"]
    assert current.revision == 2
    with pytest.raises(ValidationError, match="never change once saved"):
        update_interval(
            actor=keeper, interval_id=current.pk, expected_revision=2, reason="Synthetic", low=0
        )


def test_create_derives_unit_and_provenance_from_trusted_state(
    client, keeper, component, dog, make_user
):
    client.force_login(keeper)
    other = make_user("other-catalog-keeper", "supervisor")
    response = client.post(
        _url("create"),
        _create_data(
            component,
            dog,
            is_demo="true",
            unit="",
            created_by=other.pk,
            reason="posted",
            revision=99,
        ),
    )
    assert response.status_code == 302
    saved = ReferenceInterval.objects.get()
    assert saved.unit_id == component.unit_id
    assert not saved.is_demo
    assert saved.created_by == keeper
    assert saved.revision == 1
    event = _events(saved).get()
    assert event.actor_id == keeper.pk
    assert event.reason == ""
    assert event.after["is_demo"] is False


@pytest.mark.parametrize("kind", ("nonnumeric", "other-species"))
def test_create_rejects_component_and_species_outside_the_offered_scope(
    client, keeper, component, dog, cat, kind
):
    client.force_login(keeper)
    species = dog
    if kind == "nonnumeric":
        component = component.test.components.get(kind=ResultKind.TEXT)
    else:
        species = cat
    response = client.post(_url("create"), _create_data(component, species))
    assert response.status_code == 200
    expected = "species" if kind == "other-species" else "component"
    assert expected in response.context["form"].errors
    assert not ReferenceInterval.objects.exists()
    assert not _events().exists()


@pytest.mark.parametrize("retired", ("component", "test", "species", "breed"))
def test_create_refuses_reference_data_retired_after_the_form_opens(
    client, keeper, component, dog, interval, retired
):
    breed = Breed.objects.create(species=dog, name="Synthetic breed for retired choices")
    client.force_login(keeper)
    url = _url("create")
    opened = client.get(url, {"component": component.pk})
    assert opened.status_code == 200
    assert f'value="{dog.pk}"' in str(opened.context["form"]["species"])
    assert breed.name in str(opened.context["form"]["breed"])
    posted = _create_data_from_form(opened, component, dog, breed=breed.pk)
    actions = {
        "component": (update_component, component, "component"),
        "test": (update_test, component.test, "component"),
        "species": (update_species, dog, "species"),
        "breed": (update_breed, breed, "breed"),
    }
    retire, record, field = actions[retired]
    retire(
        actor=keeper,
        expected_revision=record.revision,
        reason="Retire this choice while the form is open",
        is_active=False,
        **{f"{retired}_id": record.pk},
    )

    response = client.post(url, posted)
    assert response.status_code == 200
    form = response.context["form"]
    assert field in form.errors
    assert form["source"].value() == posted["source"]
    fresh = client.get(url, {"component": component.pk})
    assert fresh.status_code == 200
    fresh_form = fresh.context["form"]
    if field == "component":
        assert not fresh_form[field].value()
        assert component.name not in str(fresh_form[field])
    elif field == "species":
        assert f'value="{dog.pk}"' not in str(fresh_form[field])
    else:
        assert breed.name not in str(fresh_form[field])
    assert list(ReferenceInterval.objects.all()) == [interval]
    assert _events().count() == 1


def test_source_breed_and_reason_are_escaped_in_the_pages_that_show_them(
    client, keeper, save_interval, dog
):
    before = 'Synthetic study <i>"before" & records</i>'
    source = 'Synthetic study <i>"after" & records</i>'
    reason = 'Synthetic <i>"reason" & citation</i>'
    breed = Breed.objects.create(species=dog, name='Synthetic <i>"breed" & lineage</i>')
    interval = save_interval(source=before, breed=breed)
    update_interval(
        actor=keeper, interval_id=interval.pk, expected_revision=1, reason=reason, source=source
    )
    client.force_login(keeper)
    response_by_url = {
        _url("list"): (None, [breed.name]),
        _url("detail", interval): (None, [before, source, reason, breed.name]),
        _url("edit", interval): (None, [source, breed.name]),
        _url("preview"): (
            {"test": interval.component.test_id, "species": dog.pk, "breed": breed.pk},
            [source, breed.name],
        ),
    }
    for url, (parameters, values) in response_by_url.items():
        response = client.get(url, parameters)
        assert response.status_code == 200
        page = _main(response)
        for value in values:
            assert escape(value) in page, url
            assert value not in page, url


def test_conflict_error_marks_demonstration_limits(client, keeper, save_interval, component, dog):
    demo = save_interval(sex="male", is_demo=True)
    client.force_login(keeper)
    response = client.post(_url("create"), _create_data(component, dog))
    assert response.status_code == 200
    assert demo.limits_display in _main(response)
    assert DEMO_LABEL in _main(response)
    assert ReferenceInterval.objects.count() == 1


def test_preview_marks_demonstration_intervals_even_when_passed_over(
    client, keeper, save_interval, component, dog
):
    demo = save_interval(is_demo=True)
    winning = save_interval(sex="male")
    client.force_login(keeper)
    response = client.get(
        _url("preview"), {"test": component.test_id, "species": dog.pk, "sex": "male"}
    )
    assert response.status_code == 200
    row = response.context["rows"][0]
    assert row["applies"] == winning and row["passed_over"] == [demo]
    assert DEMO_LABEL in _main(response)


def test_filtered_list_paginates_the_matching_set_in_a_bounded_query_budget(
    client, keeper, make_user, save_interval, antibody_test, dog, cat, serology, serum
):
    start = today() - timedelta(days=2)
    future = today() + timedelta(days=3)
    test_for_all = create_test(
        actor=keeper,
        code="EX-COUNT",
        name="Synthetic count",
        section=serology,
        specimen_types=[serum],
    )
    other_component = add_component(
        actor=keeper,
        test_id=test_for_all.pk,
        code="INDEX",
        name="Count index",
        kind=ResultKind.NUMERIC,
        decimals=2,
    )
    results = [
        save_interval(
            breed=Breed.objects.create(species=dog, name=f"Synthetic breed {index:02}"),
            source="Synthetic cohort",
            low=str(index),
            high=None,
            valid_from=start,
        )
        for index in range(27)
    ]
    save_interval(source="Synthetic cohort other test", component=other_component, valid_from=start)
    save_interval(
        source="Synthetic cohort other species",
        component=other_component,
        species=cat,
        valid_from=start,
    )
    save_interval(source="Unmatched study", valid_from=start, sex="male")
    save_interval(
        source="Synthetic cohort already ended", valid_from=start, valid_to=today(), sex="female"
    )
    scheduled = save_interval(source="Synthetic cohort withdrawn before use", valid_from=future)
    update_interval(
        actor=keeper,
        interval_id=scheduled.pk,
        expected_revision=1,
        valid_to=future,
        reason="Withdraw before use",
    )

    client.force_login(make_user("list-review-reader", "technologist"))
    params = {
        "q": "cohort",
        "test": antibody_test.pk,
        "species": dog.pk,
        "status": "in_use",
        "sort": "-low",
        "page": 2,
        "per_page": 25,
    }
    with CaptureQueriesContext(connection) as queries:
        response = client.get(_url("list"), params)
    assert response.status_code == 200
    page = response.context["page_obj"]
    assert page.paginator.count == 27
    assert list(page) == [results[1], results[0]]
    assert "26–27</strong>" in _main(response)
    assert "<strong>27</strong> intervals matching filters" in _main(response)
    interval_statements = [
        query["sql"] for query in queries if 'FROM "catalog_referenceinterval"' in query["sql"]
    ]
    assert len(interval_statements) == 2, interval_statements
    assert len(queries) <= 40
    link = re.search(r' class="vr-row-link" href="([^"]+)"', _main(response))
    assert link
    detail = client.get(unescape(link[1]))
    list_url = urlsplit(detail.context["list_url"])
    assert list_url.path == _url("list")
    assert dict(parse_qsl(list_url.query)) == {key: str(value) for key, value in params.items()}

    # Test and species differ independently, and a cancelled future interval counts as ended.
    for changes, count in (
        ({"test": ""}, 28),
        ({"test": "", "species": ""}, 29),
        ({"status": "scheduled"}, 0),
        ({"status": "ended"}, 2),
        ({"species": "unrecognized"}, 0),
    ):
        page = client.get(_url("list"), params | changes).context["page_obj"]
        assert page.paginator.count == count


# An interval's page names the animals it is for and shows its other bands (d4, change 2).


@pytest.fixture
def every_species_component(keeper, serology, serum):
    test = create_test(
        actor=keeper,
        code="EX-BANDS",
        name="Synthetic bands",
        section=serology,
        specimen_types=[serum],
    )
    return add_component(
        actor=keeper,
        test_id=test.pk,
        code="BAND",
        name="Band index",
        kind=ResultKind.NUMERIC,
        decimals=2,
    )


def _bands_section(response):
    return _main(response).split('id="bands-heading"', 1)[1].split('id="history-heading"', 1)[0]


def test_an_interval_is_titled_by_the_animals_it_is_for(client, keeper, save_interval):
    interval = save_interval(age_under=6, age_under_unit="months", sex="female")
    title = "Antibody index · Dog · Female, intact or spayed · Under 6 months"
    client.force_login(keeper)
    response = client.get(_url("detail", interval))
    assert response.context["page_title"] == title
    page = response.content.decode()
    titles = re.findall(r"<title>(.*?)</title>", page, re.S)
    assert [text.strip() for text in titles] == [
        f"{title} · Reference intervals · OpenBGA Veterinary LIMS"
    ]
    headings = re.findall(r"<h1\b[^>]*>(.*?)</h1>", page, re.S)
    assert [text.strip() for text in headings] == [title]
    crumbs = re.findall(r'<li class="breadcrumb-item active" aria-current="page">(.*?)</li>', page)
    assert crumbs == [title]
    # The edit form's breadcrumb leads back to the record under the same name.
    edit = client.get(_url("edit", interval))
    assert (title, _url("detail", interval)) in edit.context["crumbs"]


def test_the_page_lists_the_bands_in_use_and_not_yet_in_use(
    client, make_user, save_interval, every_species_component, component, dog, cat
):
    start = today() - timedelta(days=7)
    band = {"component": every_species_component, "valid_from": start}
    every = save_interval(**band)
    young = save_interval(**band, age_under=6, age_under_unit="months")
    male = save_interval(**(band | {"valid_from": today() + timedelta(days=10)}), sex="male")
    ended = save_interval(**band, sex="female", valid_to=today())
    others = (
        save_interval(**band, species=cat),
        save_interval(component=component, valid_from=start),
    )
    client.force_login(make_user("bands-reader", "technologist"))

    response = client.get(_url("detail", young))
    assert response.status_code == 200
    bands = response.context["bands"]
    assert [entry["interval"] for entry in bands] == [every, male, young]
    assert [entry["label"] for entry in bands] == ["In use", "Not yet in use", "In use"]
    assert [entry["current"] for entry in bands] == [False, False, True]
    assert response.context["ended_count"] == 1

    section = _bands_section(response)
    assert "Band index intervals for Dog" in _main(response)
    # The words mark this interval's row; no row claims to be the page.
    assert "<tr aria-current" not in section
    assert section.count("This interval") == 1
    for shown in (every, male):
        assert _url("detail", shown) in section
    for hidden in (young, ended, *others):
        assert f'href="{_url("detail", hidden)}"' not in section
    assert "the most specific applies" in section

    # "Ended intervals" opens the list at the ended ones of this component and species.
    link = re.search(r'<a href="([^"]+)">Ended intervals</a> \(1\)', section)
    assert link
    listed = client.get(unescape(link[1]))
    assert list(listed.context["page_obj"]) == [ended]


def test_an_ended_interval_is_left_out_of_its_bands(client, keeper, save_interval):
    every = save_interval()
    ended = save_interval(sex="male", valid_to=today())
    client.force_login(keeper)
    response = client.get(_url("detail", ended))
    assert [entry["interval"] for entry in response.context["bands"]] == [every]
    section = _bands_section(response)
    assert "This interval has ended, so it is not listed." in section
    assert "This interval</div>" not in section
    # The band in use links to the ended one; once it ends too, nothing is listed.
    response = client.get(_url("detail", every))
    section = _bands_section(response)
    assert "Ended intervals</a> (1)" in section
    update_interval(
        actor=keeper,
        interval_id=every.pk,
        expected_revision=every.revision,
        reason="Synthetic: replaced",
        valid_to=today(),
    )
    response = client.get(_url("detail", every))
    assert response.context["bands"] == []
    assert "None in use or planned" in _bands_section(response)


def test_a_breed_band_is_named_by_its_breed(client, keeper, save_interval, dog):
    every = save_interval()
    breed = Breed.objects.create(species=dog, name="Synthetic Spaniel")
    narrow = save_interval(breed=breed)
    client.force_login(keeper)
    section = _bands_section(client.get(_url("detail", every)))
    assert f'href="{_url("detail", narrow)}">Dog · Synthetic Spaniel</a>' in section
    assert "none has ended." in section


def test_the_page_reads_its_bands_in_the_same_number_of_queries_however_many(
    client, make_user, save_interval, dog
):
    interval = save_interval()
    client.force_login(make_user("bands-counter", "technologist"))
    client.get(_url("detail", interval))  # the session and menu, read once beforehand

    with CaptureQueriesContext(connection) as alone:
        response = client.get(_url("detail", interval))
    assert len(response.context["bands"]) == 1

    spaniel = Breed.objects.create(species=dog, name="Synthetic Spaniel")
    terrier = Breed.objects.create(species=dog, name="Synthetic Terrier")
    save_interval(breed=spaniel)
    save_interval(breed=terrier, age_under=1, age_under_unit="years")
    save_interval(age_under=6, age_under_unit="months")
    save_interval(sex="male", valid_from=today() + timedelta(days=3))
    save_interval(sex="female", valid_to=today())
    with CaptureQueriesContext(connection) as many:
        response = client.get(_url("detail", interval))
    assert len(response.context["bands"]) == 5
    section = _bands_section(response)
    assert "Dog · Synthetic Spaniel" in section
    assert "Dog · Under 1 year · Synthetic Terrier" in section
    assert section.count("0.50 to 2.25 mmol/L") == 5
    assert len(many) == len(alone), [query["sql"] for query in many]


def test_a_band_starting_today_is_in_use_and_one_ending_today_has_ended(
    client, keeper, save_interval
):
    every = save_interval()
    starts = save_interval(sex="male", valid_from=today())
    ends = save_interval(sex="female", valid_to=today())
    client.force_login(keeper)
    response = client.get(_url("detail", every))
    bands = {entry["interval"]: entry["label"] for entry in response.context["bands"]}
    assert bands == {every: "In use", starts: "In use"}
    assert response.context["ended_count"] == 1
    section = _bands_section(response)
    assert f'href="{_url("detail", ends)}"' not in section
    assert "Ended intervals</a> (1)" in section

    response = client.get(_url("detail", ends))
    assert response.context["interval_ended"]
    assert "This interval has ended, so it is not listed." in _bands_section(response)


def test_an_interval_never_in_use_says_so_rather_than_ended(client, keeper, save_interval):
    every = save_interval()
    starts = save_interval(sex="male", valid_from=today())
    # Ended on its own first day, so it never applied.
    never = update_interval(
        actor=keeper,
        interval_id=starts.pk,
        expected_revision=starts.revision,
        reason="Synthetic: withdrawn before use",
        valid_to=today(),
    )
    client.force_login(keeper)
    response = client.get(_url("detail", never))
    assert [entry["interval"] for entry in response.context["bands"]] == [every]
    section = _bands_section(response)
    assert "This interval was never in use, so it is not listed." in section
    assert "has ended" not in section
    assert "Never in use" in _main(response).split('id="interval-heading"', 1)[0]


def test_the_bands_keep_the_list_filters_for_the_breadcrumb(
    client, keeper, save_interval, antibody_test, dog
):
    every = save_interval()
    young = save_interval(age_under=6, age_under_unit="months")
    params = {
        "q": "Antibody",
        "test": str(antibody_test.pk),
        "species": str(dog.pk),
        "status": "in_use",
        "sort": "-low",
    }
    client.force_login(keeper)
    response = client.get(_url("detail", every), {"list": urlencode(params)})
    link = re.search(
        rf'class="vr-row-link" href="({re.escape(_url("detail", young))}[^"]*)"',
        _bands_section(response),
    )
    assert link and "?list=" in link[1]
    opened = client.get(unescape(link[1]))
    assert opened.context["interval"] == young
    list_url = urlsplit(opened.context["list_url"])
    assert list_url.path == _url("list")
    assert dict(parse_qsl(list_url.query)) == params
    crumb = re.search(
        r'<li class="breadcrumb-item"><a href="([^"]+)">Reference intervals</a>',
        opened.content.decode(),
    )
    assert crumb and unescape(crumb[1]) == opened.context["list_url"]


def test_the_status_of_each_band_reads_the_laboratory_day_near_midnight(
    client, keeper, save_interval, settings, monkeypatch
):
    utc_day = db_today()
    every = save_interval(valid_from=utc_day - timedelta(days=7))
    ends = save_interval(sex="male", valid_from=every.valid_from, valid_to=utc_day + timedelta(1))
    starts = save_interval(sex="female", valid_from=utc_day + timedelta(1))
    # 01:30 UTC on the next day is still the evening before in New York, the laboratory's zone.
    settings.TIME_ZONE = "America/New_York"
    stamp = datetime.combine(utc_day + timedelta(1), time(1, 30), tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    client.force_login(keeper)
    with timezone.override("UTC"):
        assert today() == utc_day
        response = client.get(_url("detail", every))
    bands = {entry["interval"]: entry["label"] for entry in response.context["bands"]}
    assert bands == {every: "In use", ends: "In use", starts: "Not yet in use"}
    assert response.context["ended_count"] == 0


def test_ended_intervals_opens_the_list_at_this_component_only(
    client, keeper, save_interval, serology, serum, dog, cat
):
    test = create_test(
        actor=keeper,
        code="EX-CALCIUM",
        name="Synthetic calcium",
        section=serology,
        specimen_types=[serum],
    )
    calcium, ionized = (
        add_component(
            actor=keeper,
            test_id=test.pk,
            code=code,
            name=name,
            kind=ResultKind.NUMERIC,
            decimals=2,
        )
        for code, name in (("CA", "Calcium"), ("ICA", "Ionized calcium"))
    )
    ended = {component: [] for component in (calcium, ionized)}
    shown = {}
    for component in (calcium, ionized):
        shown[component] = save_interval(component=component)
        ended[component].append(save_interval(component=component, sex="male", valid_to=today()))
        # Another species' ended interval of the same component is not counted or listed.
        save_interval(component=component, species=cat, valid_to=today())
    ended[calcium].append(save_interval(component=calcium, sex="female", valid_to=today()))
    client.force_login(keeper)

    for component in (calcium, ionized):
        response = client.get(_url("detail", shown[component]))
        count = response.context["ended_count"]
        assert count == len(ended[component])
        link = re.search(
            rf'<a href="([^"]+)">Ended intervals</a> \({count}\)', _bands_section(response)
        )
        assert link
        target = urlsplit(unescape(link[1]))
        assert dict(parse_qsl(target.query)) == {
            "component": str(component.pk),
            "test": str(test.pk),
            "species": str(dog.pk),
            "status": "ended",
        }
        page = client.get(unescape(link[1])).context["page_obj"]
        assert set(page) == set(ended[component])
        assert page.paginator.count == count
