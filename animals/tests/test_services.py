"""Changes to species and breeds: who may make them, what they record, and what is refused."""

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction

from animals.models import Breed, Species
from animals.services import (
    BREED_CHANGED,
    SPECIES_CHANGED,
    SPECIES_RETIRED,
    add_breed,
    create_species,
    update_breed,
    update_species,
)
from core.constraints import save_unique
from core.models import AuditEvent

from .conftest import KEEPERS, NOT_KEEPERS

pytestmark = pytest.mark.django_db


def new_species(actor, **extra):
    data = {"code": "bison", "common_name": "Bison", "group": "bovine", **extra}
    return create_species(actor=actor, **data)


@pytest.mark.parametrize("role", KEEPERS)
def test_keepers_create_and_change_species_and_breeds(make_user, role):
    actor = make_user(f"actor-{role}", role)
    species = new_species(actor, scientific_name=" Bison bison ")
    assert (species.code, species.scientific_name) == ("BISON", "Bison bison")
    breed = add_breed(actor=actor, species_id=species.pk, name=" Plains ", code="pl")
    assert (breed.name, breed.code) == ("Plains", "PL")
    update_species(
        actor=actor,
        species_id=species.pk,
        expected_revision=1,
        reason="Rename",
        common_name="Bison (American)",
    )
    update_breed(
        actor=actor, breed_id=breed.pk, expected_revision=1, reason="Retire", is_active=False
    )
    assert Species.objects.get().common_name == "Bison (American)"
    assert not Breed.objects.get().is_active
    events = {event.action: event for event in AuditEvent.objects.all()}
    assert set(events) == {"species.created", "breed.created", "species.updated", "breed.updated"}
    assert all(event.actor == actor for event in events.values())
    assert events["species.updated"].reason == "Rename"
    assert events["species.updated"].before["common_name"] == "Bison"
    assert events["species.updated"].after["common_name"] == "Bison (American)"
    assert events["breed.updated"].after["is_active"] is False


def test_every_service_refuses_accounts_that_do_not_keep_species(make_user, dog, beagle, clinic):
    refused = [make_user(f"actor-{role}", role) for role in NOT_KEEPERS]
    refused += [
        make_user("owner", is_staff=True, is_superuser=True),  # no lab role: no access
        make_user("portal", client=clinic),
        AnonymousUser(),
    ]
    former = make_user("former", "supervisor")
    former.is_active = False
    former.save()
    refused.append(former)
    for actor in refused:
        calls = [
            lambda actor=actor: new_species(actor),
            lambda actor=actor: update_species(
                actor=actor, species_id=dog.pk, expected_revision=1, reason="x", common_name="No"
            ),
            lambda actor=actor: add_breed(actor=actor, species_id=dog.pk, name="Refused"),
            lambda actor=actor: update_breed(
                actor=actor, breed_id=beagle.pk, expected_revision=1, reason="x", name="No"
            ),
        ]
        for call in calls:
            with pytest.raises(PermissionDenied):
                call()
    dog.refresh_from_db()
    beagle.refresh_from_db()
    assert (dog.common_name, dog.revision, beagle.name, beagle.revision) == ("Dog", 1, "Beagle", 1)
    assert Species.objects.count() == 1 and Breed.objects.count() == 1
    assert not AuditEvent.objects.exists()


def test_a_role_removed_before_the_change_is_held_refuses_it(make_user, dog):
    """The role is checked again on the account as the change holds it, not as the caller read
    it: a supervisor whose role was taken away after the page was drawn is refused."""
    actor = make_user("leaving", "supervisor")
    actor.groups.clear()  # the instance the caller holds still has its cached groups unread
    with pytest.raises(PermissionDenied):
        update_species(
            actor=actor, species_id=dog.pk, expected_revision=1, reason="x", group="other"
        )
    assert not AuditEvent.objects.exists()


def test_a_stale_revision_is_refused(keeper, dog, beagle):
    with pytest.raises(ValidationError, match=SPECIES_CHANGED):
        update_species(
            actor=keeper, species_id=dog.pk, expected_revision=2, reason="x", group="other"
        )
    with pytest.raises(ValidationError, match=BREED_CHANGED):
        update_breed(actor=keeper, breed_id=beagle.pk, expected_revision=0, reason="x", name="Pug")
    assert not AuditEvent.objects.exists()


