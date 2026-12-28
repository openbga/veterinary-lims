"""The Animals panel of a client organization's page: its own animals, the count, the link to
the full list, and who is offered the Add animal button."""

import html

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from animals.models import Animal, AnimalIdentifier, Breed, Species
from clients.models import Client
from clients.views import ANIMALS_SHOWN

from .conftest import READERS

pytestmark = pytest.mark.django_db

KEEPERS = ("admin", "supervisor", "client_services", "technologist")
NOT_KEEPERS = ("pathologist", "billing")


@pytest.fixture
def dog(db):
    return Species.objects.create(code="DOG", common_name="Dog", group="canine")


@pytest.fixture
def beagle(dog):
    return Breed.objects.create(species=dog, name="Beagle")


@pytest.fixture
def staff(make_user):
    return make_user("panel-staff", "client_services")


def animals_for(client, species, count, *, start=1, **details):
    """`count` animals of `client`, numbered from `start`, named Example <n>."""
    return [
        Animal.objects.create(
            number=f"AN-{number:06d}",
            client=client,
            species=species,
            name=f"Example {number}",
            **details,
        )
        for number in range(start, start + count)
    ]


def detail(client_org):
    return reverse("clients:client-detail", args=[client_org.pk])


def open_page(client, user, client_org):
    client.force_login(user)
    response = client.get(detail(client_org))
    assert response.status_code == 200
    return response, html.unescape(response.content.decode())


def all_link(client_org):
    return f'href="{reverse("animal:list")}?client={client_org.pk}"'


def add_link(client_org):
    return f'href="{reverse("animal:create")}?client={client_org.pk}"'


def test_the_page_lists_its_own_animals_and_not_another_organizations(
    client, staff, clinic, dairy, dog, beagle
):
    mine = animals_for(clinic, dog, 2, breed=beagle, sex="male")
    theirs = animals_for(dairy, dog, 1, start=3)
    response, body = open_page(client, staff, clinic)
    assert [animal.number for animal in response.context["animals"]] == ["AN-000001", "AN-000002"]
    for animal in mine:
        assert animal.number in body and f"Example {animal.number[-1]}" in body
        assert f'href="{reverse("animal:detail", args=[animal.pk])}"' in body
    assert theirs[0].number not in body and "Example 3" not in body
    assert response.context["animal_count"] == 2
    other_response, other_body = open_page(client, staff, dairy)
    assert [a.number for a in other_response.context["animals"]] == ["AN-000003"]
    assert "AN-000001" not in other_body and "AN-000002" not in other_body


def test_a_row_shows_the_name_species_breed_sex_and_active_identifiers(
    client, staff, clinic, dog, beagle
):
    animal = Animal.objects.create(
        number="AN-000001", client=clinic, species=dog, breed=beagle, name="Rex", sex="male"
    )
    AnimalIdentifier.objects.create(animal=animal, scheme="ain", value="840 003 456 789 012")
    AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="T1")
    AnimalIdentifier.objects.create(
        animal=animal, scheme="tattoo", value="Retired mark", is_active=False
    )
    nameless = Animal.objects.create(
        number="AN-000002", client=clinic, species=dog, breed_text="Beagle cross"
    )
    _response, body = open_page(client, staff, clinic)
    for text in ("AN-000001", "Rex", "Dog", "Beagle", "Male", "840 003 456 789 012", "T1"):
        assert text in body
    assert "AIN" in body and "Ear tag" in body
    assert "Retired mark" not in body  # only the active identifiers
    assert nameless.number in body and "Beagle cross" in body


def test_an_organization_without_animals_says_so(client, staff, clinic, dairy, dog):
    animals_for(dairy, dog, 1)
    response, body = open_page(client, staff, clinic)
    assert response.context["animal_count"] == 0 and list(response.context["animals"]) == []
    assert "No animals" in body
    assert all_link(clinic) not in body


def test_the_count_is_in_the_panel_and_the_contents_list(client, staff, clinic, dog):
    animals_for(clinic, dog, 3)
    response, body = open_page(client, staff, clinic)
    assert ("animals-heading", "Animals (3)") in response.context["toc"]
    assert 'id="animals-heading"' in body


def test_the_count_includes_inactive_animals(client, staff, clinic, dog):
    animals_for(clinic, dog, 2)
    animals_for(clinic, dog, 1, start=3, is_active=False)
    response, body = open_page(client, staff, clinic)
    assert response.context["animal_count"] == 3
    assert ("animals-heading", "Animals (3)") in response.context["toc"]
    assert "Inactive" in body


def test_active_animals_come_first_then_by_name(client, staff, clinic, dog):
    Animal.objects.create(number="AN-000001", client=clinic, species=dog, name="Zed")
    Animal.objects.create(
        number="AN-000002", client=clinic, species=dog, name="Abe", is_active=False
    )
    Animal.objects.create(number="AN-000003", client=clinic, species=dog, name="Mia")
    response, _body = open_page(client, staff, clinic)
    assert [animal.name for animal in response.context["animals"]] == ["Mia", "Zed", "Abe"]


