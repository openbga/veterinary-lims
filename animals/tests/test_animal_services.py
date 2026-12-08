"""Recording animals and their identifiers: numbering, every check, duplicates, the history, the
owner's name kept out of it, and who may act."""

import datetime
import json
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from animals import services
from animals.models import (
    Animal,
    AnimalIdentifier,
    AnimalNumberCounter,
    Breed,
    Species,
)
from animals.services import (
    ANIMAL_CHANGED,
    ANIMAL_INACTIVE,
    CLIENT_INACTIVE,
    IDENTIFIER_CHANGED,
    NO_CHANGE,
    OWNER_NOT_PRACTICE,
    TWICE,
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    update_animal,
    update_identifier,
)
from animals.tests.confirming import confirmed
from animals.vocabulary import Age, age_at, describe_days
from clients.models import Client
from core.models import AuditEvent

pytestmark = pytest.mark.django_db

CHIP = "985112003456789"
CHIP_SPACED = "985 112 003 456 789"
AIN = "840 003 456 789 012"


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
def farm(db):
    return Client.objects.create(
        name="Example Farm", account_number="EXFARM", organization_type="producer"
    )


@pytest.fixture
def hen(chicken):
    return Breed.objects.create(species=chicken, name="Leghorn")


def new(actor, client, species, **details):
    return create_animal(actor=actor, client_id=client.pk, species=species, **details)


def errors_of(call):
    with pytest.raises(ValidationError) as refused:
        call()
    return refused.value


def audit(action=None):
    events = AuditEvent.objects.all()
    return events.filter(action=action) if action else events


# --- Numbering ----------------------------------------------------------------------------------


def test_animals_are_numbered_in_order_from_one(cs, clinic, dog):
    numbers = [new(cs, clinic, dog).number for _ in range(3)]
    assert numbers == ["AN-000001", "AN-000002", "AN-000003"]
    assert AnimalNumberCounter.objects.get(key="").last == 3


def test_the_number_is_the_services_not_the_callers(cs, clinic, dog):
    animal = new(cs, clinic, dog, number="AN-999999", revision=7, is_active=True)
    assert (animal.number, animal.revision, animal.is_active) == ("AN-000001", 1, True)
    # Round three, R3-06: a new animal is recorded active; anything else is refused.
    with pytest.raises(ValidationError, match="recorded active"):
        new(cs, clinic, dog, is_active=False)
    assert Animal.objects.count() == 1


def test_the_counter_is_one_series_for_every_organization(cs, clinic, farm, dog):
    assert [
        new(cs, clinic, dog).number,
        new(cs, farm, dog).number,
        new(cs, clinic, dog).number,
    ] == [
        "AN-000001",
        "AN-000002",
        "AN-000003",
    ]


def test_a_rolled_back_create_returns_its_number_so_numbers_have_no_gaps(cs, clinic, dog):
    first = new(cs, clinic, dog)
    with pytest.raises(RuntimeError), transaction.atomic():
        lost = new(cs, clinic, dog)
        assert lost.number == "AN-000002"
        raise RuntimeError("the caller's other work failed")
    assert not Animal.objects.filter(number="AN-000002").exists()
    assert AnimalNumberCounter.objects.get(key="").last == 1
    assert new(cs, clinic, dog).number == "AN-000002"
    assert first.number == "AN-000001"


def test_a_refused_create_takes_no_number(cs, clinic, dog):
    with pytest.raises(ValidationError):
        new(cs, clinic, dog, sex="gelding")
    assert not Animal.objects.exists()
    assert new(cs, clinic, dog).number == "AN-000001"


def test_a_committed_number_is_never_given_again_after_later_changes(cs, clinic, dog):
    first = new(cs, clinic, dog)
    update_animal(
        actor=cs, animal_id=first.pk, expected_revision=1, reason="Retired", is_active=False
    )
    assert new(cs, clinic, dog).number == "AN-000002"
    assert Animal.objects.filter(number="AN-000001").exists()


def test_creating_inside_a_callers_transaction_shares_it(cs, clinic, dog):
    with transaction.atomic():
        animal = new(cs, clinic, dog)
        assert Animal.objects.filter(pk=animal.pk).exists()
    assert Animal.objects.count() == 1


# --- Create: details and checks ------------------------------------------------------------------


def test_create_saves_the_details_stripped_with_identifiers_and_attribution(
    cs, practice, dog, beagle
):
    animal = new(
        cs,
        practice,
        dog,
        name="  Rex  ",
        breed=beagle,
        sex="male_castrated",
        birth_date=datetime.date(2020, 1, 1),
        markings=" Black and tan ",
        owner_name=" Sam Example ",
        identifiers=[("microchip", CHIP_SPACED), ("ain", AIN)],
    )
    animal.refresh_from_db()
    assert (animal.name, animal.markings, animal.owner_name) == (
        "Rex",
        "Black and tan",
        "Sam Example",
    )
    assert (animal.client, animal.species, animal.breed) == (practice, dog, beagle)
    assert animal.created_by == cs and animal.is_active and animal.revision == 1
    chip, ain = animal.identifiers.order_by("pk")
    assert (chip.scheme, chip.value, chip.value_key) == ("microchip", CHIP_SPACED, CHIP)
    assert (ain.scheme, ain.value_key, ain.created_by) == ("ain", "840003456789012", cs)
    assert str(animal) == "AN-000001 Rex" and animal.label == "Rex"


def test_an_animal_without_a_name_is_labelled_by_its_number(cs, clinic, dog):
    animal = new(cs, clinic, dog)
    assert animal.label == animal.number == "AN-000001"


def test_a_breed_of_another_species_is_refused(cs, clinic, dog, hen):
    error = errors_of(lambda: new(cs, clinic, dog, breed=hen))
    assert "breed" in error.message_dict
    assert not Animal.objects.exists() and not AnimalNumberCounter.objects.exists()


def test_a_breed_with_free_text_breed_is_refused(cs, clinic, dog, beagle):
    error = errors_of(lambda: new(cs, clinic, dog, breed=beagle, breed_text="Beagle cross"))
    assert "not both" in str(error)