def test_a_reason_is_required_and_a_save_that_changes_nothing_is_refused(keeper, dog, beagle):
    with pytest.raises(ValidationError) as missing:
        update_species(
            actor=keeper, species_id=dog.pk, expected_revision=1, reason=" ", group="other"
        )
    assert missing.value.message_dict == {"reason": ["A reason is required."]}
    with pytest.raises(ValidationError, match="Change at least one detail"):
        update_species(
            actor=keeper, species_id=dog.pk, expected_revision=1, reason="x", common_name=" Dog "
        )
    with pytest.raises(ValidationError, match="Change at least one detail"):
        update_breed(
            actor=keeper, breed_id=beagle.pk, expected_revision=1, reason="x", name="Beagle"
        )
    assert not AuditEvent.objects.exists()


def test_a_species_code_never_changes(keeper, dog):
    with pytest.raises(ValidationError) as refused:
        update_species(
            actor=keeper,
            species_id=dog.pk,
            expected_revision=1,
            reason="x",
            code="CANINE",
            group="other",
        )
    assert refused.value.message_dict == {"code": ["A code never changes once saved."]}
    # The same code, typed in lower case, is no change of code.
    update_species(
        actor=keeper, species_id=dog.pk, expected_revision=1, reason="x", code="dog", group="other"
    )
    dog.refresh_from_db()
    assert (dog.code, dog.group) == ("DOG", "other")


def test_the_database_refuses_a_changed_species_code_breed_code_or_breed_species(
    dog, chicken, beagle
):
    for change in (
        lambda: Species.objects.filter(pk=dog.pk).update(code="CANINE"),
        lambda: Breed.objects.filter(pk=beagle.pk).update(species=chicken),
    ):
        with pytest.raises(IntegrityError, match="never changes|stays with"), transaction.atomic():
            change()
    Breed.objects.filter(pk=beagle.pk).update(code="BEA")  # an empty code may be given once
    with pytest.raises(IntegrityError, match="never changes"), transaction.atomic():
        Breed.objects.filter(pk=beagle.pk).update(code="BGL")
    with pytest.raises(IntegrityError, match="never changes"), transaction.atomic():
        Breed.objects.filter(pk=beagle.pk).update(code="")
    with connection.cursor() as cursor:
        cursor.execute("SELECT code FROM animals_species WHERE id = %s", [dog.pk])
        assert cursor.fetchone() == ("DOG",)


def test_codes_and_names_are_unique_as_the_constraints_say(keeper, dog, beagle):
    with pytest.raises(ValidationError, match="Another species already uses this code."):
        new_species(keeper, code="dog", common_name="Hound")
    with pytest.raises(ValidationError, match="Another active species already has this common"):
        new_species(keeper, code="K9", common_name="DOG")
    with pytest.raises(ValidationError, match="This species already has a breed of this name."):
        add_breed(actor=keeper, species_id=dog.pk, name="BEAGLE")
    add_breed(actor=keeper, species_id=dog.pk, name="Pug", code="pg")
    with pytest.raises(
        ValidationError, match="Another breed of this species already uses this code."
    ):
        add_breed(actor=keeper, species_id=dog.pk, name="Pointer", code="PG")
    cat = new_species(keeper, code="CAT", common_name="Cat", group="feline")
    add_breed(actor=keeper, species_id=cat.pk, name="Beagle", code="PG")  # another species may


def test_a_retired_species_name_may_be_reused_but_not_reactivated_alongside(keeper, dog):
    update_species(
        actor=keeper, species_id=dog.pk, expected_revision=1, reason="Merged", is_active=False
    )
    hound = new_species(keeper, code="HOUND", common_name="Dog", group="canine")
    assert hound.is_active
    with pytest.raises(ValidationError, match="Another active species already has this common"):
        update_species(
            actor=keeper, species_id=dog.pk, expected_revision=2, reason="Back", is_active=True
        )


def test_a_retired_species_takes_no_new_or_reactivated_breed_but_breeds_can_be_corrected(
    keeper, dog, beagle
):
    update_breed(
        actor=keeper, breed_id=beagle.pk, expected_revision=1, reason="Retire", is_active=False
    )
    update_species(
        actor=keeper, species_id=dog.pk, expected_revision=1, reason="Retire", is_active=False
    )
    with pytest.raises(ValidationError, match=SPECIES_RETIRED):
        add_breed(actor=keeper, species_id=dog.pk, name="Pug")
    with pytest.raises(ValidationError, match=SPECIES_RETIRED):
        update_breed(
            actor=keeper, breed_id=beagle.pk, expected_revision=2, reason="Back", is_active=True
        )
    update_breed(
        actor=keeper, breed_id=beagle.pk, expected_revision=2, reason="Spelling", name="Beagel"
    )
    beagle.refresh_from_db()
    assert (beagle.name, beagle.is_active, beagle.revision) == ("Beagel", False, 3)
    update_species(
        actor=keeper, species_id=dog.pk, expected_revision=2, reason="Back", is_active=True
    )
    update_breed(
        actor=keeper, breed_id=beagle.pk, expected_revision=3, reason="Back", is_active=True
    )


