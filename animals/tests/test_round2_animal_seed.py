"""Demonstration commands against a customized setup and an already-used demo."""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.models import User
from accounts.setup import setup_lab
from animals import setup as animal_setup
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Breed, Species
from animals.services import (
    add_breed,
    create_animal,
    update_animal,
    update_breed,
    update_identifier,
    update_species,
)
from clients.models import Client
from core import demo
from core.announcements import announcements_for, save_announcement
from core.management.commands.seed_demo import ACCOUNTS_ANNOUNCEMENT, DEMO_LAB_NAME
from core.models import Announcement, AuditEvent, Lab

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "review-demo-password-1234")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "review-admin-password-1234")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def setup_demo_named_lab():
    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="synthetic_administrator",
        email="review-operator@example.invalid",
        password="Alpine-violet-river-8231",
    )
    return User.objects.get(username="synthetic_administrator")


def test_seed_keeps_local_catalog_when_starter_species_are_renamed_retired_or_missing(monkeypatch):
    # Model a setup from before cattle was on the starter list.
    with monkeypatch.context() as before:
        before.setattr(
            animal_setup,
            "STARTER_SPECIES",
            tuple(row for row in animal_setup.STARTER_SPECIES if row["code"] != "CATTLE"),
        )
        admin = setup_demo_named_lab()
    cat = Species.objects.get(code="CAT")
    update_species(
        actor=admin,
        species_id=cat.pk,
        expected_revision=cat.revision,
        reason="Local species wording",
        common_name="Domestic cat",
    )
    dog = Species.objects.get(code="DOG")
    update_species(
        actor=admin,
        species_id=dog.pk,
        expected_revision=dog.revision,
        reason="Canine samples no longer received",
        is_active=False,
    )
    shorthair = add_breed(actor=admin, species_id=cat.pk, name="Domestic Shorthair")
    goat = Species.objects.get(code="GOAT")
    nubian = add_breed(actor=admin, species_id=goat.pk, name="Nubian")
    update_breed(
        actor=admin,
        breed_id=nubian.pk,
        expected_revision=nubian.revision,
        reason="Local breed retired",
        is_active=False,
    )
    species_before = list(Species.objects.order_by("pk").values())
    breeds_before = list(Breed.objects.order_by("pk").values())

    call_command("seed_demo", verbosity=0)

    assert list(Species.objects.order_by("pk").values()) == species_before
    assert list(Breed.objects.order_by("pk").values()) == breeds_before
    assert set(Animal.objects.values_list("name", flat=True)) == {
        "Pepper",
        "Comet",
        "Clover",
        "Maple",
    }
    assert not AnimalIdentifier.objects.filter(value="Calf 42").exists()
    pepper = Animal.objects.get(name="Pepper")
    assert (pepper.species_id, pepper.breed_id, pepper.breed_text) == (cat.pk, shorthair.pk, "")
    clover = Animal.objects.get(name="Clover")
    assert (clover.species_id, clover.breed_id, clover.breed_text) == (goat.pk, None, "Nubian")
    lab = Lab.objects.get()
    assert not demo.is_sealed(lab)
    assert not AuditEvent.objects.filter(action=demo.SEAL_ACTION).exists()

    animals = list(Animal.objects.order_by("pk").values())
    identifiers = list(AnimalIdentifier.objects.order_by("pk").values())
    audit_count = AuditEvent.objects.count()
    call_command("seed_demo", verbosity=0)
    with pytest.raises(CommandError, match="not created by the demonstration seed"):
        call_command("seed_demo", announce_accounts=True, verbosity=0)
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        call_command("reset_demo", interactive=False, verbosity=0)
    assert not Announcement.objects.exists()
    assert list(Species.objects.order_by("pk").values()) == species_before
    assert list(Breed.objects.order_by("pk").values()) == breeds_before
    assert list(Animal.objects.order_by("pk").values()) == animals
    assert list(AnimalIdentifier.objects.order_by("pk").values()) == identifiers
    assert AuditEvent.objects.count() == audit_count


def test_seed_does_not_add_an_example_animal_to_a_client_that_reuses_a_demo_code():
    setup_demo_named_lab()
    client = Client.objects.create(name="Local synthetic clinic", account_number="EXVVG")

    call_command("seed_demo", verbosity=0)

    assert Client.objects.get() == client
    assert not Animal.objects.exists()
    assert not AuditEvent.objects.filter(action="animal.created").exists()