def test_a_breed_as_written_is_kept(cs, clinic, dog):
    assert new(cs, clinic, dog, breed_text="Beagle cross").breed_text == "Beagle cross"


def test_a_retired_species_is_refused_for_a_new_animal(cs, clinic, dog):
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    assert "species" in errors_of(lambda: new(cs, clinic, dog)).message_dict


def test_a_retired_breed_is_refused_for_a_new_animal(cs, clinic, dog, beagle):
    Breed.objects.filter(pk=beagle.pk).update(is_active=False)
    assert "breed" in errors_of(lambda: new(cs, clinic, dog, breed=beagle)).message_dict


def test_a_breed_of_a_retired_species_is_refused_for_a_new_animal(cs, clinic, dog, beagle):
    second = Species.objects.create(code="CAT", common_name="Cat", group="feline")
    cat_breed = Breed.objects.create(species=second, name="Siamese")
    Species.objects.filter(pk=second.pk).update(is_active=False)
    assert "species" in errors_of(lambda: new(cs, clinic, second, breed=cat_breed)).message_dict


def test_retired_species_and_breed_stay_on_an_animal_that_already_has_them(cs, clinic, dog, beagle):
    animal = new(cs, clinic, dog, breed=beagle, name="Rex")
    Breed.objects.filter(pk=beagle.pk).update(is_active=False)
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    changed = update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="Renamed",
        name="Rexy",
        species=dog,
        breed=beagle,
    )
    assert (changed.name, changed.species, changed.breed) == ("Rexy", dog, beagle)


def test_a_retired_breed_cannot_be_chosen_on_edit_for_an_animal_that_did_not_have_it(
    cs, clinic, dog, beagle
):
    animal = new(cs, clinic, dog)
    Breed.objects.filter(pk=beagle.pk).update(is_active=False)
    error = errors_of(
        lambda: update_animal(
            actor=cs, animal_id=animal.pk, expected_revision=1, reason="Breed", breed=beagle
        )
    )
    assert "breed" in error.message_dict


def test_a_retired_species_cannot_be_chosen_on_edit_for_an_animal_of_another(
    cs, clinic, dog, chicken
):
    animal = new(cs, clinic, dog)
    Species.objects.filter(pk=chicken.pk).update(is_active=False)
    error = errors_of(
        lambda: update_animal(
            actor=cs, animal_id=animal.pk, expected_revision=1, reason="Species", species=chicken
        )
    )
    assert "species" in error.message_dict


def test_changing_species_while_keeping_the_old_breed_is_refused(cs, clinic, dog, beagle, chicken):
    animal = new(cs, clinic, dog, breed=beagle)
    error = errors_of(
        lambda: update_animal(
            actor=cs, animal_id=animal.pk, expected_revision=1, reason="Species", species=chicken
        )
    )
    assert "breed" in error.message_dict


@pytest.mark.parametrize("sex", ["male_castrated", "female_spayed"])
def test_a_sex_the_species_does_not_offer_is_refused(cs, clinic, chicken, sex):
    assert "sex" in errors_of(lambda: new(cs, clinic, chicken, sex=sex)).message_dict


def test_a_sex_the_species_does_not_offer_is_refused_on_edit_too(cs, clinic, chicken):
    animal = new(cs, clinic, chicken, sex="female")
    error = errors_of(
        lambda: update_animal(
            actor=cs, animal_id=animal.pk, expected_revision=1, reason="Sex", sex="female_spayed"
        )
    )
    assert "sex" in error.message_dict


def test_a_sex_that_is_not_a_value_is_refused(cs, clinic, dog):
    assert "sex" in errors_of(lambda: new(cs, clinic, dog, sex="gelding")).message_dict


def test_a_neutered_sex_is_accepted_where_the_species_offers_it(cs, clinic, dog):
    assert new(cs, clinic, dog, sex="female_spayed").sex == "female_spayed"


def test_a_birth_date_in_the_future_is_refused_and_today_is_accepted(cs, clinic, dog):
    from django.utils import timezone

    today = timezone.localdate()
    tomorrow = today + datetime.timedelta(days=1)
    assert "birth_date" in errors_of(lambda: new(cs, clinic, dog, birth_date=tomorrow)).message_dict
    assert new(cs, clinic, dog, birth_date=today).birth_date == today


def test_an_estimated_age_given_on_a_future_day_is_refused(cs, clinic, dog):
    from django.utils import timezone

    tomorrow = timezone.localdate() + datetime.timedelta(days=1)
    error = errors_of(
        lambda: new(
            cs,
            clinic,
            dog,
            estimated_age_value=Decimal("2"),
            estimated_age_unit="years",
            estimated_age_given_on=tomorrow,
        )
    )
    assert "estimated_age_given_on" in error.message_dict


def test_a_birth_date_and_an_estimated_age_together_are_refused(cs, clinic, dog):
    error = errors_of(
        lambda: new(
            cs,
            clinic,
            dog,
            birth_date=datetime.date(2020, 1, 1),
            estimated_age_value=Decimal("2"),
            estimated_age_unit="years",
            estimated_age_given_on=datetime.date(2024, 1, 1),
        )
    )
    assert "not both" in str(error)
    assert not Animal.objects.exists()


@pytest.mark.parametrize(
    "partial",
    [
        {"estimated_age_value": Decimal("2")},
        {"estimated_age_value": Decimal("2"), "estimated_age_unit": "years"},
        {"estimated_age_unit": "years"},
        {"estimated_age_given_on": datetime.date(2024, 1, 1)},
        {
            "estimated_age_value": Decimal("-1"),
            "estimated_age_unit": "years",
            "estimated_age_given_on": datetime.date(2024, 1, 1),
        },
        {
            "estimated_age_value": Decimal("2"),
            "estimated_age_unit": "fortnights",
            "estimated_age_given_on": datetime.date(2024, 1, 1),
        },
    ],
)
def test_an_incomplete_or_invalid_estimated_age_is_refused(cs, clinic, dog, partial):
    with pytest.raises(ValidationError):
        new(cs, clinic, dog, **partial)
    assert not Animal.objects.exists()


