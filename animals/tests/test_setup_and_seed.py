"""setup_lab loads the starter species; the demonstration seed shows species with breeds; forms
offer only active species and breeds."""

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

from accounts.models import User
from accounts.setup import setup_lab
from animals.models import Breed, Species
from animals.selectors import offered_breeds, offered_species
from animals.services import update_species
from animals.starter import STARTER_SPECIES
from core.models import AuditEvent

pytestmark = pytest.mark.django_db
PASSWORD = "a-long-unique-passphrase-93"


def first_run(**extra):
    args = dict(
        lab_name="Example Reference Laboratory",
        username="owner",
        email="owner@example.invalid",
        password=PASSWORD,
    )
    return setup_lab(**{**args, **extra})


def test_setup_loads_the_starter_species_attributed_and_audited():
    result = first_run()
    codes = set(Species.objects.values_list("code", flat=True))
    assert codes == {row["code"] for row in STARTER_SPECIES}
    assert not Breed.objects.exists()  # the product ships no breeds
    events = AuditEvent.objects.filter(action="species.created")
    assert events.count() == len(STARTER_SPECIES)
    assert {event.actor.username for event in events} == {"owner"}
    assert {event.reason for event in events} == {"setup_lab command"}
    assert any(message.startswith("Added 17 starter species") for message in result.messages)
    chicken = Species.objects.get(code="CHICKEN")
    assert not chicken.neutered_sex_values and chicken.group == "avian"


def test_setup_again_changes_no_species_and_recreates_none_retired():
    first_run()
    dog = Species.objects.get(code="DOG")
    owner = User.objects.get(username="owner")  # an administrator does supervisors' work
    update_species(
        actor=owner, species_id=dog.pk, expected_revision=1, reason="Not received", is_active=False
    )
    events = AuditEvent.objects.count()
    result = setup_lab()
    assert not result.changed
    assert AuditEvent.objects.count() == events
    dog.refresh_from_db()
    assert not dog.is_active and Species.objects.filter(code="DOG").count() == 1


def test_setup_adds_only_missing_starters_and_never_one_whose_name_the_lab_keeps(monkeypatch):
    """An installation set up by a release with fewer starters gets the new ones; a starter whose
    common name the laboratory keeps under its own code, active or retired, is not added."""
    import animals.setup

    Species.objects.create(code="DUCKLING", common_name="Duck", group="avian")
    Species.objects.create(code="FRT", common_name="ferret", group="mustelid", is_active=False)
    older = tuple(row for row in STARTER_SPECIES if row["code"] != "RABBIT")
    monkeypatch.setattr(animals.setup, "STARTER_SPECIES", older)
    first_run()
    assert not Species.objects.filter(code__in=["RABBIT", "DUCK", "FERRET"]).exists()
    monkeypatch.setattr(animals.setup, "STARTER_SPECIES", STARTER_SPECIES)
    result = setup_lab(username="owner")
    assert "Added 1 starter species: Rabbit." in result.messages
    assert not Species.objects.filter(code__in=["DUCK", "FERRET"]).exists()
    assert not Species.objects.get(code="FRT").is_active  # setup changed nothing that exists
    assert not setup_lab().changed  # nothing pending: no administrator needed


def test_setup_with_starters_missing_needs_an_administrator_to_attribute_them(monkeypatch):
    import animals.setup

    older = tuple(row for row in STARTER_SPECIES if row["code"] != "FERRET")
    monkeypatch.setattr(animals.setup, "STARTER_SPECIES", older)
    first_run()
    monkeypatch.setattr(animals.setup, "STARTER_SPECIES", STARTER_SPECIES)
    with pytest.raises(ValidationError, match="Name the administrator"):
        setup_lab()
    assert not Species.objects.filter(code="FERRET").exists()


def test_forms_offer_active_species_and_breeds_and_keep_a_retired_current_one(dog, chicken, beagle):
    pug = Breed.objects.create(species=dog, name="Pug", is_active=False)
    Species.objects.filter(pk=chicken.pk).update(is_active=False)
    assert list(offered_species()) == [dog]
    assert list(offered_species(current=chicken)) == [chicken, dog]
    assert list(offered_species(current=chicken.pk)) == [chicken, dog]
    assert list(offered_breeds(dog)) == [beagle]
    assert list(offered_breeds(dog, current=pug)) == [beagle, pug]
    assert list(offered_breeds(chicken, current=pug)) == []  # another species' breed
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    assert list(offered_breeds(dog)) == []
    assert list(offered_breeds(dog, current=beagle)) == [beagle]


def test_the_demonstration_seed_shows_species_with_breeds(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    call_command("seed_demo", verbosity=0)
    assert Species.objects.count() == len(STARTER_SPECIES)
    dog = Species.objects.get(code="DOG")
    assert dog.breeds.filter(is_active=True).count() == 5
    lab = dog.breeds.get(name="Lab")
    assert not lab.is_active
    events = AuditEvent.objects.filter(object_type="animals.breed", object_id=str(lab.pk))
    assert {event.actor.username for event in events} == {"demo_supervisor"}
    assert events.get(action="breed.updated").reason.endswith("duplicate of Labrador Retriever")
    breeds = Breed.objects.count()
    call_command("seed_demo", verbosity=0)  # a second run adds nothing
    assert Breed.objects.count() == breeds
