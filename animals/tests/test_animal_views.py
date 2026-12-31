"""The animal pages: who reads and who changes, finding animals, recording and changing them with
their identifiers, the "save anyway" flow, stale forms and the history."""

import datetime
import html

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags

from animals.models import Animal, AnimalIdentifier, Breed, Species
from animals.services import (
    ANIMAL_CHANGED,
    IDENTIFIER_CHANGED,
    add_identifier,
    create_animal,
    update_animal,
    update_identifier,
)
from clients.models import Client
from core.models import AuditEvent

from .conftest import READERS

pytestmark = pytest.mark.django_db

CHIP = "985112003456789"
CHIP_SPACED = "985 112 003 456 789"
WRITERS = ("admin", "supervisor", "client_services", "technologist")
READ_ONLY = ("pathologist", "billing")


@pytest.fixture
def cs(make_user):
    return make_user("cs", "client_services")


@pytest.fixture
def practice(db):
    return Client.objects.create(
        name="Example Animal Hospital",
        account_number="EXHOSP",
        organization_type="companion_practice",
    )


@pytest.fixture
def rex(cs, clinic, dog, beagle):
    return create_animal(
        actor=cs,
        client_id=clinic.pk,
        species=dog,
        breed=beagle,
        name="Rex",
        sex="male",
        birth_date=datetime.date(2020, 1, 1),
        identifiers=[("microchip", CHIP_SPACED)],
    )


@pytest.fixture
def chip(rex):
    return rex.identifiers.get()


def pages(animal, identifier):
    return {
        "list": reverse("animal:list"),
        "create": reverse("animal:create"),
        "detail": reverse("animal:detail", args=[animal.pk]),
        "edit": reverse("animal:edit", args=[animal.pk]),
        "identifier-add": reverse("animal:identifier-add", args=[animal.pk]),
        "identifier-edit": reverse("animal:identifier-edit", args=[animal.pk, identifier.pk]),
    }


READ_PAGES = ("list", "detail")
CHANGE_PAGES = ("create", "edit", "identifier-add", "identifier-edit")


def edit_data(animal, **changes):
    data = {
        "name": animal.name,
        "species": animal.species_id,
        "breed": animal.breed_id or "",
        "breed_text": animal.breed_text,
        "sex": animal.sex,
        "birth_date": animal.birth_date.isoformat() if animal.birth_date else "",
        "markings": animal.markings,
        "owner_name": animal.owner_name,
        "expected_revision": animal.revision,
        "reason": "Correction",
        **({"is_active": "on"} if animal.is_active else {}),
        **changes,
    }
    return {key: value for key, value in data.items() if value is not None}


def new_data(client, species, **changes):
    return {"client": client.pk, "species": species.pk, "sex": "unknown", **changes}


def numbers(response):
    return [animal.number for animal in response.context["page_obj"]]


# --- Who may open what -------------------------------------------------------------------------


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_reads_the_list_and_an_animals_page(client, make_user, rex, chip, role):
    client.force_login(make_user(f"reader-{role}", role))
    page = pages(rex, chip)
    listing = client.get(page["list"])
    detail = client.get(page["detail"])
    assert listing.status_code == detail.status_code == 200
    assert rex.number in listing.content.decode()
    body = detail.content.decode()
    assert rex.number in body and "Rex" in body and "Beagle" in body and CHIP_SPACED in body
    keeps = role in WRITERS
    for name in ("edit", "identifier-add", "identifier-edit"):
        assert (f'href="{page[name]}"' in body) is keeps, name
    assert (f'href="{page["create"]}"' in listing.content.decode()) is keeps


@pytest.mark.parametrize("role", WRITERS)
def test_the_animal_keepers_open_every_form(client, make_user, rex, chip, role):
    client.force_login(make_user(f"keeper-{role}", role))
    page = pages(rex, chip)
    for name in CHANGE_PAGES:
        assert client.get(page[name]).status_code == 200, name


@pytest.mark.parametrize("role", READ_ONLY)
def test_pathologists_and_billing_cannot_open_or_submit_a_form(client, make_user, rex, chip, role):
    client.force_login(make_user(f"reader-{role}", role))
    page = pages(rex, chip)
    for name in CHANGE_PAGES:
        assert client.get(page[name]).status_code == 403, name
    posts = {
        "create": new_data(rex.client, rex.species, name="Refused"),
        "edit": edit_data(rex, name="Refused"),
        "identifier-add": {"scheme": "ear_tag", "value": "T1"},
        "identifier-edit": {"expected_revision": 1, "reason": "x"},
    }
    for name in CHANGE_PAGES:
        assert client.post(page[name], posts[name]).status_code == 403, name
    assert Animal.objects.count() == 1 and AnimalIdentifier.objects.count() == 1
    assert chip.is_active and Animal.objects.get().name == "Rex"
    assert AuditEvent.objects.count() == 2  # the animal's and its identifier's creation only