def test_a_complete_estimated_age_is_kept(cs, clinic, dog):
    animal = new(
        cs,
        clinic,
        dog,
        estimated_age_value=Decimal("3"),
        estimated_age_unit="years",
        estimated_age_given_on=datetime.date(2024, 1, 1),
    )
    animal.refresh_from_db()
    assert animal.estimated_age_value == Decimal("3.00")
    assert animal.age_at(datetime.date(2025, 1, 1)).describe() == "about 4 years"


def test_an_age_can_be_zero(cs, clinic, dog):
    animal = new(
        cs,
        clinic,
        dog,
        estimated_age_value=Decimal("0"),
        estimated_age_unit="days",
        estimated_age_given_on=datetime.date(2024, 1, 1),
    )
    assert animal.age_at(datetime.date(2024, 1, 1)).describe() == "about 0 days"


def test_every_problem_is_reported_at_once(cs, clinic, chicken):
    tomorrow = datetime.date.today() + datetime.timedelta(days=2)
    error = errors_of(
        lambda: new(cs, clinic, chicken, sex="male_castrated", birth_date=tomorrow, owner_name="X")
    )
    assert {"sex", "birth_date", "owner_name"} <= set(error.message_dict)


def test_an_inactive_client_is_refused(cs, clinic, dog):
    Client.objects.filter(pk=clinic.pk).update(is_active=False)
    assert CLIENT_INACTIVE in errors_of(lambda: new(cs, clinic, dog)).messages
    assert not Animal.objects.exists() and not AnimalNumberCounter.objects.exists()


def test_an_unknown_client_is_not_found(cs, dog):
    with pytest.raises(Client.DoesNotExist):
        create_animal(actor=cs, client_id=999999, species=dog)


# --- Owner's name ------------------------------------------------------------------------------


def test_an_owner_name_is_refused_for_an_organization_that_is_not_a_practice(cs, clinic, farm, dog):
    for client in (clinic, farm):  # one with no type, one a producer
        error = errors_of(lambda client=client: new(cs, client, dog, owner_name="Sam Example"))
        assert error.message_dict["owner_name"] == [OWNER_NOT_PRACTICE]
    assert not Animal.objects.exists()


@pytest.mark.parametrize(
    "kind", ["companion_practice", "mixed_practice", "equine_practice", "specialty_hospital"]
)
def test_an_owner_name_is_allowed_for_every_practice_type(cs, dog, kind):
    client = Client.objects.create(name=f"Example {kind}", organization_type=kind)
    assert new(cs, client, dog, owner_name="Sam Example").owner_name == "Sam Example"


def test_a_blank_owner_name_is_allowed_everywhere(cs, farm, dog):
    assert new(cs, farm, dog, owner_name="   ").owner_name == ""


def test_an_existing_owner_name_may_stay_after_the_organization_type_changes(cs, practice, dog):
    animal = new(cs, practice, dog, name="Rex", owner_name="Sam Example")
    Client.objects.filter(pk=practice.pk).update(organization_type="producer")
    changed = update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="Renamed",
        name="Rexy",
        owner_name="Sam Example",
    )
    assert changed.owner_name == "Sam Example"
    error = errors_of(
        lambda: update_animal(
            actor=cs,
            animal_id=animal.pk,
            expected_revision=2,
            reason="New owner",
            owner_name="Pat Example",
        )
    )
    assert error.message_dict["owner_name"] == [OWNER_NOT_PRACTICE]
    clearing = update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=2, reason="Cleared", owner_name=""
    )
    assert clearing.owner_name == ""


# --- Identifiers: formats -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scheme", "value"),
    [
        ("ain", "840003456789012"),
        ("ain", AIN),
        ("ain", " 8 4 0 0 0 3 4 5 6 7 8 9 0 1 2"),
        ("microchip", "123456789"),
        ("microchip", CHIP),
        ("microchip", CHIP_SPACED),
        ("nues_tag", "ab-12 x"),
        ("ear_tag", "7"),
        ("tattoo", "Left ear: R3"),
        ("brand", "Lazy-J"),
        ("registration", "AKC DN12345601"),
        ("client_own", "pen 4 / 12"),
        ("other", "x"),
    ],
)
def test_identifiers_that_match_their_scheme_are_saved_as_written(cs, clinic, dog, scheme, value):
    animal = new(cs, clinic, dog, identifiers=[(scheme, value)])
    assert animal.identifiers.get().value == value.strip()


@pytest.mark.parametrize(
    ("scheme", "value"),
    [
        ("ain", "84000345678901"),  # 14 digits
        ("ain", "8400034567890123"),  # 16 digits
        ("ain", "84000345678901A"),
        ("ain", "840-003-456-789-012"),
        ("microchip", "12345678"),  # 8 digits
        ("microchip", "1234567890123456"),  # 16 digits
        ("microchip", "98511200345678X"),
        ("microchip", "985-112-003"),
        ("ear_tag", ""),
        ("ear_tag", "   "),
        ("ear_tag", "---"),  # no letter or digit
        ("ear_tag", "x" * 61),
        ("collar", "123"),  # not a scheme
        ("", "123"),
    ],
)
def test_identifiers_that_do_not_match_their_scheme_are_refused(cs, clinic, dog, scheme, value):
    with pytest.raises(ValidationError):
        new(cs, clinic, dog, identifiers=[(scheme, value)])
    assert not Animal.objects.exists() and not AnimalIdentifier.objects.exists()
    assert not AnimalNumberCounter.objects.exists() or AnimalNumberCounter.objects.get().last == 0


def test_the_format_message_names_the_scheme(cs, clinic, dog):
    ain = errors_of(lambda: new(cs, clinic, dog, identifiers=[("ain", "123")]))
    assert "15 digits" in str(ain) and "value" in ain.message_dict
    chip = errors_of(lambda: new(cs, clinic, dog, identifiers=[("microchip", "123")]))
    assert "9 to 15 digits" in str(chip)


def test_the_same_identifier_twice_in_one_create_is_refused(cs, clinic, dog):
    error = errors_of(
        lambda: new(cs, clinic, dog, identifiers=[("microchip", CHIP), ("microchip", CHIP_SPACED)])
    )
    assert error.message_dict["value"] == [TWICE]
    assert not Animal.objects.exists()


def test_the_same_value_in_two_schemes_is_not_twice(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("ear_tag", "A12"), ("tattoo", "a 12")])
    assert animal.identifiers.count() == 2