def test_seed_skips_an_example_animal_whose_sex_is_disabled_for_the_species():
    admin = setup_demo_named_lab()
    dog = Species.objects.get(code="DOG")
    dog = update_species(
        actor=admin,
        species_id=dog.pk,
        expected_revision=dog.revision,
        reason="Laboratory records sex without neuter status for dogs",
        neutered_sex_values=False,
    )

    call_command("seed_demo", verbosity=0)

    assert list(Animal.objects.filter(species=dog).values_list("name", "sex")) == [
        ("Juniper", "female")
    ]
    assert Animal.objects.filter(name="Pepper", sex="male_castrated").exists()
    assert not AnimalIdentifier.objects.filter(value="985 112 004 217 336").exists()
    dog.refresh_from_db()
    assert not dog.neutered_sex_values and dog.revision == 2


def test_rerunning_the_seed_keeps_animal_edits_and_reset_restores_the_example_records():
    call_command("seed_demo", verbosity=0)
    lab = Lab.objects.get()
    seal = AuditEvent.objects.get(action=demo.SEAL_ACTION)
    assert demo.is_sealed(lab)
    keeper = User.objects.get(username="demo_client_services")
    biscuit = Animal.objects.get(name="Biscuit")
    chip = biscuit.identifiers.get(is_active=True)
    last_number = AnimalNumberCounter.objects.get().last
    update_animal(
        actor=keeper,
        animal_id=biscuit.pk,
        expected_revision=biscuit.revision,
        reason="Visitor renamed the animal",
        name="Visitor's Biscuit",
    )
    update_identifier(
        actor=keeper,
        identifier_id=chip.pk,
        expected_revision=chip.revision,
        reason="Visitor retired the microchip",
        is_active=False,
    )
    added = create_animal(
        actor=keeper, client_id=biscuit.client_id, species=biscuit.species, name="Visitor's animal"
    )

    call_command("seed_demo", verbosity=0)

    changed = Animal.objects.get(pk=biscuit.pk)
    assert (changed.name, changed.revision) == ("Visitor's Biscuit", biscuit.revision + 1)
    changed_chip = AnimalIdentifier.objects.get(pk=chip.pk)
    assert (changed_chip.is_active, changed_chip.revision) == (False, chip.revision + 1)
    assert Animal.objects.filter(pk=added.pk).exists()
    assert AnimalNumberCounter.objects.get().last == last_number + 1
    assert AuditEvent.objects.get(action=demo.SEAL_ACTION).pk == seal.pk

    call_command("reset_demo", interactive=False, verbosity=0)

    restored = Animal.objects.get(number=biscuit.number)
    assert (restored.name, restored.revision) == ("Biscuit", biscuit.revision)
    assert set(restored.identifiers.values_list("value", "is_active")) == {
        (chip.value, True),
        ("985 112 004 217 336", False),
    }
    assert not Animal.objects.filter(number=added.number).exists()
    assert not AuditEvent.objects.filter(reason__startswith="Visitor").exists()
    assert AnimalNumberCounter.objects.get().last == last_number
    assert demo.is_sealed(Lab.objects.get())
    assert AuditEvent.objects.filter(action=demo.SEAL_ACTION).count() == 1


def test_seed_keeps_an_administrators_prior_notice_and_reset_posts_the_current_notice():
    call_command("seed_demo", announce_accounts=True, verbosity=0)
    admin = User.objects.get(username="demo_admin")
    notice = Announcement.objects.get(title=ACCOUNTS_ANNOUNCEMENT)
    notice.body = "The laboratory replaced the original account descriptions."
    notice.show_to_staff = True
    _, changed = save_announcement(actor=admin, instance=notice)
    assert changed
    prior = list(Announcement.objects.values())

    call_command("seed_demo", announce_accounts=True, verbosity=0)

    assert list(Announcement.objects.values()) == prior
    assert AuditEvent.objects.filter(action="announcement.posted").count() == 1
    assert AuditEvent.objects.filter(action="announcement.changed").count() == 1

    call_command("reset_demo", interactive=False, announce_accounts=True, verbosity=0)

    notice = Announcement.objects.get(title=ACCOUNTS_ANNOUNCEMENT)
    assert list(announcements_for(AnonymousUser())) == [notice]
    assert not notice.show_to_staff and not notice.show_to_clients
    assert any(
        line.startswith("**demo_technologist**: technologist: animals;")
        for line in notice.body.splitlines()
    )
    assert not AuditEvent.objects.filter(action="announcement.changed").exists()
    assert AuditEvent.objects.get(action="announcement.posted").actor.username == "demo_admin"