def test_staff_without_a_role_and_portal_accounts_are_refused_everywhere(
    client, make_user, rex, chip, clinic
):
    page = pages(rex, chip)
    for account in (
        make_user("owner", is_staff=True, is_superuser=True),  # no laboratory role
        make_user("portal", client=clinic),
    ):
        client.force_login(account)
        for name, url in page.items():
            assert client.get(url).status_code == 403, name
        for name in CHANGE_PAGES:
            assert client.post(url := page[name], {"name": "Refused"}).status_code == 403, url
    assert Animal.objects.count() == 1 and AuditEvent.objects.count() == 2


def test_visitors_who_are_not_signed_in_are_sent_to_sign_in(client, rex, chip):
    for name, url in pages(rex, chip).items():
        response = client.get(url)
        assert response.status_code == 302, name
        assert reverse("account_login") in response["Location"]
        assert client.post(url, {}).status_code == 302
    assert Animal.objects.count() == 1


def test_an_inactive_keeper_is_refused(client, make_user, rex, chip):
    keeper = make_user("gone", "supervisor")
    client.force_login(keeper)
    keeper.is_active = False
    keeper.save()
    for name, url in pages(rex, chip).items():
        assert client.get(url).status_code in (302, 403), name
    assert Animal.objects.count() == 1


def test_a_role_removed_after_the_form_was_drawn_refuses_the_save(client, make_user, rex):
    keeper = make_user("leaving", "client_services")
    client.force_login(keeper)
    url = reverse("animal:edit", args=[rex.pk])
    assert client.get(url).status_code == 200
    keeper.groups.clear()
    response = client.post(url, edit_data(rex, name="Refused"))
    assert response.status_code == 403
    assert Animal.objects.get().name == "Rex" and AuditEvent.objects.count() == 2


def test_unknown_animals_and_identifiers_are_not_found(client, cs, rex, chip):
    client.force_login(cs)
    for name in ("animal:detail", "animal:edit", "animal:identifier-add"):
        assert client.get(reverse(name, args=[999999])).status_code == 404, name
    assert client.post(reverse("animal:edit", args=[999999]), {}).status_code == 404
    assert client.get(reverse("animal:identifier-edit", args=[999999, chip.pk])).status_code == 404
    assert client.get(reverse("animal:identifier-edit", args=[rex.pk, 999999])).status_code == 404


def test_an_identifier_of_another_animal_is_not_found(client, cs, rex, chip, dog):
    other = create_animal(actor=cs, client_id=rex.client_id, species=dog, name="Other")
    client.force_login(cs)
    url = reverse("animal:identifier-edit", args=[other.pk, chip.pk])
    assert client.get(url).status_code == 404
    posted = {"expected_revision": 1, "reason": "Moved"}
    assert client.post(url, posted).status_code == 404
    chip.refresh_from_db()
    assert chip.is_active and chip.revision == 1


# --- Finding animals ---------------------------------------------------------------------------


@pytest.fixture
def herd(cs, clinic, dog, chicken, practice):
    """Rex (male dog, clinic, chip), Bea (female dog, practice, AIN and tag), Clucky (hen,
    clinic, tag) and Old Max (inactive dog, clinic)."""
    rex = create_animal(
        actor=cs,
        client_id=clinic.pk,
        species=dog,
        name="Rex",
        sex="male",
        identifiers=[("microchip", CHIP_SPACED)],
    )
    bea = create_animal(
        actor=cs,
        client_id=practice.pk,
        species=dog,
        name="Bea",
        sex="female",
        identifiers=[("ain", "840 003 456 789 012"), ("ear_tag", "Blue-7")],
    )
    clucky = create_animal(
        actor=cs,
        client_id=clinic.pk,
        species=chicken,
        name="Clucky",
        sex="female",
        identifiers=[("ear_tag", "B-77")],
    )
    max_ = create_animal(actor=cs, client_id=clinic.pk, species=dog, name="Old Max", sex="male")
    update_animal(actor=cs, animal_id=max_.pk, expected_revision=1, reason="Gone", is_active=False)
    return {"rex": rex, "bea": bea, "clucky": clucky, "max": max_}


def listed(http, **params):
    response = http.get(reverse("animal:list"), params)
    assert response.status_code == 200
    return numbers(response)