def test_identifier_value_keys_ignore_spacing_and_capitals(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("tattoo", " ab-12 c ")])
    assert animal.identifiers.get().value_key == "ab12c"  # case-folded (round two, ruling 1)


def test_add_identifier_to_an_existing_animal(cs, clinic, dog):
    animal = new(cs, clinic, dog)
    identifier = add_identifier(actor=cs, animal_id=animal.pk, scheme="ear_tag", value=" 42 ")
    assert (identifier.value, identifier.animal, identifier.created_by) == ("42", animal, cs)
    assert identifier.is_active and identifier.revision == 1


def test_add_identifier_refuses_a_bad_format_and_the_same_active_identifier_on_the_animal(
    cs, clinic, dog
):
    animal = new(cs, clinic, dog, identifiers=[("microchip", CHIP)])
    with pytest.raises(ValidationError):
        add_identifier(actor=cs, animal_id=animal.pk, scheme="ain", value="123")
    with pytest.raises(ValidationError):
        add_identifier(actor=cs, animal_id=animal.pk, scheme="microchip", value=CHIP_SPACED)
    assert animal.identifiers.count() == 1


def test_an_identifier_dropped_from_an_animal_can_be_added_again(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("microchip", CHIP)])
    first = animal.identifiers.get()
    update_identifier(
        actor=cs, identifier_id=first.pk, expected_revision=1, reason="Typo", is_active=False
    )
    again = add_identifier(actor=cs, animal_id=animal.pk, scheme="microchip", value=CHIP)
    assert again.pk != first.pk and animal.identifiers.count() == 2


def test_add_identifier_to_an_inactive_animal_is_refused(cs, clinic, dog):
    animal = new(cs, clinic, dog)
    update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=1, reason="Gone", is_active=False
    )
    assert (
        ANIMAL_INACTIVE
        in errors_of(
            lambda: add_identifier(actor=cs, animal_id=animal.pk, scheme="ear_tag", value="1")
        ).messages
    )
    assert not AnimalIdentifier.objects.exists()


def test_add_identifier_to_an_unknown_animal_is_not_found(cs):
    with pytest.raises(Animal.DoesNotExist):
        add_identifier(actor=cs, animal_id=999999, scheme="ear_tag", value="1")


# --- Duplicates --------------------------------------------------------------------------------


@pytest.fixture
def holder(cs, clinic, dog):
    return new(cs, clinic, dog, name="Holder", identifiers=[("microchip", CHIP)])


def test_a_duplicate_on_create_is_refused_unless_confirmed(cs, clinic, dog, holder):
    with pytest.raises(DuplicateIdentifier) as refused:
        new(cs, clinic, dog, identifiers=[("microchip", CHIP_SPACED)])
    assert refused.value.holders == {("microchip", CHIP_SPACED): [holder]}
    assert holder.number in str(refused.value)
    assert Animal.objects.count() == 1
    assert AnimalNumberCounter.objects.get().last == 1  # the refusal took no number

    animal = confirmed(
        lambda **c: new(cs, clinic, dog, identifiers=[("microchip", CHIP_SPACED)], **c)
    )
    assert animal.number == "AN-000002"
    event = audit("animal_identifier.added").get(object_id=str(animal.identifiers.get().pk))
    assert event.after["confirmed_duplicate_of"] == [holder.number]


def test_a_duplicate_on_add_is_refused_unless_confirmed(cs, clinic, dog, holder):
    other = new(cs, clinic, dog)
    for value in (CHIP, CHIP_SPACED):
        with pytest.raises(DuplicateIdentifier):
            add_identifier(actor=cs, animal_id=other.pk, scheme="microchip", value=value)
    assert not other.identifiers.exists()
    identifier = confirmed(
        lambda **c: add_identifier(
            actor=cs, animal_id=other.pk, scheme="microchip", value=CHIP, **c
        )
    )
    event = audit("animal_identifier.added").get(object_id=str(identifier.pk))
    assert event.after["confirmed_duplicate_of"] == [holder.number]


def test_an_unconfirmed_save_records_no_confirmation(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("microchip", CHIP)])
    event = audit("animal_identifier.added").get()
    assert "confirmed_duplicate_of" not in event.after
    assert event.after["animal_number"] == animal.number


def test_a_confirmed_save_names_every_holder_sorted(cs, clinic, dog):
    first = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")])
    second = confirmed(lambda **c: new(cs, clinic, dog, identifiers=[("ear_tag", "t 1")], **c))
    third = confirmed(lambda **c: new(cs, clinic, dog, identifiers=[("ear_tag", "T-1")], **c))
    event = audit("animal_identifier.added").get(object_id=str(third.identifiers.get().pk))
    assert event.after["confirmed_duplicate_of"] == [first.number, second.number]


def test_the_same_identifier_in_another_organization_is_not_a_duplicate(cs, farm, dog, holder):
    animal = new(cs, farm, dog, identifiers=[("microchip", CHIP)])
    assert animal.identifiers.count() == 1
    assert (
        "confirmed_duplicate_of" not in audit("animal_identifier.added").latest("occurred_at").after
    )


def test_the_same_value_under_another_scheme_is_not_a_duplicate(cs, clinic, dog, holder):
    assert new(cs, clinic, dog, identifiers=[("registration", CHIP)]).identifiers.count() == 1


def test_an_inactive_animals_identifier_is_not_a_duplicate(cs, clinic, dog, holder):
    update_animal(
        actor=cs, animal_id=holder.pk, expected_revision=1, reason="Gone", is_active=False
    )
    assert new(cs, clinic, dog, identifiers=[("microchip", CHIP)]).identifiers.count() == 1


def test_an_inactive_identifier_is_not_a_duplicate(cs, clinic, dog, holder):
    update_identifier(
        actor=cs,
        identifier_id=holder.identifiers.get().pk,
        expected_revision=1,
        reason="Typo",
        is_active=False,
    )
    assert new(cs, clinic, dog, identifiers=[("microchip", CHIP)]).identifiers.count() == 1


# --- Identifier status --------------------------------------------------------------------------