@pytest.mark.parametrize("count", [0, 1, ANIMALS_SHOWN - 1, ANIMALS_SHOWN])
def test_up_to_ten_animals_are_all_shown_without_a_link_to_the_list(
    client, staff, clinic, dog, count
):
    animals_for(clinic, dog, count)
    response, body = open_page(client, staff, clinic)
    assert len(response.context["animals"]) == count == response.context["animal_count"]
    assert all_link(clinic) not in body and "animals of <bdi>Example Clinic" not in body


@pytest.mark.parametrize("count", [ANIMALS_SHOWN + 1, ANIMALS_SHOWN + 5, 25])
def test_more_than_ten_animals_show_ten_and_a_link_to_all_of_them(
    client, staff, clinic, dog, count
):
    animals_for(clinic, dog, count)
    response, body = open_page(client, staff, clinic)
    assert len(response.context["animals"]) == ANIMALS_SHOWN
    assert response.context["animal_count"] == count
    assert f"All {count} animals of <bdi>Example Clinic</bdi>" in body
    assert all_link(clinic) in body
    assert ("animals-heading", f"Animals ({count})") in response.context["toc"]


def test_the_link_to_all_opens_the_list_filtered_to_the_organization(
    client, staff, clinic, dairy, dog
):
    animals_for(clinic, dog, ANIMALS_SHOWN + 2)
    animals_for(dairy, dog, 3, start=100)
    client.force_login(staff)
    listing = client.get(reverse("animal:list"), {"client": clinic.pk, "per_page": 50})
    assert len(listing.context["page_obj"]) == ANIMALS_SHOWN + 2
    assert all(animal.client_id == clinic.pk for animal in listing.context["page_obj"])


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_sees_the_animals_but_only_keepers_the_add_button(
    client, make_user, clinic, dog, role
):
    animals_for(clinic, dog, 2)
    _response, body = open_page(client, make_user(f"reader-{role}", role), clinic)
    assert "AN-000001" in body and "AN-000002" in body
    assert (add_link(clinic) in body) is (role in KEEPERS)


@pytest.mark.parametrize("role", KEEPERS)
def test_the_add_button_presets_the_organization(client, make_user, clinic, role):
    response, body = open_page(client, make_user(f"keeper-{role}", role), clinic)
    assert add_link(clinic) in body and response.context["can_keep_animals"] is True
    follow = client.get(reverse("animal:create"), {"client": clinic.pk})
    assert follow.status_code == 200
    assert follow.context["form"].fields["client"].initial == clinic.pk


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_pathologists_and_billing_are_not_offered_the_button(client, make_user, clinic, role):
    response, body = open_page(client, make_user(f"reader-{role}", role), clinic)
    assert response.context["can_keep_animals"] is False
    assert add_link(clinic) not in body


@pytest.mark.parametrize("role", KEEPERS)
def test_no_one_is_offered_the_button_for_an_inactive_organization(
    client, make_user, clinic, dog, role
):
    animals_for(clinic, dog, 1)
    Client.objects.filter(pk=clinic.pk).update(is_active=False)
    response, body = open_page(client, make_user(f"keeper-{role}", role), clinic)
    assert response.context["can_keep_animals"] is False
    assert add_link(clinic) not in body
    assert "AN-000001" in body  # the animals stay listed


def test_the_panel_is_not_shown_to_a_portal_account_or_a_visitor(client, make_user, clinic, dog):
    animals_for(clinic, dog, 1)
    client.force_login(make_user("portal", client=clinic))
    assert client.get(detail(clinic)).status_code == 403
    client.logout()
    response = client.get(detail(clinic))
    assert response.status_code == 302 and reverse("account_login") in response["Location"]


def test_the_page_keeps_its_query_count_with_many_animals(client, staff, clinic, dog, beagle):
    def add(start, count):
        animals = animals_for(clinic, dog, count, start=start, breed=beagle)
        AnimalIdentifier.objects.bulk_create(
            AnimalIdentifier(animal=animal, scheme=scheme, value=f"{scheme[:2]}{animal.pk}")
            for animal in animals
            for scheme in ("ear_tag", "tattoo")
        )

    client.force_login(staff)
    add(1, 2)
    client.get(detail(clinic))  # warm caches
    with CaptureQueriesContext(connection) as few:
        client.get(detail(clinic))
    few_queries = len(few)  # read now: the next request resets the connection's query log
    add(3, 58)
    with CaptureQueriesContext(connection) as many:
        response = client.get(detail(clinic))
    assert response.context["animal_count"] == 60 and len(response.context["animals"]) == 10
    assert len(many) == few_queries
