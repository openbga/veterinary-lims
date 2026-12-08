"""Authorization of the Animals workspace and the client organization's Animals panel."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from animals.services import add_identifier, create_animal, update_animal, update_identifier
from clients.models import Client, PortalAccess
from core.models import AuditEvent

from .test_animal_views import edit_data, new_data, pages

pytestmark = pytest.mark.django_db


@pytest.fixture
def animal_records(keeper, clinic, dog):
    other_client = Client.objects.create(name="Example Orchard Clinic", account_number="ORCHARD")
    first = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        name="Willow Example",
        identifiers=[("ear_tag", "Willow-Tag")],
    )
    second = create_animal(
        actor=keeper,
        client_id=other_client.pk,
        species=dog,
        name="Hazel Example",
        identifiers=[("ear_tag", "Hazel-Tag")],
    )
    return first, second


def submissions(animal, identifier):
    """The four write payloads each make a valid change for a keeper."""
    return {
        "create": new_data(animal.client, animal.species, name="Clover Example"),
        "edit": edit_data(animal, name="Corrected Example"),
        "identifier-add": {"scheme": "tattoo", "value": "Willow-Tattoo"},
        "identifier-edit": {"expected_revision": identifier.revision, "reason": "Retired tag"},
    }


def animal_state():
    return (
        list(Animal.objects.order_by("pk").values()),
        list(AnimalIdentifier.objects.order_by("pk").values()),
        AnimalNumberCounter.objects.get(key="").last,
        list(AuditEvent.objects.filter(object_type__startswith="animals.").order_by("pk").values()),
    )


@pytest.mark.parametrize(
    ("role", "can_write"),
    [
        ("admin", True),
        ("supervisor", True),
        ("technologist", True),
        ("client_services", True),
        ("pathologist", False),
        ("billing", False),
    ],
)
def test_staff_access_to_all_animal_routes_and_the_client_panel(
    client, make_user, animal_records, role, can_write
):
    animal, other = animal_records
    identifier = animal.identifiers.get()
    actor = make_user(f"review-{role}", role)
    client.force_login(actor)
    before = animal_state()
    writes = submissions(animal, identifier)
    for name, url in pages(animal, identifier).items():
        is_write = name in writes
        get = client.get(url)
        assert get.status_code == (403 if is_write and not can_write else 200), name
        post = client.post(url, writes.get(name, {}))
        expected = (302 if can_write else 403) if is_write else 200
        assert post.status_code == expected, name

    url = reverse("clients:client-detail", args=[other.client_id])
    for panel in (client.get(url), client.post(url, {})):
        assert panel.status_code == 200
        assert panel.context["animals"] == [other]
        assert panel.context["can_keep_animals"] is can_write

    if can_write:
        animal.refresh_from_db()
        identifier.refresh_from_db()
        assert (animal.name, animal.revision) == ("Corrected Example", 2)
        assert (identifier.is_active, identifier.revision) == (False, 2)
        assert animal.identifiers.filter(value="Willow-Tattoo", created_by=actor).exists()
        assert animal.client.animals.filter(name="Clover Example", created_by=actor).exists()
        assert set(AuditEvent.objects.filter(actor=actor).values_list("action", flat=True)) == {
            "animal.created",
            "animal.updated",
            "animal_identifier.added",
            "animal_identifier.updated",
        }
    else:
        assert animal_state() == before


@pytest.fixture
def portal_account(make_user):
    def whole_organization(organization):
        user = make_user("review-portal", client=organization)
        PortalAccess.objects.create(user=user, client=organization, whole_organization=True)
        return user

    return whole_organization


@pytest.mark.parametrize(
    ("audience", "status"),
    [
        ("anonymous", 302),
        ("inactive keeper", 302),
        ("roleless superuser", 403),
        ("roleless account", 403),
        ("same organization portal", 403),
        ("other organization portal", 403),
    ],
)
def test_nonstaff_access_is_refused_on_every_route_and_client_panel(
    client, make_user, portal_account, animal_records, audience, status
):
    animal, other = animal_records
    identifier = animal.identifiers.get()
    if audience == "inactive keeper":
        former_keeper = make_user("review-former", "technologist")
        client.force_login(former_keeper)
        former_keeper.is_active = False
        former_keeper.save(update_fields=["is_active"])
    elif audience == "roleless account":
        client.force_login(make_user("review-unassigned"))
    elif audience == "roleless superuser":
        client.force_login(make_user("review-owner", is_staff=True, is_superuser=True))
    elif audience.endswith("portal"):
        organization = animal.client if audience.startswith("same") else other.client
        client.force_login(portal_account(organization))
        home = client.get(reverse("portal:home"))
        assert home.status_code == 200
        assert home.context["access"].whole_organization
        assert animal.name.encode() not in home.content and other.name.encode() not in home.content

    before = animal_state()
    urls = pages(animal, identifier)
    urls["client-panel"] = reverse("clients:client-detail", args=[animal.client_id])
    urls["other-client-panel"] = reverse("clients:client-detail", args=[other.client_id])
    writes = submissions(animal, identifier)
    for name, url in urls.items():
        for response in (client.get(url), client.post(url, writes.get(name, {}))):
            assert response.status_code == status, name
            if status == 302:
                assert response["Location"].startswith(f"{reverse('account_login')}?next=")
            for private_text in (animal.name, animal.number, identifier.value, other.name):
                assert private_text.encode() not in response.content
    assert animal_state() == before


def test_identifier_route_requires_the_identifier_to_belong_to_its_animal(
    client, keeper, animal_records
):
    animal, other = animal_records
    identifier = animal.identifiers.get()
    client.force_login(keeper)
    before = animal_state()
    url = reverse("animal:identifier-edit", args=[other.pk, identifier.pk])
    assert client.get(url).status_code == 404
    assert client.post(url, submissions(animal, identifier)["identifier-edit"]).status_code == 404
    assert animal_state() == before


@pytest.mark.parametrize(
    "audience", ["anonymous", "roleless account", "other organization portal", "stale keeper"]
)
def test_animal_services_require_a_current_keeper_role(
    animal_records, portal_account, make_user, audience
):
    animal, other = animal_records
    identifier = animal.identifiers.get()
    if audience == "stale keeper":
        actor = make_user("review-stale", "technologist")
        current = type(actor).objects.get(pk=actor.pk)
        current.is_active = False
        current.save(update_fields=["is_active"])
    elif audience == "roleless account":
        actor = make_user("unassigned-service-account")
    elif audience == "other organization portal":
        actor = portal_account(other.client)
    else:
        actor = AnonymousUser()

    before = animal_state()
    with pytest.raises(PermissionDenied):
        create_animal(actor=actor, client_id=animal.client_id, species=animal.species)
    with pytest.raises(PermissionDenied):
        update_animal(
            actor=actor, animal_id=animal.pk, expected_revision=1, reason="Correction", name="Poppy"
        )
    with pytest.raises(PermissionDenied):
        add_identifier(actor=actor, animal_id=animal.pk, scheme="tattoo", value="Willow-Tattoo")
    with pytest.raises(PermissionDenied):
        update_identifier(
            actor=actor,
            identifier_id=identifier.pk,
            expected_revision=1,
            reason="Retired tag",
            is_active=False,
        )
    assert animal_state() == before
