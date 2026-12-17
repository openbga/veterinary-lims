"""Exercise the animal migration guards through PostgreSQL and Django's migrator."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep

import pytest
from django.db import IntegrityError, OperationalError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter, Breed, Species
from animals.services import create_animal
from animals.tests.test_round2_animal_migrations import (
    LATEST,
    PREVIOUS,
    RULES,
    TABLES,
    applied_animal_migrations,
    audit_creation,
    migrate,
    rows,
    taxonomy_triggers,
)
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)


def migrate_while_write_is_pending(target, table, write):
    """Commit the writer after PostgreSQL shows the migration waiting on the write's table."""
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
            migration = pool.submit(migrate_in_background)
            pid = migrating_pid.get(timeout=5)
            # Ruled (26): the wait for the migrator to reach the table. Before its first statement
            # Django renders the whole project's migration state, which grows with every app:
            # measured 3.2 s on main and 4.5 s beside results on a loaded machine, over 5 s on CI.
            # The assertion below is unchanged: the lock must be requested while the write waits.
            deadline = monotonic() + 30
            while monotonic() < deadline:
                cursor.execute(
                    """
                    SELECT mode, granted
                    FROM pg_locks
                    WHERE pid = %s AND relation = %s::regclass
                    """,
                    [pid, table],
                )
                locks = set(cursor.fetchall())
                if ("AccessExclusiveLock", False) in locks:
                    break
                assert not migration.done(), migration.exception()
                sleep(0.01)
            else:
                pytest.fail(f"Migration did not request an exclusive lock on {table}: {locks}")
        return migration.exception(timeout=15)


def unapply_other_apps_first(target):
    """Unapply the other migrations that a reverse of animals to `target` would take with it, so
    that the reverse under test meets the animals guard first. A later app's guard may lock the
    audit table, which the pending write holds, before the animals tables, and the animal groups
    (0006) and the accession group subjects on them would already be unapplied when the guard
    refuses."""
    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    earliest = {}
    for migration, backwards in executor.migration_plan([("animals", target)]):
        if backwards:
            earliest[migration.app_label] = migration.name  # the plan unapplies newest first
    targets = []
    for app, name in earliest.items():
        if app == "animals":
            # Keep the animals migration under test; unapply only the later ones.
            targets.append((app, name))
            continue
        parents = [p for p in graph.node_map[(app, name)].parents if p.key[0] == app]
        targets.append((app, parents[0].key[1] if parents else None))
    if targets:
        executor.migrate(targets)


@pytest.mark.parametrize(
    ("start", "target"),
    [(TABLES, RULES), (TABLES, PREVIOUS), (RULES, TABLES), (LATEST, RULES)],
    ids=["0004-forward", "0003-reverse", "0004-reverse", "0005-reverse"],
)
def test_guards_take_exclusive_locks_while_an_identifier_write_is_pending(
    keeper, clinic, dog, start, target
):
    migrate(start)
    try:
        unapply_other_apps_first(target)
        animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
        tag = AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="Bay 15")
        before = applied_animal_migrations()

        def write():
            AnimalIdentifier.objects.filter(pk=tag.pk).update(is_active=False)
            AuditEvent.objects.create(
                actor=keeper,
                action="animal_identifier.updated",
                object_type=tag._meta.label_lower,
                object_id=str(tag.pk),
                before={"is_active": True},
                after={"is_active": False},
            )

        error = migrate_while_write_is_pending(target, AnimalIdentifier._meta.db_table, write)
        if start == TABLES and target == RULES:
            assert error is None
            assert applied_animal_migrations() == before | {RULES}
        else:
            assert isinstance(error, IntegrityError), error
            assert (
                f"Refusing to unapply animals.{start[:4]}: 1 animals, 1 identifiers "
                "and 1 audit events" in str(error)
            )
            assert applied_animal_migrations() == before
        tag.refresh_from_db()
        assert not tag.is_active
        assert AuditEvent.objects.get().object_id == str(tag.pk)
    finally:
        migrate(LATEST)


def test_0005_reverse_waits_for_orm_identifier_insert_then_refuses(clinic, dog):
    writer_error = None
    try:
        unapply_other_apps_first(RULES)
        animal = Animal.objects.create(number="AN-000001", client=clinic, species=dog)
        before = applied_animal_migrations()
        unchanged = rows(Animal, AuditEvent)
        triggers = taxonomy_triggers()

        def write():
            AnimalIdentifier.objects.create(animal=animal, scheme="ear_tag", value="Bay 15")

        try:
            migration_error = migrate_while_write_is_pending(
                RULES, AnimalIdentifier._meta.db_table, write
            )
        except OperationalError as error:
            writer_error = error

        # Ruling R3-05: the guard's refusal and a deadlock abort (SQLSTATE 40P01) are both
        # accepted; either way every row, rule and applied migration is still there.
        assert applied_animal_migrations() == before
        assert rows(Animal, AuditEvent) == unchanged
        assert taxonomy_triggers() == triggers
        if writer_error is not None:
            # The writer was the deadlock victim: nothing of it was saved.
            assert writer_error.__cause__.sqlstate == "40P01", writer_error
            assert not AnimalIdentifier.objects.exists()
        else:
            assert AnimalIdentifier.objects.get(animal=animal).value_key == "bay15"
            if isinstance(migration_error, OperationalError):
                assert migration_error.__cause__.sqlstate == "40P01", migration_error
            else:
                assert isinstance(migration_error, IntegrityError), migration_error
                assert "Refusing to unapply animals.0005: 1 animals, 1 identifiers" in str(
                    migration_error
                )
    finally:
        migrate(LATEST)