def test_an_identifier_is_deactivated_and_reactivated_with_a_reason(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")])
    identifier = animal.identifiers.get()
    off = update_identifier(
        actor=cs,
        identifier_id=identifier.pk,
        expected_revision=1,
        reason=" Written wrongly ",
        is_active=False,
    )
    assert (off.is_active, off.revision, off.value) == (False, 2, "T1")
    on = update_identifier(
        actor=cs,
        identifier_id=identifier.pk,
        expected_revision=2,
        reason="Still carried",
        is_active=True,
    )
    assert (on.is_active, on.revision) == (True, 3)
    first, second = audit("animal_identifier.updated").order_by("occurred_at")
    assert (first.reason, first.before["is_active"], first.after["is_active"]) == (
        "Written wrongly",
        True,
        False,
    )
    assert (second.reason, second.before["is_active"], second.after["is_active"]) == (
        "Still carried",
        False,
        True,
    )
    assert first.actor == cs and first.object_id == str(identifier.pk)
    assert first.before["animal_number"] == first.after["animal_number"] == animal.number


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_an_identifier_change_needs_a_reason(cs, clinic, dog, reason):
    identifier = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")]).identifiers.get()
    error = errors_of(
        lambda: update_identifier(
            actor=cs,
            identifier_id=identifier.pk,
            expected_revision=1,
            reason=reason,
            is_active=False,
        )
    )
    assert "reason" in error.message_dict
    identifier.refresh_from_db()
    assert identifier.is_active and identifier.revision == 1


def test_a_stale_identifier_revision_is_refused(cs, clinic, dog):
    identifier = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")]).identifiers.get()
    update_identifier(
        actor=cs, identifier_id=identifier.pk, expected_revision=1, reason="Off", is_active=False
    )
    assert (
        IDENTIFIER_CHANGED
        in errors_of(
            lambda: update_identifier(
                actor=cs,
                identifier_id=identifier.pk,
                expected_revision=1,
                reason="On",
                is_active=True,
            )
        ).messages
    )
    identifier.refresh_from_db()
    assert not identifier.is_active and identifier.revision == 2


def test_an_identifier_change_that_changes_nothing_is_refused(cs, clinic, dog):
    identifier = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")]).identifiers.get()
    assert (
        NO_CHANGE
        in errors_of(
            lambda: update_identifier(
                actor=cs,
                identifier_id=identifier.pk,
                expected_revision=1,
                reason="Same",
                is_active=True,
            )
        ).messages
    )
    assert audit("animal_identifier.updated").count() == 0


def test_reactivating_an_identifier_checks_duplicates_again(cs, clinic, dog):
    first = new(cs, clinic, dog, identifiers=[("microchip", CHIP)])
    identifier = first.identifiers.get()
    update_identifier(
        actor=cs, identifier_id=identifier.pk, expected_revision=1, reason="Off", is_active=False
    )
    second = new(cs, clinic, dog, identifiers=[("microchip", CHIP_SPACED)])
    with pytest.raises(DuplicateIdentifier) as refused:
        update_identifier(
            actor=cs, identifier_id=identifier.pk, expected_revision=2, reason="On", is_active=True
        )
    assert refused.value.holders == {("microchip", CHIP): [second]}
    identifier.refresh_from_db()
    assert not identifier.is_active
    confirmed(
        lambda **c: update_identifier(
            actor=cs,
            identifier_id=identifier.pk,
            expected_revision=2,
            reason="Both carry it",
            is_active=True,
            **c,
        )
    )
    event = audit("animal_identifier.updated").latest("occurred_at")
    assert event.after["confirmed_duplicate_of"] == [second.number]


def test_deactivating_an_identifier_does_not_check_duplicates(cs, clinic, dog, holder):
    other = confirmed(lambda **c: new(cs, clinic, dog, identifiers=[("microchip", CHIP)], **c))
    off = update_identifier(
        actor=cs,
        identifier_id=other.identifiers.get().pk,
        expected_revision=1,
        reason="Off",
        is_active=False,
    )
    assert not off.is_active
    assert "confirmed_duplicate_of" not in audit("animal_identifier.updated").get().after


def test_an_identifier_of_an_inactive_animal_is_not_reactivated(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")])
    identifier = animal.identifiers.get()
    update_identifier(
        actor=cs, identifier_id=identifier.pk, expected_revision=1, reason="Off", is_active=False
    )
    update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=1, reason="Gone", is_active=False
    )
    assert (
        ANIMAL_INACTIVE
        in errors_of(
            lambda: update_identifier(
                actor=cs,
                identifier_id=identifier.pk,
                expected_revision=2,
                reason="On",
                is_active=True,
            )
        ).messages
    )
    identifier.refresh_from_db()
    assert not identifier.is_active


def test_an_identifier_of_an_inactive_animal_may_still_be_deactivated(cs, clinic, dog):
    animal = new(cs, clinic, dog, identifiers=[("ear_tag", "T1")])
    update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=1, reason="Gone", is_active=False
    )
    off = update_identifier(
        actor=cs,
        identifier_id=animal.identifiers.get().pk,
        expected_revision=1,
        reason="Wrong",
        is_active=False,
    )
    assert not off.is_active


def test_an_unknown_identifier_is_not_found(cs):
    with pytest.raises(AnimalIdentifier.DoesNotExist):
        update_identifier(
            actor=cs, identifier_id=999999, expected_revision=1, reason="x", is_active=False
        )


# --- update_animal -------------------------------------------------------------------------------


def test_update_changes_details_bumps_the_revision_and_records_before_and_after(
    cs, clinic, dog, beagle
):
    animal = new(cs, clinic, dog, name="Rex", sex="male")
    changed = update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason=" Neutered ",
        name="Rexy",
        breed=beagle,
        sex="male_castrated",
    )
    assert (changed.name, changed.breed, changed.revision) == ("Rexy", beagle, 2)
    created, updated = audit().order_by("occurred_at")
    assert created.action == "animal.created" and created.after["number"] == "AN-000001"
    assert updated.action == "animal.updated" and updated.actor == cs
    assert updated.reason == "Neutered" and updated.object_id == str(animal.pk)
    assert (updated.before["name"], updated.after["name"]) == ("Rex", "Rexy")
    assert (updated.before["sex"], updated.after["sex"]) == ("male", "male_castrated")
    assert (updated.before["breed"], updated.after["breed"]) == (None, beagle.pk)
    assert updated.before["number"] == updated.after["number"] == animal.number