def test_the_list_shows_every_animal_newest_first(client, cs, herd):
    client.force_login(cs)
    assert listed(client) == ["AN-000004", "AN-000003", "AN-000002", "AN-000001"]


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("rex", ["rex"]),
        ("REX", ["rex"]),
        ("  Rex ", ["rex"]),
        ("max", ["max"]),
        ("c", ["clucky"]),
        ("AN-000002", ["bea"]),
        ("an-000002", ["bea"]),
        ("000003", ["clucky"]),
        ("985 112", ["rex"]),
        ("985112", ["rex"]),
        ("985-112 003", ["rex"]),
        ("456789012", ["bea"]),
        ("840 003 456", ["bea"]),
        ("blue7", ["bea"]),
        ("blue 7", ["bea"]),
        ("B-7", ["clucky"]),
        ("b 7", ["clucky"]),
        ("nobody", []),
        ("985 999", []),
    ],
)
def test_search_finds_animals_by_name_number_or_identifier_however_spaced(
    client, cs, herd, query, found
):
    client.force_login(cs)
    assert sorted(listed(client, q=query)) == sorted(herd[name].number for name in found)


def test_search_finds_an_animal_once_when_two_identifiers_match(client, cs, herd):
    add_identifier(actor=cs, animal_id=herd["bea"].pk, scheme="tattoo", value="Blue 7 L")
    client.force_login(cs)
    assert listed(client, q="blue7") == [herd["bea"].number]


def test_search_also_finds_an_animal_by_an_identifier_that_is_inactive(client, cs, herd):
    chip = herd["rex"].identifiers.get()
    update_identifier(
        actor=cs, identifier_id=chip.pk, expected_revision=1, reason="Wrong", is_active=False
    )
    client.force_login(cs)
    assert listed(client, q="985 112") == [herd["rex"].number]
    # The inactive identifier is not shown on the list row, only found.
    row = client.get(reverse("animal:list"), {"q": "985 112"}).content.decode()
    assert herd["rex"].number in row


def test_the_list_shows_species_breed_sex_client_and_identifiers(client, cs, herd):
    client.force_login(cs)
    body = client.get(reverse("animal:list"), {"q": "Bea"}).content.decode()
    for text in ("AN-000002", "Bea", "Dog", "Example Animal Hospital", "Blue-7"):
        assert text in body
    assert "AIN" in body and "840 003 456 789 012" in body


@pytest.mark.parametrize(
    ("params", "found"),
    [
        ({"sex": "female"}, ["bea", "clucky"]),
        ({"sex": "male"}, ["rex", "max"]),
        ({"sex": "unknown"}, []),
        ({"active": "yes"}, ["rex", "bea", "clucky"]),
        ({"active": "no"}, ["max"]),
        ({"active": "all"}, ["rex", "bea", "clucky", "max"]),
        ({"active": "yes", "sex": "male"}, ["rex"]),
        ({"q": "a", "sex": "female", "active": "yes"}, ["bea", "clucky"]),
    ],
)
def test_the_list_filters_by_sex_and_status(client, cs, herd, params, found):
    client.force_login(cs)
    assert sorted(listed(client, **params)) == sorted(herd[name].number for name in found)


def test_the_list_filters_by_species_and_by_organization(
    client, cs, herd, dog, chicken, clinic, practice
):
    client.force_login(cs)
    assert sorted(listed(client, species=chicken.pk)) == [herd["clucky"].number]
    assert sorted(listed(client, species=dog.pk)) == sorted(
        herd[name].number for name in ("rex", "bea", "max")
    )
    assert listed(client, client=practice.pk) == [herd["bea"].number]
    assert sorted(listed(client, client=clinic.pk)) == sorted(
        herd[name].number for name in ("rex", "clucky", "max")
    )
    assert listed(client, client=clinic.pk, species=chicken.pk) == [herd["clucky"].number]


@pytest.mark.parametrize(
    "params", [{"species": "999999"}, {"client": "999999"}, {"sex": "gelding"}, {"species": "x"}]
)
def test_a_filter_that_is_not_valid_shows_no_rows(client, cs, herd, params):
    client.force_login(cs)
    assert listed(client, **params) == []


def test_the_list_sorts_by_its_columns(client, cs, herd):
    client.force_login(cs)
    assert listed(client, sort="name") == ["AN-000002", "AN-000003", "AN-000004", "AN-000001"]
    assert listed(client, sort="-name") == ["AN-000001", "AN-000004", "AN-000003", "AN-000002"]
    assert listed(client, sort="number") == ["AN-000001", "AN-000002", "AN-000003", "AN-000004"]