@pytest.mark.parametrize(
    ("start", "target"), [(TABLES, PREVIOUS), (RULES, TABLES), (LATEST, RULES)]
)
def test_new_animal_committed_while_migration_waits_blocks_reverse(clinic, dog, start, target):
    migrate(start)
    try:
        if target == TABLES:
            # Unapplying 0004 first unapplies accessions, whose tables refer to animals; take
            # them down before the write, so the first lock the migration asks on
            # animals_animal is the animals guard's. migrate(LATEST) applies them again.
            MigrationExecutor(connection).migrate([("accessions", None)])
        elif start == LATEST:
            # The animal groups (0006) and the accession group subjects on them stand on 0005;
            # take them down first, so a refused reverse keeps every animals migration.
            unapply_other_apps_first(target)
        before = applied_animal_migrations()

        def write():
            Animal.objects.create(number="AN-000001", client=clinic, species=dog)

        error = migrate_while_write_is_pending(target, Animal._meta.db_table, write)
        assert isinstance(error, IntegrityError), error
        assert (
            f"Refusing to unapply animals.{start[:4]}: 1 animals, 0 identifiers and 0 audit events"
            in str(error)
        )
        assert applied_animal_migrations() == before
        assert Animal.objects.get().number == "AN-000001"
    finally:
        migrate(LATEST)


def test_0004_forward_locks_the_animal_table_before_checking_breeds(clinic, chicken, beagle):
    migrate(TABLES)

    def write():
        Animal.objects.create(number="AN-000001", client=clinic, species=chicken, breed=beagle)

    try:
        before = applied_animal_migrations()
        error = migrate_while_write_is_pending(RULES, Animal._meta.db_table, write)
        assert isinstance(error, IntegrityError), error
        assert "1 animals have a breed of another species" in str(error)
        assert applied_animal_migrations() == before
        assert Animal.objects.get().breed_id == beagle.pk
    finally:
        Animal.objects.filter(number="AN-000001").update(breed=None)
        migrate(LATEST)


@pytest.mark.parametrize(("start", "target"), [(TABLES, PREVIOUS), (RULES, TABLES)])
def test_older_reverse_guards_refuse_animal_history_alone(keeper, start, target):
    migrate(start)
    try:
        AuditEvent.objects.create(
            actor=keeper,
            action="animal.created",
            object_type="animals.animal",
            object_id="41",
        )
        before = applied_animal_migrations()
        history = rows(AuditEvent)
        with pytest.raises(
            IntegrityError,
            match=(
                rf"Refusing to unapply animals\.{start[:4]}: "
                "0 animals, 0 identifiers and 1 audit events"
            ),
        ):
            migrate(target)
        assert applied_animal_migrations() == before
        assert rows(AuditEvent) == history
    finally:
        migrate(LATEST)


def test_populated_0004_upgrades_preserving_every_record(keeper, clinic, dog, beagle):
    migrate(RULES)
    try:
        create_animal(
            actor=keeper,
            client_id=clinic.pk,
            species=dog,
            breed=beagle,
            identifiers=[("ear_tag", "Ø-17/b")],
        )
        audit_creation(keeper, dog, "species.created")
        audit_creation(keeper, beagle, "breed.created")
        models = (Species, Breed, Animal, AnimalIdentifier, AnimalNumberCounter, AuditEvent)
        before = rows(*models)
        assert all(before)
        old_triggers = taxonomy_triggers()
        migrate(LATEST)
        assert LATEST in applied_animal_migrations()
        assert taxonomy_triggers() != old_triggers
        assert rows(*models) == before

        new_triggers = taxonomy_triggers()
        with pytest.raises(
            IntegrityError,
            match=r"Refusing to unapply animals\.0005: 1 animals, 1 identifiers and 2 audit events",
        ):
            migrate(RULES)
        assert LATEST in applied_animal_migrations()
        assert taxonomy_triggers() == new_triggers
        assert rows(*models) == before
    finally:
        migrate(LATEST)


def test_empty_animal_schema_can_migrate_to_zero_and_back():
    before = applied_animal_migrations()
    tables = {
        name for name in connection.introspection.table_names() if name.startswith("animals_")
    }
    triggers = taxonomy_triggers()
    assert tables and triggers
    try:
        migrate(None)
        assert not applied_animal_migrations()
        assert tables.isdisjoint(connection.introspection.table_names())
    finally:
        migrate(LATEST)
    assert applied_animal_migrations() == before
    assert tables <= set(connection.introspection.table_names())
    assert taxonomy_triggers() == triggers