def test_update_never_changes_the_number_or_the_organization(cs, clinic, farm, dog):
    animal = new(cs, clinic, dog, name="Rex")
    changed = update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="Try",
        name="Rexy",
        number="AN-777777",
        client=farm,
        client_id=farm.pk,
        revision=40,
    )
    changed.refresh_from_db()
    assert (changed.number, changed.client_id, changed.revision) == (animal.number, clinic.pk, 2)


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_update_needs_a_reason(cs, clinic, dog, reason):
    animal = new(cs, clinic, dog, name="Rex")
    error = errors_of(
        lambda: update_animal(
            actor=cs, animal_id=animal.pk, expected_revision=1, reason=reason, name="Rexy"
        )
    )
    assert "reason" in error.message_dict
    animal.refresh_from_db()
    assert (animal.name, animal.revision) == ("Rex", 1) and audit().count() == 1


def test_update_refuses_a_stale_revision(cs, clinic, dog):
    animal = new(cs, clinic, dog, name="Rex")
    update_animal(actor=cs, animal_id=animal.pk, expected_revision=1, reason="A", name="Rexy")
    assert (
        ANIMAL_CHANGED
        in errors_of(
            lambda: update_animal(
                actor=cs, animal_id=animal.pk, expected_revision=1, reason="B", name="Max"
            )
        ).messages
    )
    animal.refresh_from_db()
    assert (animal.name, animal.revision) == ("Rexy", 2)


def test_update_that_changes_nothing_is_refused(cs, clinic, dog):
    animal = new(cs, clinic, dog, name="Rex")
    assert (
        NO_CHANGE
        in errors_of(
            lambda: update_animal(
                actor=cs, animal_id=animal.pk, expected_revision=1, reason="Same", name="Rex"
            )
        ).messages
    )
    assert errors_of(
        lambda: update_animal(actor=cs, animal_id=animal.pk, expected_revision=1, reason="None")
    )
    animal.refresh_from_db()
    assert animal.revision == 1 and audit().count() == 1


def test_update_applies_the_same_checks_as_create(cs, clinic, dog, chicken, hen):
    animal = new(cs, clinic, dog)
    tomorrow = datetime.date.today() + datetime.timedelta(days=2)
    for data, field in (
        ({"birth_date": tomorrow}, "birth_date"),
        ({"owner_name": "Sam Example"}, "owner_name"),
        ({"sex": "gelding"}, "sex"),
        ({"breed": hen}, "breed"),
    ):
        assert (
            field
            in errors_of(
                lambda data=data: update_animal(
                    actor=cs, animal_id=animal.pk, expected_revision=1, reason="x", **data
                )
            ).message_dict
        )
    animal.refresh_from_db()
    assert animal.revision == 1


def test_update_switching_from_a_date_of_birth_to_an_estimated_age(cs, clinic, dog):
    animal = new(cs, clinic, dog, birth_date=datetime.date(2020, 1, 1))
    changed = update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="Birth date unknown",
        birth_date=None,
        estimated_age_value=Decimal("5"),
        estimated_age_unit="years",
        estimated_age_given_on=datetime.date(2025, 1, 1),
    )
    assert changed.birth_date is None and changed.estimated_age_unit == "years"


def test_update_to_both_ages_is_refused(cs, clinic, dog):
    animal = new(cs, clinic, dog, birth_date=datetime.date(2020, 1, 1))
    with pytest.raises(ValidationError):
        update_animal(
            actor=cs,
            animal_id=animal.pk,
            expected_revision=1,
            reason="Both",
            estimated_age_value=Decimal("5"),
            estimated_age_unit="years",
            estimated_age_given_on=datetime.date(2025, 1, 1),
        )


def test_deactivating_and_reactivating_an_animal(cs, clinic, dog):
    animal = new(cs, clinic, dog)
    off = update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=1, reason="Gone", is_active=False
    )
    on = update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=2, reason="Back", is_active=True
    )
    assert (off.is_active, on.is_active, on.revision) == (False, True, 3)
    assert [
        event.after["is_active"] for event in audit("animal.updated").order_by("occurred_at")
    ] == [
        False,
        True,
    ]


def test_reactivating_an_animal_checks_its_identifiers_for_duplicates(cs, clinic, dog):
    first = new(cs, clinic, dog, name="First", identifiers=[("microchip", CHIP)])
    update_animal(actor=cs, animal_id=first.pk, expected_revision=1, reason="Gone", is_active=False)
    second = new(cs, clinic, dog, name="Second", identifiers=[("microchip", CHIP_SPACED)])
    with pytest.raises(DuplicateIdentifier) as refused:
        update_animal(
            actor=cs, animal_id=first.pk, expected_revision=2, reason="Back", is_active=True
        )
    assert list(refused.value.holders.values()) == [[second]]
    first.refresh_from_db()
    assert not first.is_active and first.revision == 2

    confirmed(
        lambda **c: update_animal(
            actor=cs,
            animal_id=first.pk,
            expected_revision=2,
            reason="Both are real",
            is_active=True,
            **c,
        )
    )
    event = audit("animal.updated").latest("occurred_at")
    assert event.after["confirmed_duplicate_of"] == [second.number]


def test_reactivating_an_animal_ignores_its_own_inactive_identifiers(cs, clinic, dog):
    first = new(cs, clinic, dog, identifiers=[("microchip", CHIP)])
    update_identifier(
        actor=cs,
        identifier_id=first.identifiers.get().pk,
        expected_revision=1,
        reason="Off",
        is_active=False,
    )
    update_animal(actor=cs, animal_id=first.pk, expected_revision=1, reason="Gone", is_active=False)
    new(cs, clinic, dog, identifiers=[("microchip", CHIP)])
    back = update_animal(
        actor=cs, animal_id=first.pk, expected_revision=2, reason="Back", is_active=True
    )
    assert back.is_active


