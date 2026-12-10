"""Round-three neighboring cases for demonstration savepoints and estimated ages."""

from datetime import date
from decimal import Decimal
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

from animals import seed
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Breed, Species
from animals.services import create_animal, update_animal, update_species
from animals.tests.test_round2_animal_seed import setup_demo_named_lab
from core import demo
from core.models import AuditEvent, Lab

AGE_DETAILS = {
    "estimated_age_unit": "days",
    "estimated_age_given_on": date(2025, 5, 1),
}


@pytest.fixture
def setup_lab_for_seed(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    return setup_demo_named_lab()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("disable_neutered_sex", [False, True])
def test_seed_rolls_back_a_refused_animal_and_reports_exact_skip_count(
    monkeypatch, setup_lab_for_seed, disable_neutered_sex
):
    dog = Species.objects.get(code="DOG")
    if disable_neutered_sex:
        update_species(
            actor=setup_lab_for_seed,
            species_id=dog.pk,
            expected_revision=dog.revision,
            reason="The laboratory records sex without neuter status for dogs",
            neutered_sex_values=False,
        )
    species_before = list(Species.objects.order_by("pk").values())
    breeds_before = list(Breed.objects.order_by("pk").values())
    refused_animal_ids = []
    refused_identifier_ids = []

    def refuse_after_creating_comet(**details):
        animal = create_animal(**details)
        if animal.name == "Comet":
            refused_animal_ids.append(str(animal.pk))
            refused_identifier_ids.extend(str(tag.pk) for tag in animal.identifiers.all())
            raise ValidationError({"species": "This laboratory cannot record this example."})
        return animal

    # The service has completed its own transaction. A later validation error must still undo
    # this example's number, animal, both identifiers and all three audit events.
    monkeypatch.setattr(seed, "create_animal", refuse_after_creating_comet)
    # The accessions seed adds an animal of its own. Both it and the external identifiers
    # seed report skipped examples in the same words as the animals seed.
    from core import seeding

    monkeypatch.setattr(
        seeding,
        "SEED_APPS",
        tuple(app for app in seeding.SEED_APPS if app not in ("accessions", "external_ids")),
    )
    stdout = StringIO()
    call_command("seed_demo", stdout=stdout, verbosity=0)

    assert len(refused_animal_ids) == 1 and len(refused_identifier_ids) == 2
    assert not Animal.objects.filter(pk__in=refused_animal_ids).exists()
    assert not AnimalIdentifier.objects.filter(pk__in=refused_identifier_ids).exists()
    assert not AuditEvent.objects.filter(
        object_type="animals.animal", object_id__in=refused_animal_ids
    ).exists()
    assert not AuditEvent.objects.filter(
        object_type="animals.animalidentifier", object_id__in=refused_identifier_ids
    ).exists()
    assert Animal.objects.filter(name="Juniper").exists()
    assert Animal.objects.filter(name="Clover").exists()
    assert Animal.objects.filter(name="Maple").exists()
    count = 2 if disable_neutered_sex else 1
    noun = "animals" if disable_neutered_sex else "animal"
    assert [line for line in stdout.getvalue().splitlines() if "Left out" in line] == [
        f"Left out {count} example {noun} the laboratory's "
        "species, breeds or sex values do not allow."
    ]
    numbers = list(Animal.objects.order_by("number").values_list("number", flat=True))
    assert len(numbers) == 10 - count
    assert numbers == [f"AN-{number:06}" for number in range(1, len(numbers) + 1)]
    assert AnimalNumberCounter.objects.get().last == len(numbers)
    assert list(Species.objects.order_by("pk").values()) == species_before
    assert list(Breed.objects.order_by("pk").values()) == breeds_before
    assert not demo.is_sealed(Lab.objects.get())
    assert not AuditEvent.objects.filter(action=demo.SEAL_ACTION).exists()


@pytest.mark.django_db(transaction=True)
def test_seed_counts_both_calves_when_their_species_is_retired(setup_lab_for_seed):
    cattle = Species.objects.get(code="CATTLE")
    cattle = update_species(
        actor=setup_lab_for_seed,
        species_id=cattle.pk,
        expected_revision=cattle.revision,
        reason="The laboratory no longer receives cattle samples",
        is_active=False,
    )
    stdout = StringIO()
    call_command("seed_demo", stdout=stdout, verbosity=0)

    assert "Left out 4 example animals" in stdout.getvalue()
    assert set(Animal.objects.values_list("name", flat=True)) == {
        "Biscuit",
        "Pepper",
        "Juniper",
        "Comet",
        "Clover",
        "Maple",
    }
    assert not AnimalIdentifier.objects.filter(value="Calf 42").exists()
    cattle.refresh_from_db()
    assert not cattle.is_active and cattle.revision == 2
    assert not demo.is_sealed(Lab.objects.get())


@pytest.mark.django_db(transaction=True)
def test_seed_rolls_back_a_mistyped_chip_when_its_retirement_is_refused(
    monkeypatch, setup_lab_for_seed
):
    def refuse_retirement(**details):
        raise ValidationError({"is_active": "This laboratory cannot retire this identifier."})

    monkeypatch.setattr(seed, "update_identifier", refuse_retirement)
    stdout = StringIO()
    call_command("seed_demo", stdout=stdout, verbosity=0)

    biscuit = Animal.objects.get(name="Biscuit")
    assert list(biscuit.identifiers.values_list("value", "is_active")) == [
        ("985 112 004 271 336", True)
    ]
    assert not AuditEvent.objects.filter(
        action="animal_identifier.added", after__value="985 112 004 217 336"
    ).exists()
    assert Animal.objects.get(name="Daisy").is_active is False
    assert "Left out" not in stdout.getvalue()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("supplied", "expected", "same_value"),
    [(Decimal("-0.00"), "0.00", "-0"), (Decimal("2E+1"), "20.00", "20.0")],
)
def test_age_create_returns_and_audits_the_exact_stored_decimal(
    keeper, clinic, dog, supplied, expected, same_value
):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, estimated_age_value=supplied, **AGE_DETAILS
    )
    assert str(animal.estimated_age_value) == expected
    animal.refresh_from_db()
    assert str(animal.estimated_age_value) == expected
    created = AuditEvent.objects.get(action="animal.created", object_id=str(animal.pk))
    assert created.after["estimated_age_value"] == expected
    with pytest.raises(ValidationError, match="Change at least one detail"):
        update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=animal.revision,
            reason="Same age with a different spelling",
            estimated_age_value=same_value,
        )
    animal.refresh_from_db()
    assert animal.revision == 1
    assert not AuditEvent.objects.filter(action="animal.updated").exists()