def test_the_list_pages_and_keeps_its_query_count_with_more_rows_than_one_page(
    client, cs, clinic, dog, beagle, django_assert_max_num_queries
):
    def add_animals(start, count):
        Animal.objects.bulk_create(
            Animal(
                number=f"AN-{n:06d}",
                client=clinic,
                species=dog,
                breed=beagle,
                name=f"Example {n}",
            )
            for n in range(start, start + count)
        )
        AnimalIdentifier.objects.bulk_create(
            AnimalIdentifier(animal=animal, scheme=scheme, value=f"{scheme[:2]}{animal.pk}")
            for animal in Animal.objects.filter(number__gte=f"AN-{start:06d}")
            for scheme in ("ear_tag", "tattoo")
        )

    client.force_login(cs)
    url = reverse("animal:list")
    add_animals(1, 3)
    client.get(url, {"per_page": 25})  # warm caches and save the page size once
    with CaptureQueriesContext(connection) as few:
        assert len(client.get(url, {"per_page": 25}).context["page_obj"]) == 3
    few_queries = len(few)  # read now: the next request resets the connection's query log
    add_animals(4, 57)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 25})
    many_queries = len(many)
    page = response.context["page_obj"]
    assert page.paginator.count == 60 and len(page) == 25 and page.paginator.num_pages == 3
    assert many_queries == few_queries  # no query per row
    assert [
        animal.number for animal in client.get(url, {"per_page": 25, "page": 3}).context["page_obj"]
    ][0] == "AN-000010"
    with django_assert_max_num_queries(few_queries + 1):
        client.get(url, {"per_page": 25, "q": "Example"})
    body = response.content.decode()
    assert "ear_tag" not in body and "Ear tag" in body  # the active identifiers are on the rows


# --- An animal's page --------------------------------------------------------------------------


def test_an_animals_page_shows_its_facts_identifiers_and_history(client, cs, rex, chip):
    update_animal(
        actor=cs, animal_id=rex.pk, expected_revision=1, reason="Neutered", sex="male_castrated"
    )
    client.force_login(cs)
    response = client.get(reverse("animal:detail", args=[rex.pk]))
    body = html.unescape(response.content.decode())
    assert response.context["age"].endswith("years") and response.context["can_keep_animals"]
    for text in (
        "AN-000001",
        "Rex",
        "Example Clinic",
        "Dog",
        "Beagle",
        "Castrated male",
        "Microchip",
        CHIP_SPACED,
        "Animal recorded",
        f'Identifier added: Microchip <span class="vr-id-text">{CHIP_SPACED}</span>',
        "Animal changed",
        "Neutered",
    ):
        assert text in body, text
    changes = [entry["changes"] for entry in response.context["history"]]
    assert [("Sex", "Male", "Castrated male")] in changes


def test_an_inactive_animal_and_identifier_say_so(client, cs, rex, chip):
    update_identifier(
        actor=cs, identifier_id=chip.pk, expected_revision=1, reason="Wrong", is_active=False
    )
    update_animal(actor=cs, animal_id=rex.pk, expected_revision=1, reason="Gone", is_active=False)
    client.force_login(cs)
    body = client.get(reverse("animal:detail", args=[rex.pk])).content.decode()
    assert "This animal is inactive" in body
    assert "Identifier deactivated: Microchip" in html.unescape(body)


def test_a_new_animal_page_has_no_age_when_none_is_recorded(client, cs, clinic, dog):
    animal = create_animal(actor=cs, client_id=clinic.pk, species=dog)
    client.force_login(cs)
    response = client.get(reverse("animal:detail", args=[animal.pk]))
    assert response.context["age"] == ""


def test_the_history_shows_the_owners_name_changed_without_its_values(client, cs, practice, dog):
    animal = create_animal(
        actor=cs, client_id=practice.pk, species=dog, name="Rex", owner_name="Sam Example"
    )
    client.force_login(cs)
    response = client.post(
        reverse("animal:edit", args=[animal.pk]),
        edit_data(animal, owner_name="Pat Example", reason="New owner"),
    )
    assert response.status_code == 302
    detail = client.get(reverse("animal:detail", args=[animal.pk]))
    body = html.unescape(detail.content.decode())
    assert ("Owner's name", "Not shown", "Changed") in [
        change for entry in detail.context["history"] for change in entry["changes"]
    ]
    assert "Owner's name" in body and "New owner" in body
    assert "Sam Example" not in body  # the old name is nowhere on the page
    assert body.count("Pat Example") == 1  # the new one only in the facts, not the history
    for event in AuditEvent.objects.all():
        assert "owner_name" not in event.before and "owner_name" not in event.after


def test_the_edit_page_shows_the_owners_name_to_those_who_may_change_it(client, cs, practice, dog):
    animal = create_animal(
        actor=cs, client_id=practice.pk, species=dog, name="Rex", owner_name="Sam Example"
    )
    client.force_login(cs)
    assert "Sam Example" in client.get(reverse("animal:edit", args=[animal.pk])).content.decode()


