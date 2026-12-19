"""Check animal record identity and migration behavior on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Breed, Species
from animals.services import create_animal
from animals.tests.test_review_animal_migrations import demo_env as demo_env
from animals.tests.test_review_animal_migrations import seed_state
from animals.tests.test_review_animal_rules import execute, refused
from core import demo, seeding
from core.models import AuditEvent, Lab


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


PREVIOUS = "0002_database_rules"
TABLES = "0003_animals_and_identifiers"
RULES = "0004_animal_database_rules"
LATEST = "0005_species_and_breed_keep_their_ids"


def migrate(target):
    executor = MigrationExecutor(connection)
    if target == LATEST:
        # Every app forward again: unapplying animals also unapplies the test catalog's
        # migrations that depend on it (empty, they unapply), and those must come back too.
        executor.migrate(executor.loader.graph.leaf_nodes())
    else:
        executor.migrate([("animals", target)])


def applied_animal_migrations():
    return {
        name
        for app, name in MigrationExecutor(connection).loader.applied_migrations
        if app == "animals"
    }


def rows(*models):
    return [list(model.objects.order_by("pk").values()) for model in models]


def audit_creation(keeper, record, action):
    return AuditEvent.objects.create(
        actor=keeper,
        action=action,
        object_type=record._meta.label_lower,
        object_id=str(record.pk),
        after={"id": record.pk},
    )


def write_id(record, path, new_id):
    quote = connection.ops.quote_name
    table = quote(record._meta.db_table)
    if path == "update":
        sql = f"UPDATE {table} SET id = %s WHERE id = %s"
        params = [new_id, record.pk]
    elif path == "upsert":
        columns = ", ".join(
            quote(field.column) for field in record._meta.concrete_fields if not field.generated
        )
        sql = (
            f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {table} WHERE id = %s "
            "ON CONFLICT (id) DO UPDATE SET id = %s"
        )
        params = [record.pk, new_id]
    else:
        sql = (
            f"MERGE INTO {table} AS record USING (VALUES (%s::bigint)) AS source(id) "
            "ON record.id = source.id WHEN MATCHED THEN UPDATE SET id = %s"
        )
        params = [record.pk, new_id]
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        assert cursor.rowcount == 1


@pytest.mark.django_db
@pytest.mark.parametrize("model", ["species", "breed", "animal", "identifier"])
@pytest.mark.parametrize("path", ["update", "upsert", "merge"])
def test_sql_primary_key_changes_are_refused_by_the_history_guard(
    keeper, clinic, dog, chicken, beagle, model, path
):
    animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
    tagged = Animal.objects.create(number="AN-000002", client=clinic, species=dog)
    tag = AnimalIdentifier.objects.create(animal=tagged, scheme="ear_tag", value="Bay 15")
    record, action = {
        "species": (chicken, "species.created"),
        "breed": (beagle, "breed.created"),
        "animal": (animal, "animal.created"),
        "identifier": (tag, "animal_identifier.added"),
    }[model]
    audit_creation(keeper, record, action)
    # No dependent row references the chosen record. A foreign key cannot mask a missing guard.
    before = rows(type(record), AuditEvent)
    write_id(record, path, record.pk)
    with pytest.raises(IntegrityError, match="keeps its id"), transaction.atomic():
        write_id(record, path, record.pk + 1000)
    assert rows(type(record), AuditEvent) == before


def taxonomy_triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname, pg_get_triggerdef(oid), pg_get_functiondef(tgfoid) "
            "FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid IN ('animals_species'::regclass, 'animals_breed'::regclass) "
            "ORDER BY tgname"
        )
        return cursor.fetchall()


@pytest.mark.django_db(transaction=True)
def test_species_and_breed_recorded_at_0002_survive_upgrade_to_0005(keeper):
    try:
        migrate(PREVIOUS)
        state = MigrationExecutor(connection).loader.project_state([("animals", PREVIOUS)])
        species = state.apps.get_model("animals", "Species").objects.create(
            code="DOG", common_name="Dog", group="canine"
        )
        breed = state.apps.get_model("animals", "Breed").objects.create(
            species=species, name="Beagle", code="BEAGLE"
        )
        audit_creation(keeper, species, "species.created")
        audit_creation(keeper, breed, "breed.created")
        before = rows(Species, Breed, AuditEvent)
        migrate(LATEST)
        assert {TABLES, RULES, LATEST} <= applied_animal_migrations()
        assert rows(Species, Breed, AuditEvent) == before
        assert not Animal.objects.exists()
        assert not AnimalIdentifier.objects.exists()
        assert not AnimalNumberCounter.objects.exists()
    finally:
        migrate(LATEST)


@pytest.mark.django_db(transaction=True)
def test_populated_0004_upgrades_and_0005_reverse_restores_original_taxonomy_rules(
    keeper, clinic, dog, chicken, beagle
):
    # Round two, ruling 3: unapplying 0005 refuses while animals or their history exist, so the
    # reverse that restores 0002's rules is checked with species and breeds only, and then
    # refused once an animal is recorded.
    try:
        migrate(RULES)
        old_triggers = taxonomy_triggers()
        assert len(old_triggers) == 4
        unused_breed = Breed.objects.create(species=dog, name="Synthetic cross", code="CROSS")
        for record, action in ((chicken, "species.created"), (unused_breed, "breed.created")):
            audit_creation(keeper, record, action)
        models = (Species, Breed, Animal, AnimalIdentifier, AnimalNumberCounter, AuditEvent)
        before = rows(*models)

        migrate(LATEST)
        assert rows(*models) == before
        assert taxonomy_triggers() != old_triggers
        for record in (chicken, unused_breed):
            with pytest.raises(IntegrityError, match="keeps its id"), transaction.atomic():
                write_id(record, "update", record.pk + 1000)

        migrate(RULES)
        assert LATEST not in applied_animal_migrations()
        assert taxonomy_triggers() == old_triggers
        assert rows(*models) == before
        for record in (chicken, unused_breed):
            with transaction.atomic():
                write_id(record, "update", record.pk + 1000)
                record.pk += 1000
                write_id(record, "update", record.pk - 1000)
                record.pk -= 1000
        refused(
            "UPDATE animals_breed SET code = 'OTHER' WHERE id = %s",
            [unused_breed.pk],
            "code never changes",
        )
        refused(
            "UPDATE animals_breed SET species_id = %s WHERE id = %s",
            [chicken.pk, unused_breed.pk],
            "stays with the species",
        )
        refused(
            "UPDATE animals_species SET code = 'BIRD' WHERE id = %s",
            [chicken.pk],
            "code never changes",
        )
        assert rows(*models) == before

        migrate(LATEST)
        animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog, breed=beagle)
        tag = AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="Ø-17/b")
        AnimalNumberCounter.objects.create(key="", last=1)
        audit_creation(keeper, animal, "animal.created")
        audit_creation(keeper, tag, "animal_identifier.added")
        before = rows(*models)
        new_triggers = taxonomy_triggers()
        with pytest.raises(DatabaseError, match="Refusing to unapply animals.0005: 1 animals"):
            migrate(RULES)
        assert LATEST in applied_animal_migrations()
        assert taxonomy_triggers() == new_triggers
        assert rows(*models) == before
    finally:
        migrate(LATEST)
    assert rows(*models) == before


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("path", ["zero", "0002", "stepwise"])
@pytest.mark.parametrize("data", ["animal_only", "identifier_history_only"])
def test_refused_reverse_preserves_rows_and_can_reapply_rules(keeper, clinic, dog, path, data):
    if data == "animal_only":
        animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
        expected = "1 animals, 0 identifiers and 0 audit events"
    else:
        AuditEvent.objects.create(
            actor=keeper,
            action="animal_identifier.added",
            object_type="animals.animalidentifier",
            object_id="41",
        )
        expected = "0 animals, 0 identifiers and 1 audit events"
    models = (Species, Breed, Animal, AnimalIdentifier, AnimalNumberCounter, AuditEvent)
    before = rows(*models)
    try:
        # Round two, ruling 3: 0005 and 0004 refuse like 0003, so every path down stops at the
        # first step (0005) with every rule still applied.
        target = {"zero": None, "0002": PREVIOUS, "stepwise": RULES}[path]
        with pytest.raises(DatabaseError, match=f"Refusing to unapply animals.0005: {expected}"):
            migrate(target)
        assert {TABLES, RULES, LATEST} <= applied_animal_migrations()
        assert rows(*models) == before
    finally:
        migrate(LATEST)
    assert {RULES, LATEST} <= applied_animal_migrations()
    assert rows(*models) == before
    if data == "animal_only":
        with pytest.raises(IntegrityError, match="keeps its id"), transaction.atomic():
            write_id(animal, "update", animal.pk + 1000)


@pytest.mark.django_db(transaction=True)
def test_service_history_blocks_rollback_after_truncating_animal_and_identifier_tables(
    keeper, clinic, dog
):
    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "Bay 15")]
    )
    identifier = animal.identifiers.get()
    history = rows(AuditEvent)
    assert set(AuditEvent.objects.values_list("action", "object_type", "object_id")) == {
        ("animal.created", "animals.animal", str(animal.pk)),
        ("animal_identifier.added", "animals.animalidentifier", str(identifier.pk)),
    }
    # CASCADE: accession subjects (accessions, empty here) refer to animals.
    execute("TRUNCATE animals_animalidentifier, animals_animal RESTART IDENTITY CASCADE")
    assert not Animal.objects.exists() and not AnimalIdentifier.objects.exists()
    try:
        with pytest.raises(
            DatabaseError,
            match="Refusing to unapply animals.0005: 0 animals, 0 identifiers and 2 audit events",
        ):
            migrate(PREVIOUS)
        assert TABLES in applied_animal_migrations()
        assert rows(AuditEvent) == history
    finally:
        migrate(LATEST)
    assert rows(AuditEvent) == history


@pytest.mark.django_db(transaction=True)
def test_sealed_demo_reset_requires_recovery_after_refused_rollback(demo_env, monkeypatch):
    # The demonstration without its reference intervals and results, here and in the reset
    # below: seeded, their own guards (catalog.0006, results.0002) would refuse first. Without
    # them those migrations unapply (empty) and one of the guards named below refuses;
    # migrate(LATEST) applies them again.
    from catalog import demo_intervals
    from results import seed as results_seed

    monkeypatch.setattr("catalog.demo_methods.seed_methods", lambda ctx: None)
    monkeypatch.setattr(demo_intervals, "seed_reference_intervals", lambda ctx: None)
    # Orders, turnaround records, staff authorizations and the later export target have their
    # own rollback guards.
    guarded = {"accessions", "turnaround", "authorizations", "exports"}
    monkeypatch.setattr(
        seeding, "SEED_APPS", tuple(app for app in seeding.SEED_APPS if app not in guarded)
    )
    monkeypatch.setattr(results_seed, "seed_records", lambda ctx: None)
    call_command("seed_demo", verbosity=0)
    baseline = seed_state()
    history = rows(AuditEvent)
    old_event = AuditEvent.objects.filter(object_type="animals.animal").first()
    assert old_event is not None
    try:
        # Round two, ruling 3: the refusal stops at 0005, so nothing was unapplied and the reset
        # needs no recovery first. With the test catalog (whose tables name species) seeded, its
        # own guard on 0004 refuses first, the same way, before anything is unapplied.
        with pytest.raises(
            DatabaseError,
            match=r"Refusing to unapply animals\.0005|catalog\.0004_test_catalog_rules cannot be",
        ):
            migrate(None)
        assert {TABLES, RULES, LATEST} <= applied_animal_migrations()
        assert seed_state() == baseline
        assert rows(AuditEvent) == history
    finally:
        migrate(LATEST)
    call_command("reset_demo", interactive=False, verbosity=0)
    assert seed_state() == baseline
    assert not AuditEvent.objects.filter(pk=old_event.pk).exists()
    assert demo.is_sealed(Lab.objects.get())


def migrate_during_write(target, write):
    """Commit a pending write once PostgreSQL shows that migration is waiting on it."""
    migrating_pid = Queue()

    def migrate_in_background():
        backend = connections["default"]
        try:
            with backend.cursor() as cursor:
                cursor.execute("SET lock_timeout = '8s'")
                cursor.execute("SET statement_timeout = '12s'")
                cursor.execute("SELECT pg_backend_pid()")
                migrating_pid.put(cursor.fetchone()[0])
            migrate(target)
        finally:
            backend.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic(), connection.cursor() as cursor:
            write()
            cursor.execute("SELECT pg_backend_pid()")
            writer_pid = cursor.fetchone()[0]
            migration = pool.submit(migrate_in_background)
            migration_pid = migrating_pid.get(timeout=5)
            deadline = monotonic() + 5
            while monotonic() < deadline:
                cursor.execute("SELECT %s = ANY(pg_blocking_pids(%s))", [writer_pid, migration_pid])
                if cursor.fetchone()[0]:
                    break
                assert not migration.done(), "Migration ended while the writer held its lock"
                sleep(0.01)
            else:
                pytest.fail("PostgreSQL did not report the writer blocking the migration")
        return migration.exception(timeout=15)


@pytest.mark.django_db(transaction=True)
def test_0004_checks_a_mismatched_breed_committed_while_migration_waits(clinic, chicken, beagle):
    migrate(TABLES)

    def write_animal():
        Animal.objects.create(number="AN-000001", client=clinic, species=chicken, breed=beagle)

    try:
        error = migrate_during_write(RULES, write_animal)
        assert Animal.objects.get().breed_id == beagle.pk
        assert isinstance(error, IntegrityError), (
            f"0004 should refuse the committed mismatch. Applied: "
            f"{RULES in applied_animal_migrations()}. Migration exception: {error!r}."
        )
        assert "1 animals have a breed of another species" in str(error)
        assert RULES not in applied_animal_migrations()
    finally:
        Animal.objects.filter(number="AN-000001").update(breed=None)
        migrate(LATEST)
    assert Animal.objects.get().breed_id is None


@pytest.mark.django_db(transaction=True)
def test_0003_reverse_refuses_an_animal_committed_while_migration_waits(keeper, clinic, dog):
    migrate(TABLES)

    def write_animal_and_history():
        animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
        audit_creation(keeper, animal, "animal.created")

    try:
        error = migrate_during_write(PREVIOUS, write_animal_and_history)
        event = AuditEvent.objects.get(action="animal.created")
        table_exists = Animal._meta.db_table in connection.introspection.table_names()
        assert isinstance(error, DatabaseError), (
            f"0003 reverse should refuse the committed animal. Applied: "
            f"{TABLES in applied_animal_migrations()}. Animal table exists: {table_exists}. "
            f"Audit history remains for animal {event.object_id}. Migration exception: {error!r}."
        )
        assert "Refusing to unapply animals.0003" in str(error)
        assert TABLES in applied_animal_migrations()
        assert table_exists
        assert Animal.objects.get().pk == int(event.object_id)
    finally:
        migrate(LATEST)
