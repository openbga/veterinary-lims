"""The Species pages: who reads them, who changes species and breeds, and what each page shows."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import strip_tags

from animals.models import Breed, Species
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS, READERS

pytestmark = pytest.mark.django_db


def urls(species, breed):
    return {
        "list": reverse("animals:species-list"),
        "create": reverse("animals:species-create"),
        "detail": reverse("animals:species-detail", args=[species.pk]),
        "edit": reverse("animals:species-edit", args=[species.pk]),
        "breed-create": reverse("animals:breed-create", args=[species.pk]),
        "breed-edit": reverse("animals:breed-edit", args=[species.pk, breed.pk]),
    }


CHANGE_PAGES = ("create", "edit", "breed-create", "breed-edit")


def species_data(species, **changes):
    return {
        "common_name": species.common_name,
        "scientific_name": species.scientific_name,
        "group": species.group,
        "neutered_sex_values": "on" if species.neutered_sex_values else "",
        "is_active": "on" if species.is_active else "",
        "expected_revision": species.revision,
        "reason": "Correction",
        **changes,
    }


@pytest.mark.parametrize("role", READERS)
def test_every_staff_role_reads_the_list_and_the_species_page(client, make_user, beagle, role):
    client.force_login(make_user(f"reader-{role}", role))
    listing = client.get(reverse("animals:species-list"))
    assert listing.status_code == 200
    assert "Dog" in listing.content.decode()
    detail = client.get(reverse("animals:species-detail", args=[beagle.species.pk]))
    body = detail.content.decode()
    assert detail.status_code == 200
    assert "Beagle" in body and "Canis lupus familiaris" in body
    assert "Male, Female, Castrated male, Spayed female, Unknown" in body
    keeps = role in KEEPERS
    # The controls are links to the forms (their labels also appear in the page's help).
    create_url = reverse("animals:species-create")
    assert (f'href="{create_url}"' in listing.content.decode()) is keeps
    for name, args in (
        ("animals:species-edit", [beagle.species.pk]),
        ("animals:breed-create", [beagle.species.pk]),
        ("animals:breed-edit", [beagle.species.pk, beagle.pk]),
    ):
        assert (f'href="{reverse(name, args=args)}"' in body) is keeps, name


def test_portal_accounts_visitors_and_accounts_without_a_role_are_refused(
    client, make_user, beagle, clinic
):
    page = urls(beagle.species, beagle)
    portal = make_user("portal", client=clinic)
    owner = make_user("owner", is_staff=True, is_superuser=True)  # no lab role
    for account in (portal, owner):
        client.force_login(account)
        for name, url in page.items():
            assert client.get(url).status_code == 403, name
        for name in CHANGE_PAGES:
            assert client.post(page[name], {"common_name": "Refused"}).status_code == 403, name
    client.logout()
    for url in page.values():
        response = client.get(url)
        assert response.status_code == 302 and reverse("account_login") in response["Location"]
        assert client.post(url, {}).status_code == 302
    assert Species.objects.count() == 1 and Breed.objects.count() == 1
    assert not AuditEvent.objects.exists()


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_roles_that_do_not_keep_species_cannot_open_or_submit_a_change(
    client, make_user, beagle, role
):
    client.force_login(make_user(f"reader-{role}", role))
    page = urls(beagle.species, beagle)
    for name in CHANGE_PAGES:
        assert client.get(page[name]).status_code == 403, name
        posted = species_data(beagle.species, common_name="Refused", name="Refused", code="REF")
        assert client.post(page[name], posted).status_code == 403, name
    beagle.refresh_from_db()
    assert beagle.species.common_name == "Dog" and beagle.name == "Beagle"
    assert Species.objects.count() == 1 and not AuditEvent.objects.exists()


def test_unknown_records_and_a_breed_of_another_species_are_not_found(
    client, keeper, beagle, chicken
):
    client.force_login(keeper)
    assert client.get(reverse("animals:species-detail", args=[999999])).status_code == 404
    assert client.get(reverse("animals:species-edit", args=[999999])).status_code == 404
    wrong = reverse("animals:breed-edit", args=[chicken.pk, beagle.pk])
    assert client.get(wrong).status_code == 404
    assert client.post(wrong, {"name": "Moved", "reason": "x"}).status_code == 404
    beagle.refresh_from_db()
    assert beagle.species_id != chicken.pk and beagle.name == "Beagle"


def test_a_keeper_creates_a_species_with_its_code_in_capitals(client, keeper):
    client.force_login(keeper)
    response = client.post(
        reverse("animals:species-create"),
        {
            "common_name": " Bison ",
            "code": " bison-1 ",
            "group": "bovine",
            "neutered_sex_values": "on",
        },
    )
    species = Species.objects.get()
    assert response.status_code == 302
    assert response["Location"] == reverse("animals:species-detail", args=[species.pk])
    assert (species.code, species.common_name, species.revision) == ("BISON-1", "Bison", 1)
    event = AuditEvent.objects.get()
    assert (event.action, event.actor, event.after["code"]) == (
        "species.created",
        keeper,
        "BISON-1",
    )


def test_the_new_species_form_refuses_a_taken_code_or_name(client, keeper, dog):
    client.force_login(keeper)
    taken = client.post(
        reverse("animals:species-create"),
        {"common_name": "Hound", "code": "dog", "group": "canine"},
    )
    assert taken.status_code == 200
    assert "Another species already uses this code." in taken.content.decode()
    named = client.post(
        reverse("animals:species-create"),
        {"common_name": "DOG", "code": "K9", "group": "canine"},
    )
    assert "Another active species already has this common name." in named.content.decode()
    bad = client.post(
        reverse("animals:species-create"),
        {"common_name": "Bird", "code": "bad code!", "group": "avian"},
    )
    assert "Use capital letters, digits, hyphens and underscores" in bad.content.decode()
    assert Species.objects.count() == 1 and not AuditEvent.objects.exists()


def test_the_edit_form_has_no_code_field_and_keeps_the_code(client, keeper, dog):
    client.force_login(keeper)
    page = client.get(reverse("animals:species-edit", args=[dog.pk]))
    assert "code" not in page.context["form"].fields
    assert 'name="code"' not in page.content.decode() and "DOG" in page.content.decode()
    client.post(
        reverse("animals:species-edit", args=[dog.pk]),
        species_data(dog, code="CANINE", common_name="Domestic dog"),
    )
    dog.refresh_from_db()
    assert (dog.code, dog.common_name, dog.revision) == ("DOG", "Domestic dog", 2)
    event = AuditEvent.objects.get(action="species.updated")
    assert event.reason == "Correction" and event.before["common_name"] == "Dog"


def test_a_species_edit_drawn_before_another_change_is_refused_and_keeps_the_input(
    client, keeper, dog
):
    client.force_login(keeper)
    stale = species_data(dog, common_name="Domestic dog")
    Species.objects.filter(pk=dog.pk).update(revision=2, scientific_name="Canis familiaris")
    response = client.post(reverse("animals:species-edit", args=[dog.pk]), stale)
    body = response.content.decode()
    assert response.status_code == 200
    assert "This species changed. Reload and review the current record." in body
    assert 'value="Domestic dog"' in body
    dog.refresh_from_db()
    assert dog.common_name == "Dog" and not AuditEvent.objects.exists()


def test_a_stale_edit_refused_by_the_form_itself_says_the_species_changed(client, keeper, dog):
    """A page drawn before another change, whose own checks fail (the reason left out), says
    that the species changed first."""
    client.force_login(keeper)
    stale = species_data(dog, common_name="Domestic dog", reason="")
    Species.objects.filter(pk=dog.pk).update(revision=2)
    body = client.post(reverse("animals:species-edit", args=[dog.pk]), stale).content.decode()
    assert "This species changed. Reload and review the current record." in body


def test_retiring_a_species_shows_it_retired_and_hides_adding_breeds(client, keeper, beagle):
    dog = beagle.species
    client.force_login(keeper)
    client.post(
        reverse("animals:species-edit", args=[dog.pk]),
        species_data(dog, is_active="", reason="No longer received"),
    )
    dog.refresh_from_db()
    assert not dog.is_active
    body = client.get(reverse("animals:species-detail", args=[dog.pk])).content.decode()
    assert "This species is retired." in body and "Retired" in body
    assert reverse("animals:breed-create", args=[dog.pk]) not in body
    assert "Reactivate the species to add breeds." in body
    refused = client.post(reverse("animals:breed-create", args=[dog.pk]), {"name": "Pug"})
    assert refused.status_code == 200
    assert "This species is retired." in refused.content.decode()
    assert not Breed.objects.filter(name="Pug").exists()


def test_a_keeper_adds_and_changes_a_breed_with_history(client, keeper, dog):
    client.force_login(keeper)
    added = client.post(
        reverse("animals:breed-create", args=[dog.pk]), {"name": " Labrador Retriever ", "code": ""}
    )
    assert added.status_code == 302
    breed = Breed.objects.get()
    assert (breed.name, breed.code, breed.species) == ("Labrador Retriever", "", dog)
    edit_url = reverse("animals:breed-edit", args=[dog.pk, breed.pk])
    client.post(
        edit_url,
        {
            "name": "Labrador Retriever",
            "code": "lab",
            "is_active": "on",
            "expected_revision": 1,
            "reason": "Code from the submission form",
        },
    )
    breed.refresh_from_db()
    assert (breed.code, breed.revision) == ("LAB", 2)
    page = client.get(edit_url)
    assert page.context["form"].fields["code"].disabled
    # A disabled field is not read from the post: the code stays.
    client.post(
        edit_url,
        {"name": "Labrador Retriever", "code": "LBR", "expected_revision": 2, "reason": "Retired"},
    )
    breed.refresh_from_db()
    assert (breed.code, breed.is_active, breed.revision) == ("LAB", False, 3)
    actions = sorted(AuditEvent.objects.values_list("action", flat=True))
    assert actions == ["breed.created", "breed.updated", "breed.updated"]
    history = client.get(edit_url).content.decode()
    assert "Code from the submission form" in history and "Retired" in history


def test_a_breed_edit_drawn_before_another_change_is_refused(client, keeper, beagle):
    client.force_login(keeper)
    url = reverse("animals:breed-edit", args=[beagle.species.pk, beagle.pk])
    Breed.objects.filter(pk=beagle.pk).update(revision=2)
    response = client.post(
        url, {"name": "Beagle Harrier", "is_active": "on", "expected_revision": 1, "reason": "x"}
    )
    assert "This breed changed. Reload and review the current record." in response.content.decode()
    beagle.refresh_from_db()
    assert beagle.name == "Beagle" and not AuditEvent.objects.exists()


def test_the_list_searches_breeds_and_lists_each_species_once(client, keeper, dog, chicken):
    Breed.objects.create(species=dog, name="Basset Hound")
    Breed.objects.create(species=dog, name="Bloodhound")
    Breed.objects.create(species=dog, name="Old Hound", is_active=False)
    client.force_login(keeper)
    found = client.get(reverse("animals:species-list"), {"q": "hound"})
    rows = list(found.context["page_obj"])
    assert [species.common_name for species in rows] == ["Dog"]
    assert rows[0].active_breeds == 2
    grouped = client.get(reverse("animals:species-list"), {"group": "avian"})
    assert [species.code for species in grouped.context["page_obj"]] == ["CHICKEN"]
    retired = client.get(reverse("animals:species-list"), {"active": "no"})
    assert list(retired.context["page_obj"]) == []


def test_the_list_keeps_its_query_count_with_many_species(client, keeper):
    """The query count does not grow with the rows on the page (active breeds are counted in
    the list's own query)."""

    def make(start, stop):
        for number in range(start, stop):
            species = Species.objects.create(
                code=f"S{number}", common_name=f"Species {number}", group="other"
            )
            Breed.objects.create(species=species, name="Example breed")

    client.force_login(keeper)
    url = reverse("animals:species-list")
    make(0, 3)
    client.get(url, {"per_page": 50})  # the page size is saved on the first view
    with CaptureQueriesContext(connection) as few:
        assert client.get(url, {"per_page": 50}).status_code == 200
    make(3, 60)
    with CaptureQueriesContext(connection) as many:
        response = client.get(url, {"per_page": 50})
    assert len(response.context["page_obj"]) == 50
    assert len(many) == len(few)


def test_the_species_page_history_shows_its_breeds_changes_with_values(client, keeper, dog):
    """A breed has no page of its own (its form's history is hidden in the dialog), so the
    species page lists the breed's changes too, with the values before and after."""
    client.force_login(keeper)
    client.post(reverse("animals:breed-create", args=[dog.pk]), {"name": "Pug"})
    breed = Breed.objects.get()
    client.post(
        reverse("animals:breed-edit", args=[dog.pk, breed.pk]),
        {"name": "Pug", "expected_revision": 1, "reason": "Duplicate of another entry"},
    )
    client.post(
        reverse("animals:species-edit", args=[dog.pk]),
        species_data(dog, group="other_mammal", reason="Filed with other mammals"),
    )
    page = client.get(reverse("animals:species-detail", args=[dog.pk]))
    titles = [strip_tags(entry["title"]) for entry in page.context["history"]]
    assert titles == ["Breed added: Pug", "Breed changed: Pug", "Species changed"]
    body = page.content.decode()
    assert "Duplicate of another entry" in body and "Filed with other mammals" in body
    retired, regrouped = page.context["history"][1], page.context["history"][2]
    assert retired["changes"] == [("Active", "Yes", "No")]
    assert regrouped["changes"] == [("Taxonomic group", "Canine", "Other mammal")]
    cat = Species.objects.create(code="CAT", common_name="Cat", group="feline")
    client.post(reverse("animals:breed-create", args=[cat.pk]), {"name": "Siamese"})
    again = client.get(reverse("animals:species-detail", args=[dog.pk]))
    again_titles = [strip_tags(entry["title"]) for entry in again.context["history"]]
    assert again_titles == titles  # not another's


def test_the_breed_address_with_id_zero_is_not_the_add_form(client, keeper, dog):
    client.force_login(keeper)
    url = reverse("animals:breed-edit", args=[dog.pk, 0])
    assert client.get(url).status_code == 404
    assert client.post(url, {"name": "Pug"}).status_code == 404
    assert not Breed.objects.exists()
