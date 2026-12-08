"""The database's own rules for animals, identifiers and the number counter (migration 0004 and
the model constraints), tried with SQL that skips animals.services, and animals created or
identified at the same moment by several transactions."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import IntegrityError, connection, connections, transaction

from animals.models import (
    Animal,
    AnimalIdentifier,
    AnimalNumberCounter,
    Breed,
    Species,
    identifier_key,
)
from animals.services import DuplicateIdentifier, add_identifier, create_animal
from animals.tests.confirming import confirmed
from clients.models import Client

CHIP = "985112003456789"


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


INSERT_ANIMAL = (
    "INSERT INTO animals_animal (number, client_id, name, species_id, breed_id, breed_text, "
    "sex, birth_date, estimated_age_value, estimated_age_unit, estimated_age_given_on, "
    "markings, owner_name, is_active, revision, created_at) "
    "VALUES (%s, %s, '', %s, %s, '', %s, NULL, NULL, '', NULL, '', '', true, 1, now())"
)


@pytest.fixture
def animal(clinic, dog):
    return Animal.objects.create(number="AN-000001", client=clinic, species=dog, name="Rex")


@pytest.fixture
def identifier(animal):
    return AnimalIdentifier.objects.create(animal=animal, scheme="microchip", value=CHIP)


@pytest.fixture
def hen_breed(chicken):
    return Breed.objects.create(species=chicken, name="Leghorn")


# --- Triggers ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_an_animals_number_never_changes(animal):
    refused(
        "UPDATE animals_animal SET number = 'AN-000099' WHERE id = %s",
        [animal.pk],
        match="number never changes",
    )
    with pytest.raises(IntegrityError, match="number never changes"), transaction.atomic():
        Animal.objects.filter(pk=animal.pk).update(number="AN-000099")
    with pytest.raises(IntegrityError, match="number never changes"), transaction.atomic():
        animal.number = "AN-000099"
        animal.save()
    refused(
        "UPDATE animals_animal SET (number, name) = ('AN-000099', 'Max') WHERE id = %s",
        [animal.pk],
        match="number never changes",
    )
    assert Animal.objects.get(pk=animal.pk).number == "AN-000001"


@pytest.mark.django_db
def test_an_animal_stays_with_its_client_organization(animal, clinic):
    other = Client.objects.create(name="Example Farm")
    refused(
        "UPDATE animals_animal SET client_id = %s WHERE id = %s",
        [other.pk, animal.pk],
        match="stays with the client organization",
    )
    with pytest.raises(IntegrityError, match="stays with"), transaction.atomic():
        Animal.objects.filter(pk=animal.pk).update(client=other)
    assert Animal.objects.get(pk=animal.pk).client_id == clinic.pk


@pytest.mark.django_db
def test_other_columns_of_an_animal_change_freely(animal):
    run(
        "UPDATE animals_animal SET name = 'Max', revision = 2, is_active = false WHERE id = %s",
        [animal.pk],
    )
    animal.refresh_from_db()
    assert (animal.name, animal.revision, animal.is_active) == ("Max", 2, False)
    # Setting the same number or client again is not a change.
    run(
        "UPDATE animals_animal SET number = number, client_id = client_id WHERE id = %s",
        [animal.pk],
    )


@pytest.mark.django_db
def test_a_breed_must_be_one_of_the_animals_species_on_update(animal, hen_breed, beagle):
    refused(
        "UPDATE animals_animal SET breed_id = %s WHERE id = %s",
        [hen_breed.pk, animal.pk],
        match="breed is one of its species",
    )
    with pytest.raises(IntegrityError, match="breed is one of its species"), transaction.atomic():
        Animal.objects.filter(pk=animal.pk).update(breed=hen_breed)
    run("UPDATE animals_animal SET breed_id = %s WHERE id = %s", [beagle.pk, animal.pk])
    animal.refresh_from_db()
    assert animal.breed_id == beagle.pk


@pytest.mark.django_db
def test_a_species_change_must_keep_the_breed_consistent(animal, beagle, chicken):
    Animal.objects.filter(pk=animal.pk).update(breed=beagle)
    refused(
        "UPDATE animals_animal SET species_id = %s WHERE id = %s",
        [chicken.pk, animal.pk],
        match="breed is one of its species",
    )
    run(
        "UPDATE animals_animal SET species_id = %s, breed_id = NULL WHERE id = %s",
        [chicken.pk, animal.pk],
    )
    animal.refresh_from_db()
    assert (animal.species_id, animal.breed_id) == (chicken.pk, None)


@pytest.mark.django_db
def test_a_breed_of_another_species_cannot_be_inserted_with_an_animal(clinic, dog, hen_breed):
    refused(
        INSERT_ANIMAL,
        ["AN-000010", clinic.pk, dog.pk, hen_breed.pk, "unknown"],
        match="breed is one of its species",
    )
    with pytest.raises(IntegrityError, match="breed is one of its species"), transaction.atomic():
        Animal.objects.create(number="AN-000011", client=clinic, species=dog, breed=hen_breed)
    assert not Animal.objects.exists()


@pytest.mark.django_db
def test_an_animal_of_the_right_breed_can_be_inserted_by_sql(clinic, dog, beagle):
    run(INSERT_ANIMAL, ["AN-000010", clinic.pk, dog.pk, beagle.pk, "unknown"])
    assert Animal.objects.get(number="AN-000010").breed == beagle


@pytest.mark.django_db
def test_an_animal_is_never_deleted(animal, identifier):
    refused("DELETE FROM animals_animal WHERE id = %s", [animal.pk], match="never deleted")
    refused("DELETE FROM animals_animal", match="never deleted")
    assert Animal.objects.filter(pk=animal.pk).exists()


@pytest.mark.django_db
def test_an_animal_with_no_identifiers_is_not_deleted_either(animal):
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        animal.delete()
    assert Animal.objects.count() == 1


@pytest.mark.django_db
def test_an_identifier_is_never_deleted(identifier):
    refused(
        "DELETE FROM animals_animalidentifier WHERE id = %s", [identifier.pk], match="never deleted"
    )
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        identifier.delete()
    assert AnimalIdentifier.objects.filter(pk=identifier.pk).exists()


@pytest.mark.django_db
def test_an_identifier_keeps_its_value_scheme_and_animal(identifier, clinic, dog):
    other = Animal.objects.create(number="AN-000002", client=clinic, species=dog)
    for sql, params in (
        ("UPDATE animals_animalidentifier SET value = '1' WHERE id = %s", [identifier.pk]),
        ("UPDATE animals_animalidentifier SET value = ' ' || value WHERE id = %s", [identifier.pk]),
        ("UPDATE animals_animalidentifier SET scheme = 'tattoo' WHERE id = %s", [identifier.pk]),
        (
            "UPDATE animals_animalidentifier SET animal_id = %s WHERE id = %s",
            [other.pk, identifier.pk],
        ),
    ):
        refused(sql, params, match="keeps its animal, scheme and value")
    with pytest.raises(IntegrityError, match="keeps its"), transaction.atomic():
        AnimalIdentifier.objects.filter(pk=identifier.pk).update(value="123456789")
    identifier.refresh_from_db()
    assert (identifier.animal_id, identifier.scheme, identifier.value) == (
        identifier.animal_id,
        "microchip",
        CHIP,
    )


@pytest.mark.django_db
def test_an_identifier_can_be_deactivated_and_reactivated_by_sql(identifier):
    run(
        "UPDATE animals_animalidentifier SET is_active = false, revision = revision + 1 "
        "WHERE id = %s",
        [identifier.pk],
    )
    identifier.refresh_from_db()
    assert (identifier.is_active, identifier.revision) == (False, 2)


# --- Check constraints ---------------------------------------------------------------------


def insert_identifier(animal, scheme, value):
    """A raw insert, supplying the matching key as a writer outside the application must: the
    database does not compute it (animals.models.identifier_key is the rule)."""
    run(
        "INSERT INTO animals_animalidentifier (animal_id, scheme, value, value_key, is_active, "
        "revision, created_at) VALUES (%s, %s, %s, %s, true, 1, now())",
        [animal.pk, scheme, value, identifier_key(value)],
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("scheme", "value", "constraint"),
    [
        ("ain", "84000345678901", "animal_identifier_ain_format"),
        ("ain", "8400034567890123", "animal_identifier_ain_format"),
        ("ain", "84000345678901X", "animal_identifier_ain_format"),
        ("ain", "840-003-456-789-012", "animal_identifier_ain_format"),
        ("microchip", "12345678", "animal_identifier_microchip_format"),
        ("microchip", "1234567890123456", "animal_identifier_microchip_format"),
        ("microchip", "98511200345678X", "animal_identifier_microchip_format"),
        ("ear_tag", "---", "animal_identifier_value"),
        ("ear_tag", "", "animal_identifier_value"),
        ("ear_tag", " T1", "animal_identifier_trimmed"),
        ("ear_tag", "T1 ", "animal_identifier_trimmed"),
        ("collar", "T1", "animal_identifier_scheme"),
    ],
)
def test_the_database_refuses_an_identifier_in_the_wrong_format(animal, scheme, value, constraint):
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        insert_identifier(animal, scheme, value)
    assert not AnimalIdentifier.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("scheme", "value"),
    [
        ("ain", "840003456789012"),
        ("ain", "840 003 456 789 012"),
        ("microchip", "123456789"),
        ("microchip", "985 112 003 456 789"),
        ("tattoo", "Left ear R3"),
    ],
)
def test_the_database_accepts_an_identifier_in_the_right_format(animal, scheme, value):
    insert_identifier(animal, scheme, value)
    stored = AnimalIdentifier.objects.get()
    assert stored.value == value
    assert stored.value_key.isalnum() and stored.value_key == identifier_key(value)


@pytest.mark.django_db
def test_the_value_key_is_written_by_every_save_and_raw_sql_is_not_checked_for_it(identifier):
    # The key is the application's rule, written from the value on every save; by design the
    # database does not classify Unicode, so a raw write may store a key that does not match.
    assert identifier.value_key == CHIP
    run("UPDATE animals_animalidentifier SET value_key = 'x' WHERE id = %s", [identifier.pk])
    identifier.refresh_from_db()
    assert identifier.value_key == "x"
    identifier.save()
    identifier.refresh_from_db()
    assert identifier.value_key == CHIP
    with pytest.raises(IntegrityError, match="animal_identifier_value"), transaction.atomic():
        run("UPDATE animals_animalidentifier SET value_key = '' WHERE id = %s", [identifier.pk])


@pytest.mark.django_db
def test_the_same_active_identifier_twice_on_one_animal_is_refused(animal):
    insert_identifier(animal, "microchip", CHIP)
    with pytest.raises(IntegrityError, match="animal_identifier_active"), transaction.atomic():
        insert_identifier(animal, "microchip", "985 112 003 456 789")
    insert_identifier(animal, "tattoo", CHIP)  # another scheme
    run("UPDATE animals_animalidentifier SET is_active = false WHERE scheme = 'microchip'")
    insert_identifier(animal, "microchip", CHIP)  # the first one is inactive now
    assert AnimalIdentifier.objects.count() == 3


@pytest.mark.django_db
@pytest.mark.parametrize(
    "number", ["X-000001", "AN-1", "AN-00001", "an-000001", "AN-0000A1", "", "AN-000001 "]
)
def test_an_animal_number_must_be_an_and_six_or_more_digits(clinic, dog, number):
    with pytest.raises(IntegrityError, match="animal_number_format"), transaction.atomic():
        run(INSERT_ANIMAL, [number, clinic.pk, dog.pk, None, "unknown"])


@pytest.mark.django_db
@pytest.mark.parametrize("number", ["AN-000001", "AN-1234567", "AN-999999999"])
def test_an_animal_number_with_six_or_more_digits_is_accepted(clinic, dog, number):
    run(INSERT_ANIMAL, [number, clinic.pk, dog.pk, None, "unknown"])
    assert Animal.objects.get().number == number


@pytest.mark.django_db
def test_the_database_refuses_a_sex_that_is_not_a_value(clinic, dog):
    with pytest.raises(IntegrityError, match="animal_sex_value"), transaction.atomic():
        run(INSERT_ANIMAL, ["AN-000001", clinic.pk, dog.pk, None, "gelding"])


@pytest.mark.django_db
def test_the_database_refuses_both_a_birth_date_and_an_estimated_age(animal):
    with pytest.raises(IntegrityError, match="animal_age_one_way"), transaction.atomic():
        run(
            "UPDATE animals_animal SET birth_date = '2020-01-01', estimated_age_value = 2, "
            "estimated_age_unit = 'years', estimated_age_given_on = '2024-01-01' WHERE id = %s",
            [animal.pk],
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "estimated_age_value = 2",
        "estimated_age_value = 2, estimated_age_unit = 'years'",
        "estimated_age_unit = 'years'",
        "estimated_age_given_on = '2024-01-01'",
        "estimated_age_value = -1, estimated_age_unit = 'years', "
        "estimated_age_given_on = '2024-01-01'",
        "estimated_age_value = 2, estimated_age_unit = 'fortnights', "
        "estimated_age_given_on = '2024-01-01'",
    ],
)
def test_the_database_refuses_an_incomplete_estimated_age(animal, assignment):
    with pytest.raises(IntegrityError, match="animal_estimated_age_complete"), transaction.atomic():
        run(f"UPDATE animals_animal SET {assignment} WHERE id = %s", [animal.pk])


@pytest.mark.django_db
def test_the_database_refuses_a_breed_and_a_breed_as_written_together(animal, beagle):
    with pytest.raises(IntegrityError, match="animal_breed_one_way"), transaction.atomic():
        run(
            "UPDATE animals_animal SET breed_id = %s, breed_text = 'Beagle cross' WHERE id = %s",
            [beagle.pk, animal.pk],
        )


@pytest.mark.django_db
def test_an_animal_number_is_unique(animal, clinic, dog):
    with pytest.raises(IntegrityError, match="number"), transaction.atomic():
        run(INSERT_ANIMAL, ["AN-000001", clinic.pk, dog.pk, None, "unknown"])


# --- The counter -------------------------------------------------------------------------------


@pytest.fixture
def counter(db):
    with connection.cursor() as cursor:
        cursor.execute("INSERT INTO animals_animalnumbercounter (key, last) VALUES ('', 5)")
    return AnimalNumberCounter.objects.get(key="")


@pytest.mark.django_db
def test_the_counter_only_grows(counter):
    refused(
        "UPDATE animals_animalnumbercounter SET last = last - 1 WHERE id = %s",
        [counter.pk],
        match="only grows",
    )
    refused("UPDATE animals_animalnumbercounter SET last = 0", match="only grows")
    with pytest.raises(IntegrityError, match="only grows"), transaction.atomic():
        AnimalNumberCounter.objects.filter(pk=counter.pk).update(last=1)
    run("UPDATE animals_animalnumbercounter SET last = last WHERE id = %s", [counter.pk])
    run("UPDATE animals_animalnumbercounter SET last = last + 1 WHERE id = %s", [counter.pk])
    counter.refresh_from_db()
    assert counter.last == 6


@pytest.mark.django_db
def test_the_counters_key_never_changes(counter):
    refused(
        "UPDATE animals_animalnumbercounter SET key = '2026' WHERE id = %s",
        [counter.pk],
        match="only grows",
    )


@pytest.mark.django_db
def test_the_counter_is_never_deleted(counter):
    refused("DELETE FROM animals_animalnumbercounter", match="never deleted")
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        counter.delete()
    assert AnimalNumberCounter.objects.get().last == 5


@pytest.mark.django_db
def test_the_next_number_continues_from_the_counter(counter, clinic, dog, make_user):
    actor = make_user("cs", "client_services")
    animal = create_animal(actor=actor, client_id=clinic.pk, species=dog)
    assert animal.number == "AN-000006"
    assert AnimalNumberCounter.objects.get().last == 6


# --- Concurrency -------------------------------------------------------------------------------


def other_thread(pool, function):
    def call():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(call)


def blocked(future, seconds=0.6):
    time.sleep(seconds)
    return not future.done()


@pytest.mark.django_db(transaction=True)
def test_an_animal_created_while_another_is_being_saved_waits_and_takes_the_next_number(
    make_user,
):
    actor = make_user("cs", "client_services")
    clinic = Client.objects.create(name="Example Clinic")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    locked, release = threading.Event(), threading.Event()

    def first():
        with transaction.atomic():
            animal = create_animal(actor=actor, client_id=clinic.pk, species=dog)
            locked.set()
            assert release.wait(15)
            return animal.number

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, first)
        assert locked.wait(15)
        two = other_thread(
            pool, lambda: create_animal(actor=actor, client_id=clinic.pk, species=dog).number
        )
        assert blocked(two)  # waits for the number counter, held by the first save
        release.set()
        assert one.result(15) == "AN-000001"
        assert two.result(15) == "AN-000002"
    assert sorted(Animal.objects.values_list("number", flat=True)) == ["AN-000001", "AN-000002"]


@pytest.mark.django_db(transaction=True)
def test_a_save_that_rolls_back_gives_its_number_to_the_one_that_waited(make_user):
    actor = make_user("cs", "client_services")
    clinic = Client.objects.create(name="Example Clinic")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    locked, release = threading.Event(), threading.Event()

    def failing():
        with transaction.atomic():
            create_animal(actor=actor, client_id=clinic.pk, species=dog)
            locked.set()
            assert release.wait(15)
            raise RuntimeError("the caller's other work failed")

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, failing)
        assert locked.wait(15)
        two = other_thread(
            pool, lambda: create_animal(actor=actor, client_id=clinic.pk, species=dog).number
        )
        assert blocked(two)
        release.set()
        with pytest.raises(RuntimeError):
            one.result(15)
        assert two.result(15) == "AN-000001"
    assert list(Animal.objects.values_list("number", flat=True)) == ["AN-000001"]


@pytest.mark.django_db(transaction=True)
def test_many_animals_created_at_once_get_distinct_consecutive_numbers(make_user):
    actors = [make_user(f"cs{n}", "client_services") for n in range(4)]
    clinics = [Client.objects.create(name=f"Example Clinic {n}") for n in range(2)]
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    start = threading.Barrier(8)

    def worker(n):
        start.wait(15)
        return [
            create_animal(
                actor=actors[n % 4],
                client_id=clinics[n % 2].pk,
                species=dog,
                identifiers=[("ear_tag", f"W{n}-{i}")],
            ).number
            for i in range(4)
        ]

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [other_thread(pool, lambda n=n: worker(n)) for n in range(8)]
        numbers = [number for future in futures for number in future.result(60)]
    expected = [f"AN-{n:06d}" for n in range(1, 33)]
    assert sorted(numbers) == expected
    assert sorted(Animal.objects.values_list("number", flat=True)) == expected
    assert AnimalNumberCounter.objects.get().last == 32
    assert AnimalIdentifier.objects.count() == 32


def two_animals(make_user):
    actor = make_user("cs", "client_services")
    clinic = Client.objects.create(name="Example Clinic")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    first = create_animal(actor=actor, client_id=clinic.pk, species=dog, name="First")
    second = create_animal(actor=actor, client_id=clinic.pk, species=dog, name="Second")
    return actor, clinic, dog, first, second


@pytest.mark.django_db(transaction=True)
def test_the_same_identifier_added_at_once_to_two_animals_of_one_organization(make_user):
    actor, _clinic, _dog, first, second = two_animals(make_user)
    locked, release = threading.Event(), threading.Event()

    def add_first():
        with transaction.atomic():
            add_identifier(actor=actor, animal_id=first.pk, scheme="microchip", value=CHIP)
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, add_first)
        assert locked.wait(15)
        two = other_thread(
            pool,
            lambda: add_identifier(
                actor=actor, animal_id=second.pk, scheme="microchip", value="985 112 003 456 789"
            ),
        )
        assert blocked(two)  # waits for the organization's identifier lock
        release.set()
        one.result(15)
        with pytest.raises(DuplicateIdentifier) as refused_duplicate:
            two.result(15)
    assert refused_duplicate.value.holders == {("microchip", "985 112 003 456 789"): [first]}
    assert list(AnimalIdentifier.objects.values_list("animal_id", flat=True)) == [first.pk]


@pytest.mark.django_db(transaction=True)
def test_the_second_of_two_concurrent_identical_identifiers_saves_once_confirmed(make_user):
    actor, _clinic, _dog, first, second = two_animals(make_user)
    locked, release = threading.Event(), threading.Event()

    def add_first():
        with transaction.atomic():
            add_identifier(actor=actor, animal_id=first.pk, scheme="microchip", value=CHIP)
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, add_first)
        assert locked.wait(15)
        two = other_thread(
            pool,
            lambda: confirmed(
                lambda **c: add_identifier(
                    actor=actor, animal_id=second.pk, scheme="microchip", value=CHIP, **c
                )
            ),
        )
        assert blocked(two)
        release.set()
        one.result(15)
        two.result(15)
    assert AnimalIdentifier.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_an_animal_created_with_an_identifier_waits_for_the_same_identifier_being_added(make_user):
    actor, clinic, dog, first, _second = two_animals(make_user)
    locked, release = threading.Event(), threading.Event()

    def add_first():
        with transaction.atomic():
            add_identifier(actor=actor, animal_id=first.pk, scheme="ear_tag", value="T1")
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, add_first)
        assert locked.wait(15)
        two = other_thread(
            pool,
            lambda: create_animal(
                actor=actor, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "t 1")]
            ),
        )
        assert blocked(two)
        release.set()
        one.result(15)
        with pytest.raises(DuplicateIdentifier):
            two.result(15)
    assert Animal.objects.count() == 2  # the refused create took no number
    assert AnimalNumberCounter.objects.get().last == 2


@pytest.mark.django_db(transaction=True)
def test_the_same_identifier_in_two_organizations_does_not_wait(make_user):
    actor, clinic, dog, first, _second = two_animals(make_user)
    farm = Client.objects.create(name="Example Farm")
    elsewhere = create_animal(actor=actor, client_id=farm.pk, species=dog)
    locked, release = threading.Event(), threading.Event()

    def add_first():
        with transaction.atomic():
            add_identifier(actor=actor, animal_id=first.pk, scheme="microchip", value=CHIP)
            locked.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, add_first)
        assert locked.wait(15)
        two = other_thread(
            pool,
            lambda: add_identifier(
                actor=actor, animal_id=elsewhere.pk, scheme="microchip", value=CHIP
            ),
        )
        two.result(15)  # another organization's identifier lock: no wait, no duplicate
        release.set()
        one.result(15)
    assert AnimalIdentifier.objects.count() == 2