def test_an_ordinary_edit_of_an_animal_does_not_check_duplicates(cs, clinic, dog, holder):
    other = confirmed(lambda **c: new(cs, clinic, dog, identifiers=[("microchip", CHIP)], **c))
    changed = update_animal(
        actor=cs, animal_id=other.pk, expected_revision=1, reason="Name", name="Twin"
    )
    assert changed.name == "Twin"
    assert "confirmed_duplicate_of" not in audit("animal.updated").get().after


def test_update_of_an_unknown_animal_is_not_found(cs):
    with pytest.raises(Animal.DoesNotExist):
        update_animal(actor=cs, animal_id=999999, expected_revision=1, reason="x", name="Y")


# --- Audit: events and the owner's name ---------------------------------------------------------


def test_every_change_records_one_attributed_event_in_order(cs, clinic, dog):
    animal = new(cs, clinic, dog, name="Rex", identifiers=[("ear_tag", "T1"), ("tattoo", "R3")])
    add_identifier(actor=cs, animal_id=animal.pk, scheme="brand", value="J")
    update_animal(actor=cs, animal_id=animal.pk, expected_revision=1, reason="Name", name="Rexy")
    update_identifier(
        actor=cs,
        identifier_id=animal.identifiers.first().pk,
        expected_revision=1,
        reason="Off",
        is_active=False,
    )
    events = list(audit().order_by("occurred_at"))
    assert [(event.action, event.object_type) for event in events] == [
        ("animal.created", "animals.animal"),
        ("animal_identifier.added", "animals.animalidentifier"),
        ("animal_identifier.added", "animals.animalidentifier"),
        ("animal_identifier.added", "animals.animalidentifier"),
        ("animal.updated", "animals.animal"),
        ("animal_identifier.updated", "animals.animalidentifier"),
    ]
    assert {event.actor_id for event in events} == {cs.pk}
    created = events[0]
    assert created.before == {} and created.after["name"] == "Rex"
    added = events[1]
    assert added.after["scheme"] == "ear_tag" and added.after["value"] == "T1"
    assert added.after["animal_number"] == animal.number


def test_owner_name_never_appears_in_any_audit_payload(cs, practice, dog):
    animal = new(
        cs, practice, dog, name="Rex", owner_name="Sam Example", identifiers=[("ear_tag", "T1")]
    )
    update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="New owner",
        owner_name="Pat Example",
    )
    update_animal(actor=cs, animal_id=animal.pk, expected_revision=2, reason="Renamed", name="Rexy")
    update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=3, reason="Cleared", owner_name=""
    )
    add_identifier(actor=cs, animal_id=animal.pk, scheme="tattoo", value="R3")
    events = list(audit())
    assert len(events) == 6
    for event in events:
        for payload in (event.before, event.after):
            assert "owner_name" not in payload
        text = json.dumps([event.before, event.after, event.reason])
        assert "Sam Example" not in text and "Pat Example" not in text


def test_a_change_of_the_owner_name_is_marked_without_its_values(cs, practice, dog):
    animal = new(cs, practice, dog, name="Rex", owner_name="Sam Example")
    update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="New owner",
        owner_name="Pat Example",
    )
    update_animal(actor=cs, animal_id=animal.pk, expected_revision=2, reason="Renamed", name="Rexy")
    first, second = audit("animal.updated").order_by("occurred_at")
    assert first.after["owner_name_changed"] is True
    assert "owner_name_changed" not in second.after
    assert "owner_name_changed" not in audit("animal.created").get().after


def test_an_edit_of_only_the_owner_name_is_a_change(cs, practice, dog):
    animal = new(cs, practice, dog, owner_name="Sam Example")
    changed = update_animal(
        actor=cs, animal_id=animal.pk, expected_revision=1, reason="Owner", owner_name="Pat Example"
    )
    assert changed.revision == 2
    event = audit("animal.updated").get()
    assert event.after["owner_name_changed"] is True


def test_a_failed_audit_write_leaves_no_animal_and_returns_the_number(cs, clinic, dog, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(services, "record_event", fail)
    with pytest.raises(RuntimeError), transaction.atomic():
        new(cs, clinic, dog, identifiers=[("ear_tag", "T1")])
    monkeypatch.undo()
    assert not Animal.objects.exists() and not AnimalIdentifier.objects.exists()
    assert new(cs, clinic, dog).number == "AN-000001"


# --- Who may act -------------------------------------------------------------------------------

KEEPERS = ("client_services", "technologist", "supervisor", "admin")
REFUSED = ("pathologist", "billing")


@pytest.fixture
def target(cs, clinic, dog):
    animal = new(cs, clinic, dog, name="Rex", identifiers=[("ear_tag", "T1")])
    return animal, animal.identifiers.get()


def attempts(actor, clinic, dog, animal, identifier):
    return {
        "create": lambda: create_animal(actor=actor, client_id=clinic.pk, species=dog),
        "update": lambda: update_animal(
            actor=actor, animal_id=animal.pk, expected_revision=1, reason="x", name="Max"
        ),
        "add_identifier": lambda: add_identifier(
            actor=actor, animal_id=animal.pk, scheme="tattoo", value="R3"
        ),
        "update_identifier": lambda: update_identifier(
            actor=actor,
            identifier_id=identifier.pk,
            expected_revision=1,
            reason="x",
            is_active=False,
        ),
    }


@pytest.fixture
def refused_accounts(make_user, clinic):
    return {
        "pathologist": make_user("path", "pathologist"),
        "billing": make_user("bill", "billing"),
        "no role": make_user("norole", is_staff=True, is_superuser=True),
        "portal": make_user("portal", client=clinic),
        "inactive keeper": make_user("gone", "supervisor", is_active=False),
    }


@pytest.mark.parametrize("name", ["create", "update", "add_identifier", "update_identifier"])
@pytest.mark.parametrize("who", ["pathologist", "billing", "no role", "portal", "inactive keeper"])
def test_accounts_that_do_not_keep_animals_are_refused_before_any_lock(
    refused_accounts, clinic, dog, target, name, who
):
    animal, identifier = target
    before = audit().count()
    call = attempts(refused_accounts[who], clinic, dog, animal, identifier)[name]
    with CaptureQueriesContext(connection) as queries, pytest.raises(PermissionDenied):
        call()
    sql = " ".join(query["sql"].upper() for query in queries)
    for lock in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "INSERT"):
        assert lock not in sql
    assert audit().count() == before
    assert Animal.objects.count() == 1 and AnimalNumberCounter.objects.get().last == 1
    animal.refresh_from_db()
    assert (animal.name, animal.revision) == ("Rex", 1)
    assert identifier.is_active