@pytest.mark.django_db
def test_age_update_audits_both_sides_at_the_stored_scale(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, estimated_age_value="2", **AGE_DETAILS
    )
    changed = update_animal(
        actor=keeper,
        animal_id=animal.pk,
        expected_revision=animal.revision,
        reason="The keeper corrected the estimate",
        estimated_age_value=Decimal("-0E+12"),
    )
    assert str(changed.estimated_age_value) == "0.00"
    changed.refresh_from_db()
    assert str(changed.estimated_age_value) == "0.00"
    event = AuditEvent.objects.get(action="animal.updated", object_id=str(animal.pk))
    assert (event.before["estimated_age_value"], event.after["estimated_age_value"]) == (
        "2.00",
        "0.00",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("supplied", ["NaN", "sNaN", "-Infinity", "10000", "0.001"])
def test_unusable_ages_are_field_validation_errors_without_writes(keeper, clinic, dog, supplied):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    details = {**AGE_DETAILS, "estimated_age_value": Decimal(supplied)}
    with pytest.raises(ValidationError) as create_error:
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, **details)
    with pytest.raises(ValidationError) as update_error:
        update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=animal.revision,
            reason="The keeper supplied a new estimate",
            **details,
        )
    for error in (create_error, update_error):
        assert "estimated_age_value" in error.value.message_dict
    animal.refresh_from_db()
    assert (animal.revision, animal.estimated_age_value) == (1, None)
    assert Animal.objects.count() == 1
    assert AnimalNumberCounter.objects.get().last == 1
    assert AuditEvent.objects.filter(action__in=("animal.created", "animal.updated")).count() == 1


@pytest.mark.django_db
def test_age_range_message_agrees_with_the_largest_storable_estimate(keeper, clinic, dog):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, estimated_age_value="9999.99", **AGE_DETAILS
    )
    animal.refresh_from_db()
    assert animal.estimated_age_value == Decimal("9999.99")
    with pytest.raises(ValidationError) as refused:
        update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=animal.revision,
            reason="The keeper supplied a new estimate",
            estimated_age_value="10000.00",
        )
    message = refused.value.message_dict["estimated_age_value"][0]
    assert "fewer than 4 digits" not in message