# --- Recording an animal -----------------------------------------------------------------------


def test_a_keeper_records_an_animal_with_a_first_identifier(client, cs, clinic, dog, beagle):
    client.force_login(cs)
    response = client.post(
        reverse("animal:create"),
        new_data(
            clinic,
            dog,
            name="Bea",
            breed=beagle.pk,
            sex="female",
            markings="Tricolour",
            identifier_scheme="microchip",
            identifier_value=CHIP_SPACED,
        ),
        follow=True,
    )
    animal = Animal.objects.get()
    assert response.redirect_chain == [(reverse("animal:detail", args=[animal.pk]), 302)]
    assert "Bea recorded as AN-000001" in strip_tags(response.content.decode())
    assert (animal.breed, animal.client, animal.created_by.username) == (beagle, clinic, "cs")
    assert animal.identifiers.get().value == CHIP_SPACED
    actions = [event.action for event in AuditEvent.objects.all()]
    assert actions == ["animal.created", "animal_identifier.added"]


def test_an_animal_can_be_recorded_without_an_identifier(client, cs, clinic, dog):
    client.force_login(cs)
    response = client.post(reverse("animal:create"), new_data(clinic, dog))
    assert response.status_code == 302
    assert Animal.objects.get().identifiers.count() == 0


def test_a_form_with_problems_shows_them_and_keeps_the_input(client, cs, clinic, chicken):
    client.force_login(cs)
    response = client.post(
        reverse("animal:create"),
        new_data(
            clinic,
            chicken,
            name="Clucky",
            sex="male_castrated",
            identifier_scheme="microchip",
            identifier_value="123",
        ),
    )
    assert response.status_code == 200 and not Animal.objects.exists()
    body = html.unescape(response.content.decode())
    assert "Clucky" in body
    assert "Choose a sex offered for chicken" in body
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"identifier_scheme": "microchip", "identifier_value": "123"},
        {"identifier_scheme": "microchip"},
        {"identifier_value": "T1"},
        {"identifier_scheme": "ain", "identifier_value": "84000345678901"},
        {"birth_date": "2999-01-01"},
        {"birth_date": "2020-01-01", "estimated_age_value": "2", "estimated_age_unit": "years"},
        {"estimated_age_value": "2"},
        {"estimated_age_unit": "years"},
        {"sex": "gelding"},
        {"owner_name": "Sam Example"},  # the clinic is not a practice
    ],
)
def test_the_form_refuses_what_the_service_refuses(client, cs, clinic, dog, bad):
    client.force_login(cs)
    response = client.post(reverse("animal:create"), new_data(clinic, dog, **bad))
    assert response.status_code == 200
    assert not Animal.objects.exists() and not AuditEvent.objects.exists()


def test_an_estimated_age_without_its_day_is_given_today(client, cs, clinic, dog):
    client.force_login(cs)
    client.post(
        reverse("animal:create"),
        new_data(clinic, dog, estimated_age_value="2", estimated_age_unit="years"),
    )
    animal = Animal.objects.get()
    assert animal.estimated_age_given_on == timezone.localdate()
    assert animal.age_at(timezone.localdate()).describe() == "about 2 years"


def test_an_inactive_client_cannot_be_chosen(client, cs, clinic, dog):
    Client.objects.filter(pk=clinic.pk).update(is_active=False)
    client.force_login(cs)
    response = client.post(reverse("animal:create"), new_data(clinic, dog))
    assert response.status_code == 200 and not Animal.objects.exists()


def test_the_client_preset_fills_the_organization_and_returns_to_its_page(client, cs, clinic):
    client.force_login(cs)
    response = client.get(reverse("animal:create"), {"client": clinic.pk})
    assert response.status_code == 200
    assert response.context["form"].fields["client"].initial == clinic.pk
    assert response.context["cancel_url"] == reverse("clients:client-detail", args=[clinic.pk])
    assert [strip_tags(label) for label, _url in response.context["crumbs"]] == [
        "Client organizations",
        "Example Clinic",
        "New animal",
    ]
    assert "Example Clinic" in response.content.decode()


@pytest.mark.parametrize("value", ["", "abc", "0", "999999", "-1", "1.5"])
def test_a_client_preset_that_is_not_an_organization_is_ignored(client, cs, clinic, value):
    client.force_login(cs)
    response = client.get(reverse("animal:create"), {"client": value})
    assert response.status_code == 200
    assert response.context["form"].fields["client"].initial is None
    assert response.context["cancel_url"] == reverse("animal:list")


def test_a_client_preset_of_an_inactive_organization_is_ignored(client, cs, clinic):
    Client.objects.filter(pk=clinic.pk).update(is_active=False)
    client.force_login(cs)
    response = client.get(reverse("animal:create"), {"client": clinic.pk})
    assert response.status_code == 200
    assert response.context["form"].fields["client"].initial is None