def test_a_refused_account_is_refused_before_the_reason_is_checked(
    refused_accounts, clinic, dog, target
):
    animal, identifier = target
    actor = refused_accounts["pathologist"]
    with pytest.raises(PermissionDenied):
        update_animal(actor=actor, animal_id=animal.pk, expected_revision=1, reason="", name="X")
    with pytest.raises(PermissionDenied):
        update_identifier(
            actor=actor,
            identifier_id=identifier.pk,
            expected_revision=1,
            reason="",
            is_active=False,
        )


@pytest.mark.parametrize("name", ["create", "update", "add_identifier", "update_identifier"])
@pytest.mark.parametrize("role", KEEPERS)
def test_every_keeper_role_may_act(make_user, clinic, dog, target, name, role):
    animal, identifier = target
    actor = make_user(f"keeper-{role}", role)
    attempts(actor, clinic, dog, animal, identifier)[name]()
    assert audit().latest("occurred_at").actor == actor


@pytest.mark.parametrize("name", ["create", "update", "add_identifier", "update_identifier"])
def test_a_role_taken_away_while_the_change_waited_refuses_it(
    make_user, clinic, dog, target, name, monkeypatch
):
    animal, identifier = target
    actor = make_user("leaving", "client_services")
    real = services.hold_actor

    def role_removed_first(who):
        who.groups.clear()  # after the first check, before the account is held
        return real(who)

    monkeypatch.setattr(services, "hold_actor", role_removed_first)
    before = audit().count()
    with pytest.raises(PermissionDenied):
        attempts(actor, clinic, dog, animal, identifier)[name]()
    assert audit().count() == before
    assert Animal.objects.count() == 1
    animal.refresh_from_db()
    assert animal.revision == 1 and identifier.revision == 1


@pytest.mark.parametrize("name", ["create", "update", "add_identifier", "update_identifier"])
def test_an_account_that_no_longer_exists_is_refused(
    make_user, clinic, dog, target, name, monkeypatch
):
    animal, identifier = target
    actor = make_user("deleted", "client_services")
    monkeypatch.setattr(services, "hold_actor", lambda who: None)
    with pytest.raises(PermissionDenied):
        attempts(actor, clinic, dog, animal, identifier)[name]()
    assert Animal.objects.count() == 1


# --- Ages ---------------------------------------------------------------------------------------

DAY = datetime.date(2025, 6, 15)


def test_age_from_a_date_of_birth_counts_the_days_between():
    assert age_at(DAY, birth_date=datetime.date(2025, 6, 15)) == Age(Decimal(0), False)
    assert age_at(DAY, birth_date=datetime.date(2025, 6, 1)) == Age(Decimal(14), False)
    assert age_at(DAY, birth_date=datetime.date(2020, 6, 14)).describe() == "5 years"


def test_age_before_the_birth_is_none():
    assert age_at(DAY, birth_date=datetime.date(2025, 6, 16)) is None


def test_the_date_of_birth_wins_over_an_estimate():
    age = age_at(
        DAY,
        birth_date=datetime.date(2025, 6, 1),
        estimated_value=Decimal(9),
        estimated_unit="years",
        estimated_on=DAY,
    )
    assert age == Age(Decimal(14), False)


def test_an_estimated_age_moves_with_the_days_since_it_was_given():
    given = datetime.date(2024, 6, 15)
    kwargs = {"estimated_value": Decimal(2), "estimated_unit": "years", "estimated_on": given}
    assert age_at(given, **kwargs).days == Decimal("730.5")
    assert age_at(DAY, **kwargs).days == Decimal("730.5") + 365
    assert age_at(DAY, **kwargs).estimated is True
    assert age_at(DAY, **kwargs).describe() == "about 2 years"  # 2.9993 years, rounded down


def test_an_estimated_age_before_it_began_counts_back_or_is_none():
    kwargs = {"estimated_unit": "weeks", "estimated_on": DAY}
    assert age_at(DAY - datetime.timedelta(days=7), estimated_value=Decimal(2), **kwargs).days == 7
    assert age_at(DAY - datetime.timedelta(days=14), estimated_value=Decimal(2), **kwargs).days == 0
    assert age_at(DAY - datetime.timedelta(days=15), estimated_value=Decimal(2), **kwargs) is None


@pytest.mark.parametrize(
    "partial",
    [
        {},
        {"estimated_value": Decimal(2)},
        {"estimated_value": Decimal(2), "estimated_unit": "years"},
        {"estimated_value": Decimal(2), "estimated_on": DAY},
        {"estimated_unit": "years", "estimated_on": DAY},
    ],
)
def test_an_age_with_nothing_or_part_of_an_estimate_is_none(partial):
    assert age_at(DAY, **partial) is None


def test_an_animal_without_an_age_has_none(cs, clinic, dog):
    assert new(cs, clinic, dog).age_at(DAY) is None


@pytest.mark.parametrize(
    ("days", "text"),
    [
        (0, "0 days"),
        (1, "1 day"),
        (13, "13 days"),
        (14, "2 weeks"),
        (20, "2 weeks"),
        (60, "8 weeks"),
        (Decimal("60.874"), "8 weeks"),
        (Decimal("60.875"), "2 months"),
        (61, "2 months"),
        (365, "11 months"),
        (730, "23 months"),
        (Decimal("730.4"), "23 months"),
        (Decimal("730.5"), "2 years"),
        (731, "2 years"),
        (3650, "9 years"),
        (Decimal("13.9"), "13 days"),
    ],
)
def test_describe_days_picks_the_unit_and_rounds_down(days, text):
    assert describe_days(days) == text


def test_describe_marks_an_estimate_with_about():
    assert Age(Decimal(30), True).describe() == "about 4 weeks"
    assert Age(Decimal(30), False).describe() == "4 weeks"
    assert Age(Decimal(1), True).describe() == "about 1 day"
