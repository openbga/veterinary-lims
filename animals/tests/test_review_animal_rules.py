"""Exercise PostgreSQL's animal record rules through independent write paths."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Breed
from clients.models import Client
from core.audit import record_event
from core.models import AuditEvent

pytestmark = pytest.mark.django_db

INSERT_ANIMAL = (
    "INSERT INTO animals_animal (number, client_id, species_id, breed_id, name, breed_text, "
    "sex, estimated_age_unit, markings, owner_name, is_active, revision, created_at) "
    "VALUES (%s, %s, %s, %s, '', '', 'unknown', '', '', '', true, 1, now())"
)


@pytest.fixture
def animal(clinic, dog, beagle):
    return Animal.objects.create(number="AN-000001", client=clinic, species=dog, breed=beagle)


@pytest.fixture
def identifier(animal):
    return AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="North 21")


@pytest.fixture
def counter():
    return AnimalNumberCounter.objects.create(key="", last=6)


def execute(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


def refused(sql, params, match):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        execute(sql, params)


def test_queryset_update_cannot_reassign_or_reclassify_an_identifier(identifier, clinic, dog):
    other = Animal.objects.create(number="AN-000002", client=clinic, species=dog)
    row = AnimalIdentifier.objects.filter(pk=identifier.pk)
    for changes in ({"animal_id": other.pk}, {"scheme": "tattoo"}):
        with pytest.raises(IntegrityError, match="keeps its animal, scheme and value"):
            with transaction.atomic():
                row.update(**changes)

    assert row.values_list("animal_id", "scheme", "value").get() == (
        identifier.animal_id,
        "ear_tag",
        "North 21",
    )


def test_raw_multirow_insert_is_atomic_when_a_breed_has_the_wrong_species(
    clinic, dog, beagle, chicken
):
    refused(
        INSERT_ANIMAL + ", (%s, %s, %s, %s, '', '', 'unknown', '', '', '', true, 1, now())",
        ["AN-000001", clinic.pk, dog.pk, beagle.pk, "AN-000002", clinic.pk, chicken.pk, beagle.pk],
        "breed is one of its species",
    )
    assert not Animal.objects.exists()


def test_raw_delete_cannot_remove_inactive_animals_or_identifiers(animal, identifier):
    for table, record in (("animals_animal", animal), ("animals_animalidentifier", identifier)):
        execute(f"UPDATE {table} SET is_active = false WHERE id = %s", [record.pk])
        refused(f"DELETE FROM {table} WHERE id = %s", [record.pk], "never deleted")
        record.refresh_from_db()
        assert not record.is_active


@pytest.mark.parametrize("write_path", ["upsert", "merge"])
def test_animal_update_paths_preserve_number_client_and_breed(animal, chicken, write_path):
    other_client = Client.objects.create(name="Example Farm")
    other_breed = Breed.objects.create(species=chicken, name="Leghorn")
    if write_path == "upsert":
        sql = INSERT_ANIMAL + " ON CONFLICT (number) DO UPDATE SET "
        params = [animal.number, animal.client_id, animal.species_id, animal.breed_id]
    else:
        sql = (
            "MERGE INTO animals_animal AS record USING (VALUES (%s::bigint)) AS source(id) "
            "ON record.id = source.id WHEN MATCHED THEN UPDATE SET "
        )
        params = [animal.pk]

    for assignment, value, match in (
        ("number = %s", "AN-000009", "number never changes"),
        ("client_id = %s", other_client.pk, "stays with the client organization"),
        ("breed_id = %s", other_breed.pk, "breed is one of its species"),
        ("species_id = %s", chicken.pk, "breed is one of its species"),
    ):
        refused(sql + assignment, [*params, value], match)

    stored = Animal.objects.get()
    assert (stored.number, stored.client_id, stored.species_id, stored.breed_id) == (
        animal.number,
        animal.client_id,
        animal.species_id,
        animal.breed_id,
    )


def test_merge_checks_breed_species_when_inserting(clinic, dog, beagle, chicken):
    sql = (
        "MERGE INTO animals_animal AS record "
        "USING (VALUES (%s::varchar, %s::bigint, %s::bigint, %s::bigint)) "
        "AS source(number, client_id, species_id, breed_id) ON record.number = source.number "
        "WHEN NOT MATCHED THEN INSERT (number, client_id, species_id, breed_id, name, breed_text, "
        "sex, estimated_age_unit, markings, owner_name, is_active, revision, created_at) "
        "VALUES (source.number, source.client_id, source.species_id, source.breed_id, "
        "'', '', 'unknown', '', '', '', true, 1, now())"
    )
    execute(sql, ["AN-000001", clinic.pk, dog.pk, beagle.pk])
    refused(
        sql,
        ["AN-000002", clinic.pk, chicken.pk, beagle.pk],
        "breed is one of its species",
    )
    assert Animal.objects.values_list("number", "breed_id").get() == ("AN-000001", beagle.pk)


@pytest.mark.parametrize("write_path", ["upsert", "merge"])
def test_identifier_update_paths_preserve_animal_scheme_and_written_value(
    identifier, clinic, dog, write_path
):
    other = Animal.objects.create(number="AN-000002", client=clinic, species=dog)
    if write_path == "upsert":
        sql = (
            "INSERT INTO animals_animalidentifier (id, animal_id, scheme, value, value_key, "
            "is_active, revision, created_at) VALUES (%s, %s, %s, %s, %s, false, 1, now()) "
            "ON CONFLICT (id) DO UPDATE SET "
        )
        # Round two, ruling 1: a raw writer supplies the matching key (the application's rule).
        params = [
            identifier.pk,
            identifier.animal_id,
            identifier.scheme,
            identifier.value,
            identifier.value_key,
        ]
    else:
        sql = (
            "MERGE INTO animals_animalidentifier AS record "
            "USING (VALUES (%s::bigint)) AS source(id) "
            "ON record.id = source.id WHEN MATCHED THEN UPDATE SET "
        )
        params = [identifier.pk]
    for assignment, value in (
        ("animal_id = %s", other.pk),
        ("scheme = %s", "tattoo"),
        ("value = %s", "NORTH-21"),
    ):
        refused(sql + assignment, [*params, value], "keeps its animal, scheme and value")

    stored = AnimalIdentifier.objects.get()
    assert (stored.animal_id, stored.scheme, stored.value, stored.value_key) == (
        identifier.animal_id,
        "ear_tag",
        "North 21",
        "north21",  # round two, ruling 1: the key is case-folded
    )


def test_merge_cannot_delete_animal_records_or_the_counter(animal, identifier, counter):
    for record in (animal, identifier, counter):
        table = connection.ops.quote_name(record._meta.db_table)
        refused(
            f"MERGE INTO {table} AS record USING (VALUES (%s::bigint)) AS source(id) "
            "ON record.id = source.id WHEN MATCHED THEN DELETE",
            [record.pk],
            "never deleted",
        )
        record.refresh_from_db()


def test_counter_can_stay_the_same_or_increase_through_upsert_and_merge(counter):
    upsert = (
        "INSERT INTO animals_animalnumbercounter (key, last) VALUES (%s, %s) "
        "ON CONFLICT (key) DO UPDATE SET last = EXCLUDED.last"
    )
    merge = (
        "MERGE INTO animals_animalnumbercounter AS record "
        "USING (VALUES (%s::varchar, %s::bigint)) AS source(key, last) "
        "ON record.key = source.key WHEN MATCHED THEN UPDATE SET last = source.last"
    )
    for sql in (upsert, merge):
        refused(sql, [counter.key, counter.last - 1], "counter only grows")
        execute(sql, [counter.key, counter.last])
        execute(sql, [counter.key, counter.last + 1])
        previous_last = counter.last
        counter.refresh_from_db()
        assert counter.last == previous_last + 1


def test_counter_key_cannot_change_through_queryset_update_or_upsert(counter):
    with pytest.raises(IntegrityError, match="counter only grows"), transaction.atomic():
        AnimalNumberCounter.objects.filter(pk=counter.pk).update(key="example")
    refused(
        "INSERT INTO animals_animalnumbercounter (key, last) VALUES (%s, %s) "
        "ON CONFLICT (key) DO UPDATE SET key = 'example', last = EXCLUDED.last",
        [counter.key, counter.last + 1],
        "counter only grows",
    )
    assert AnimalNumberCounter.objects.values_list("key", "last").get() == ("", 6)


@pytest.mark.parametrize(
    ("record_fixture", "action"),
    [("animal", "animal.created"), ("identifier", "animal_identifier.added")],
)
def test_a_record_keeps_the_primary_key_used_to_find_its_history(
    request, keeper, record_fixture, action
):
    record = request.getfixturevalue(record_fixture)
    record_event(actor=keeper, obj=record, action=action)
    objects = type(record).objects

    with pytest.raises(IntegrityError), transaction.atomic():
        objects.filter(id=record.id).update(id=record.id + 1000)

    assert objects.filter(id=record.id).exists()
    assert AuditEvent.objects.filter(
        object_type=record._meta.label_lower, object_id=str(record.id), action=action
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_upgrade_validates_breed_species_on_existing_animals(clinic, chicken, beagle):
    before = ("animals", "0003_animals_and_identifiers")
    rules = ("animals", "0004_animal_database_rules")
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    executor.migrate([before])
    try:
        execute(INSERT_ANIMAL, ["AN-000001", clinic.pk, chicken.pk, beagle.pk])
        record = Animal.objects.get(number="AN-000001")
        try:
            MigrationExecutor(connection).migrate(latest)
        except IntegrityError:
            assert rules not in MigrationExecutor(connection).loader.applied_migrations
            record.refresh_from_db()
            assert record.breed_id == beagle.pk
        else:
            record.refresh_from_db()
            assert record.breed_id is None or record.breed.species_id == record.species_id
    finally:
        executor = MigrationExecutor(connection)
        if rules not in executor.loader.applied_migrations:
            Animal.objects.filter(number="AN-000001").update(breed=None)
            executor.migrate(latest)