def test_the_preset_does_not_override_the_posted_organization(client, cs, clinic, practice, dog):
    client.force_login(cs)
    url = reverse("animal:create") + f"?client={clinic.pk}"
    assert client.post(url, new_data(practice, dog)).status_code == 302
    assert Animal.objects.get().client == practice


# --- The "save anyway" flow ----------------------------------------------------------------------


def offered(response):
    """The hidden field a page drawing the "save anyway" box carries: the ids of the animals it
    shows holding the identifier, which a confirmation covers."""
    return response.context["form"]["confirm_duplicates_offered"].value()


def test_a_duplicate_identifier_on_a_new_animal_is_offered_and_saved_when_confirmed(
    client, cs, rex, chip, dog
):
    client.force_login(cs)
    data = new_data(
        rex.client, dog, name="Twin", identifier_scheme="microchip", identifier_value=CHIP
    )
    first = client.post(reverse("animal:create"), data)
    body = html.unescape(first.content.decode())
    assert first.status_code == 200 and Animal.objects.count() == 1
    assert "is held by" in body and "AN-000001 Rex" in body
    assert "different animal: save anyway" in body
    assert "tick the box at the end of the form" in body
    assert 'name="confirm_duplicates_offered"' in body
    assert "Twin" in body  # the input is kept

    second = client.post(
        reverse("animal:create"),
        {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"},
    )
    assert second.status_code == 302 and Animal.objects.count() == 2
    twin = Animal.objects.get(name="Twin")
    event = AuditEvent.objects.get(
        action="animal_identifier.added", object_id=str(twin.identifiers.get().pk)
    )
    assert event.after["confirmed_duplicate_of"] == [rex.number]
    shown = html.unescape(client.get(reverse("animal:detail", args=[twin.pk])).content.decode())
    assert "Confirmed as a different animal from AN-000001, which holds" in strip_tags(shown)


def test_the_box_is_offered_again_when_it_is_not_ticked(client, cs, rex, chip, dog):
    client.force_login(cs)
    data = new_data(rex.client, dog, identifier_scheme="microchip", identifier_value=CHIP)
    client.post(reverse("animal:create"), data)
    again = client.post(reverse("animal:create"), {**data, "confirm_duplicates_offered": "1"})
    assert again.status_code == 200 and Animal.objects.count() == 1
    assert "is held by" in again.content.decode()


def test_there_is_no_box_until_a_duplicate_is_found(client, cs, rex, chip, dog):
    client.force_login(cs)
    assert 'name="confirm_duplicates"' not in client.get(reverse("animal:create")).content.decode()
    data = new_data(rex.client, dog, identifier_scheme="microchip", identifier_value="123456789")
    assert client.post(reverse("animal:create"), data).status_code == 302


def test_a_duplicate_identifier_added_to_an_animal_is_offered_and_saved_when_confirmed(
    client, cs, rex, chip, dog
):
    other = create_animal(actor=cs, client_id=rex.client_id, species=dog, name="Twin")
    client.force_login(cs)
    url = reverse("animal:identifier-add", args=[other.pk])
    data = {"scheme": "microchip", "value": CHIP}
    first = client.post(url, data)
    assert first.status_code == 200 and "is held by" in first.content.decode()
    assert "save anyway" in first.content.decode() and not other.identifiers.exists()
    second = client.post(
        url, {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"}
    )
    assert second.status_code == 302 and other.identifiers.count() == 1


def test_reactivating_a_duplicate_identifier_is_offered_and_saved_when_confirmed(
    client, cs, rex, chip, dog
):
    update_identifier(
        actor=cs, identifier_id=chip.pk, expected_revision=1, reason="Off", is_active=False
    )
    other = create_animal(
        actor=cs, client_id=rex.client_id, species=dog, identifiers=[("microchip", CHIP)]
    )
    client.force_login(cs)
    url = reverse("animal:identifier-edit", args=[rex.pk, chip.pk])
    data = {"is_active": "on", "expected_revision": 2, "reason": "Both carry it"}
    first = client.post(url, data)
    body = html.unescape(first.content.decode())
    assert first.status_code == 200 and other.number in body and "save anyway" in body
    chip.refresh_from_db()
    assert not chip.is_active
    second = client.post(
        url, {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"}
    )
    assert second.status_code == 302
    chip.refresh_from_db()
    assert chip.is_active


def test_reactivating_an_animal_with_a_duplicate_identifier_is_offered_and_saved_when_confirmed(
    client, cs, rex, chip, dog
):
    update_animal(actor=cs, animal_id=rex.pk, expected_revision=1, reason="Gone", is_active=False)
    other = create_animal(
        actor=cs, client_id=rex.client_id, species=dog, identifiers=[("microchip", CHIP)]
    )
    rex.refresh_from_db()
    client.force_login(cs)
    url = reverse("animal:edit", args=[rex.pk])
    data = edit_data(rex, is_active="on", reason="Back")
    first = client.post(url, data)
    assert first.status_code == 200 and other.number in html.unescape(first.content.decode())
    rex.refresh_from_db()
    assert not rex.is_active
    second = client.post(
        url, {**data, "confirm_duplicates_offered": offered(first), "confirm_duplicates": "on"}
    )
    assert second.status_code == 302
    rex.refresh_from_db()
    assert rex.is_active


# --- Changing an animal -------------------------------------------------------------------------


def test_the_edit_form_shows_the_current_details_without_the_organization_or_identifiers(
    client, cs, rex
):
    client.force_login(cs)
    response = client.get(reverse("animal:edit", args=[rex.pk]))
    form = response.context["form"]
    assert not {"client", "identifier_scheme", "identifier_value"} & set(form.fields)
    assert form.initial["expected_revision"] == 1 and form.instance == rex
    body = response.content.decode()
    assert 'value="Rex"' in body and rex.number in body and "Example Clinic" in body


def test_a_keeper_changes_an_animal_with_a_reason(client, cs, rex):
    client.force_login(cs)
    response = client.post(
        reverse("animal:edit", args=[rex.pk]),
        edit_data(rex, name="Rexy", sex="male_castrated", reason="Neutered last week"),
        follow=True,
    )
    assert response.redirect_chain[-1][0] == reverse("animal:detail", args=[rex.pk])
    assert "Changes recorded with their reason" in response.content.decode()
    rex.refresh_from_db()
    assert (rex.name, rex.sex, rex.revision) == ("Rexy", "male_castrated", 2)
    event = AuditEvent.objects.get(action="animal.updated")
    assert event.reason == "Neutered last week" and event.actor.username == "cs"


def test_an_edit_without_a_reason_or_a_change_is_refused(client, cs, rex):
    client.force_login(cs)
    url = reverse("animal:edit", args=[rex.pk])
    assert client.post(url, edit_data(rex, name="Rexy", reason="")).status_code == 200
    unchanged = client.post(url, edit_data(rex, reason="Nothing"))
    assert unchanged.status_code == 200
    assert "Change at least one detail" in unchanged.content.decode()
    rex.refresh_from_db()
    assert (rex.name, rex.revision) == ("Rex", 1)


def test_the_edit_form_deactivates_an_animal(client, cs, rex):
    client.force_login(cs)
    data = edit_data(rex, reason="Gone")
    data.pop("is_active")
    assert client.post(reverse("animal:edit", args=[rex.pk]), data).status_code == 302
    rex.refresh_from_db()
    assert not rex.is_active


def test_an_edit_form_drawn_before_another_change_says_it_changed_and_keeps_the_input(
    client, make_user, cs, rex
):
    client.force_login(cs)
    url = reverse("animal:edit", args=[rex.pk])
    drawn = client.get(url)
    assert drawn.context["form"].initial["expected_revision"] == 1
    colleague = make_user("colleague", "technologist")
    update_animal(
        actor=colleague, animal_id=rex.pk, expected_revision=1, reason="Theirs", name="Max"
    )
    stale = client.post(url, edit_data(rex, name="Mine kept", reason="Mine"))
    body = html.unescape(stale.content.decode())
    assert stale.status_code == 200
    assert ANIMAL_CHANGED in body
    assert "Mine kept" in body and "Mine" in body  # what was typed is still in the form
    rex.refresh_from_db()
    assert (rex.name, rex.revision) == ("Max", 2)
    assert AuditEvent.objects.filter(action="animal.updated").count() == 1


def test_a_stale_edit_that_is_otherwise_invalid_also_says_it_changed(client, make_user, cs, rex):
    client.force_login(cs)
    update_animal(actor=cs, animal_id=rex.pk, expected_revision=1, reason="Theirs", name="Max")
    stale = client.post(
        reverse("animal:edit", args=[rex.pk]), edit_data(rex, name="Mine", reason="")
    )
    assert stale.status_code == 200 and ANIMAL_CHANGED in stale.content.decode()


# --- Identifiers --------------------------------------------------------------------------------


def test_a_keeper_adds_an_identifier(client, cs, rex):
    client.force_login(cs)
    response = client.post(
        reverse("animal:identifier-add", args=[rex.pk]),
        {"scheme": "ear_tag", "value": " T1 "},
        follow=True,
    )
    assert "Identifier added" in response.content.decode()
    assert rex.identifiers.get(scheme="ear_tag").value == "T1"


@pytest.mark.parametrize(
    "data",
    [
        {"scheme": "ain", "value": "123"},
        {"scheme": "microchip", "value": "12345678"},
        {"scheme": "", "value": "T1"},
        {"scheme": "ear_tag", "value": ""},
        {"scheme": "collar", "value": "T1"},
        {"scheme": "ear_tag", "value": "---"},
    ],
)
def test_a_bad_identifier_is_refused_with_the_form_kept(client, cs, rex, data):
    client.force_login(cs)
    response = client.post(reverse("animal:identifier-add", args=[rex.pk]), data)
    assert response.status_code == 200 and rex.identifiers.count() == 1


def test_an_inactive_animal_shows_that_no_identifier_can_be_added(client, cs, rex):
    update_animal(actor=cs, animal_id=rex.pk, expected_revision=1, reason="Gone", is_active=False)
    client.force_login(cs)
    url = reverse("animal:identifier-add", args=[rex.pk])
    assert client.get(url).context["animal_inactive"] is True
    refused = client.post(url, {"scheme": "ear_tag", "value": "T1"})
    assert refused.status_code == 200 and rex.identifiers.count() == 1
    assert "inactive" in refused.content.decode()


def test_a_keeper_deactivates_and_reactivates_an_identifier(client, cs, rex, chip):
    client.force_login(cs)
    url = reverse("animal:identifier-edit", args=[rex.pk, chip.pk])
    page = client.get(url)
    assert page.context["form"].initial == {"is_active": True, "expected_revision": 1}
    off = client.post(url, {"expected_revision": 1, "reason": "Written wrongly"})
    assert off.status_code == 302
    chip.refresh_from_db()
    assert not chip.is_active
    on = client.post(
        url, {"is_active": "on", "expected_revision": 2, "reason": "Carried after all"}
    )
    assert on.status_code == 302
    chip.refresh_from_db()
    assert chip.is_active and chip.revision == 3
    history = client.get(url).context["history"]
    assert [event.reason for event in history] == ["Carried after all", "Written wrongly", ""]


def test_an_identifier_change_without_a_reason_or_a_change_is_refused(client, cs, rex, chip):
    client.force_login(cs)
    url = reverse("animal:identifier-edit", args=[rex.pk, chip.pk])
    assert client.post(url, {"expected_revision": 1, "reason": ""}).status_code == 200
    same = client.post(url, {"is_active": "on", "expected_revision": 1, "reason": "Nothing"})
    assert same.status_code == 200 and "Change at least one detail" in same.content.decode()
    chip.refresh_from_db()
    assert chip.is_active and chip.revision == 1


def test_a_stale_identifier_form_says_it_changed(client, cs, rex, chip):
    client.force_login(cs)
    url = reverse("animal:identifier-edit", args=[rex.pk, chip.pk])
    update_identifier(
        actor=cs, identifier_id=chip.pk, expected_revision=1, reason="Theirs", is_active=False
    )
    stale = client.post(url, {"expected_revision": 1, "reason": "Mine"})
    assert stale.status_code == 200 and IDENTIFIER_CHANGED in stale.content.decode()
    stale_invalid = client.post(url, {"expected_revision": 1, "reason": ""})
    assert IDENTIFIER_CHANGED in stale_invalid.content.decode()
    chip.refresh_from_db()
    assert not chip.is_active and chip.revision == 2


def test_the_identifier_page_names_the_value_and_cannot_change_it(client, cs, rex, chip):
    client.force_login(cs)
    response = client.get(reverse("animal:identifier-edit", args=[rex.pk, chip.pk]))
    assert set(response.context["form"].fields) == {
        "is_active",
        "expected_revision",
        "reason",
    }
    assert CHIP_SPACED in response.content.decode()


def test_a_retired_species_and_breed_stay_chosen_on_the_edit_form_but_not_offered_for_new(
    client, cs, rex, dog, beagle
):
    """A species or breed retired after an animal was recorded stays chosen on its edit form, so
    saving another detail keeps it."""
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    Breed.objects.filter(pk=beagle.pk).update(is_active=False)
    client.force_login(cs)
    url = reverse("animal:edit", args=[rex.pk])
    form = client.get(url).context["form"]
    assert dog in form.fields["species"].queryset
    assert str(beagle.pk) in form.fields["breed"].breeds
    response = client.post(url, edit_data(rex, name="Rexy", reason="Renamed"))
    assert response.status_code == 302
    rex.refresh_from_db()
    assert (rex.name, rex.species, rex.breed) == ("Rexy", dog, beagle)
    new_form = client.get(reverse("animal:create")).context["form"]
    assert dog not in new_form.fields["species"].queryset