def test_a_breed_code_can_be_given_once_and_never_changes(keeper, beagle):
    update_breed(actor=keeper, breed_id=beagle.pk, expected_revision=1, reason="Code", code="bea")
    beagle.refresh_from_db()
    assert beagle.code == "BEA"
    for code in ("BGL", ""):
        with pytest.raises(ValidationError) as refused:
            update_breed(
                actor=keeper, breed_id=beagle.pk, expected_revision=2, reason="x", code=code
            )
        assert refused.value.message_dict == {"code": ["A code never changes once saved."]}


def test_save_unique_turns_a_constraint_taken_meanwhile_into_its_message(dog):
    """Another change took the value after this change's checks: refused with the constraint's
    message, inside a savepoint, so the caller's transaction goes on."""
    twin = Species(code="DOG", common_name="Hound", group="canine")
    with pytest.raises(ValidationError) as code:
        save_unique(twin)
    assert code.value.message_dict == {"code": ["Another species already uses this code."]}
    named = Species(code="K9", common_name="dog", group="canine")
    with pytest.raises(ValidationError, match="Another active species already has this common"):
        save_unique(named)
    assert Species.objects.count() == 1


def test_a_supervisor_role_given_through_the_admin_role_counts(make_user):
    actor = make_user("lead", "admin")
    assert new_species(actor).code == "BISON"
    other = make_user("other")
    other.groups.add(Group.objects.get_or_create(name="technologist")[0])
    with pytest.raises(PermissionDenied):
        new_species(other, code="YAK", common_name="Yak")


def test_the_database_refuses_deleting_a_species_or_a_breed(dog, chicken, beagle):
    """Retired, never deleted: an id and the history recorded under it keep naming one record."""
    for delete in (
        lambda: Breed.objects.filter(pk=beagle.pk).delete(),
        lambda: Species.objects.filter(pk=chicken.pk).delete(),  # one with no breeds
    ):
        with pytest.raises(IntegrityError, match="retired, never deleted"), transaction.atomic():
            delete()
    with pytest.raises(IntegrityError, match="retired, never deleted"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM animals_species WHERE id = %s", [chicken.pk])
    assert Species.objects.count() == 2 and Breed.objects.count() == 1


def test_a_refused_account_is_refused_before_its_reason_is_read(make_user, dog, beagle):
    """The role comes first, as in clients.services: a blank reason from an account that may not
    keep species is a refusal, not a request for a reason."""
    reader = make_user("reader", "technologist")
    for actor in (reader, AnonymousUser()):
        with pytest.raises(PermissionDenied):
            update_species(
                actor=actor, species_id=dog.pk, expected_revision=1, reason="", group="other"
            )
        with pytest.raises(PermissionDenied):
            update_breed(
                actor=actor, breed_id=beagle.pk, expected_revision=1, reason="", name="Pug"
            )


def test_save_unique_names_only_the_field_whose_constraint_was_taken(dog):
    """A field's own unique constraint, by its exact name; any other constraint is re-raised."""
    from types import SimpleNamespace
    from unittest import mock

    def failing(name):
        cause = Exception("taken")
        cause.diag = SimpleNamespace(constraint_name=name)
        error = IntegrityError("taken")
        error.__cause__ = cause
        return mock.patch.object(Species, "save", side_effect=error)

    twin = Species(code="X", common_name="X", group="other")
    for name in ("animals_species_code_key", "animals_species_code_1a2b3c4d_uniq"):
        with failing(name), pytest.raises(ValidationError) as refused:
            save_unique(twin)
        assert refused.value.message_dict == {"code": ["Another species already uses this code."]}
    for name in (
        "animals_species_xcode_key",
        "other_species_code_key",
        "animals_species_code_uniq",
    ):
        with failing(name), pytest.raises(IntegrityError):
            save_unique(twin)
