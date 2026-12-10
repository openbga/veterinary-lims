"""Migration 0001 of external_ids on the way down and up: reversing it is refused while any system
or identifier, or any audit event of one, exists (including a system being written while the
reverse starts), and the refusal leaves the tables, the triggers and the applied migrations as they
were; an empty database reverses cleanly and applies again."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from core.models import AuditEvent
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import add_identifier, create_system

from .helpers import events, run

WAIT = 15
APP = "external_ids"
ZERO = [(APP, None)]
TABLES = {"external_ids_externalsystem", "external_ids_externalidentifier"}
TRIGGERS = {
    "external_ids_identifier_rules",
    "external_ids_system_rules",
    "external_ids_identifier_is_kept",
    "external_ids_system_is_kept",
}
FUNCTIONS = {
    "external_ids_identifier_rules",
    "external_ids_system_rules",
    "external_ids_record_is_kept",
}


class RolledBack(Exception):
    pass


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = %s ORDER BY name", [APP])
        return [row[0] for row in cursor.fetchall()]


def tables():
    return set(connection.introspection.table_names()) & TABLES


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'external_ids%'"
        )
        return {row[0] for row in cursor.fetchall()}


def functions():
    with connection.cursor() as cursor:
        cursor.execute("SELECT proname FROM pg_proc WHERE proname LIKE 'external_ids%'")
        return {row[0] for row in cursor.fetchall()}


def constraints():
    with connection.cursor() as cursor:
        return {
            table: set(connection.introspection.get_constraints(cursor, table))
            for table in tables()
        }


def schema():
    return (tables(), triggers(), functions(), constraints(), applied())


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.fixture
def system(sup):
    return create_system(actor=sup, code="UP-1", name="Upgrade", scheme="Number")


def a_system(sup):
    return create_system(actor=sup, code="RACE-1", name="Race", scheme="Number")


def audit_only(sup):
    """An audit event of an external_ids object and no row of either table."""
    row = create_system(actor=sup, code="GONE-1", name="Gone", scheme="Number")
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE external_ids_externalsystem DISABLE TRIGGER USER")
        cursor.execute("DELETE FROM external_ids_externalsystem")
        cursor.execute("ALTER TABLE external_ids_externalsystem ENABLE TRIGGER USER")
    assert not ExternalSystem.objects.exists()
    assert events(row)


def test_the_expected_names_are_what_the_migration_made(db):
    assert tables() == TABLES and triggers() == TRIGGERS and functions() == FUNCTIONS
    assert applied() == ["0001_external_identifiers"]


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_cleanly_and_applies_again(restore, sup, cs, accession):
    migrate(ZERO)
    assert applied() == [] and tables() == set()
    assert triggers() == set() and functions() == set()
    migrate()
    assert applied() == ["0001_external_identifiers"]
    assert tables() == TABLES and triggers() == TRIGGERS and functions() == FUNCTIONS
    # the rules work again, on the new tables
    row = create_system(actor=sup, code="AGAIN", name="Again", scheme="Number")
    added = add_identifier(
        actor=cs,
        kind="accession",
        record_id=accession.pk,
        system=row.pk,
        value="V-1",
        system_shown=str(row),
    )
    assert ExternalIdentifier.objects.get().pk == added.pk
    with pytest.raises(DatabaseError, match="never deleted"), transaction.atomic():
        run("DELETE FROM external_ids_externalidentifier")


@pytest.mark.django_db(transaction=True)
def test_the_records_of_other_apps_and_their_history_do_not_block_the_reverse(
    restore, receive, rex, sup
):
    receive(animals=[rex])
    assert AuditEvent.objects.exists()  # the accession's own events
    with transaction.atomic():
        AuditEvent.objects.create(
            actor=sup, action="x.created", object_type="externalxids.thing", object_id="1"
        )
        AuditEvent.objects.create(
            actor=sup, action="x.created", object_type="external_idsx.thing", object_id="1"
        )
    migrate(ZERO)
    assert tables() == set()
    migrate()
    assert tables() == TABLES


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept", ["system", "identifier", "event"])
def test_reversing_is_refused_while_anything_is_kept(restore, sup, cs, accession, kept):
    if kept == "system":
        create_system(actor=sup, code="KEPT", name="Kept", scheme="Number")
    elif kept == "identifier":
        row = create_system(actor=sup, code="KEPT", name="Kept", scheme="Number")
        add_identifier(
            actor=cs,
            kind="accession",
            record_id=accession.pk,
            system=row.pk,
            value="V-1",
            system_shown=str(row),
        )
    else:
        audit_only(sup)
    before = schema()
    counts = (ExternalSystem.objects.count(), ExternalIdentifier.objects.count())
    events_before = AuditEvent.objects.filter(object_type__startswith="external_ids.").count()
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(ZERO)
    assert schema() == before
    assert (ExternalSystem.objects.count(), ExternalIdentifier.objects.count()) == counts
    assert (
        AuditEvent.objects.filter(object_type__startswith="external_ids.").count() == events_before
    )
    # and again, the same
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(ZERO)
    assert schema() == before


@pytest.mark.django_db(transaction=True)
def test_the_refusal_says_nothing_of_the_app_changed(restore, system):
    with pytest.raises(DatabaseError) as exc:
        migrate(ZERO)
    text = str(exc.value)
    assert "Nothing of the external identifiers app was changed" in text
    assert "manage.py migrate" in text
    assert "UP-1" not in text and "Upgrade" not in text  # no row's content in the message


@pytest.mark.django_db(transaction=True)
def test_the_tables_guard_refuses_rows_written_without_the_services(restore, sup):
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO external_ids_externalsystem (code, name, scheme, is_active, revision, "
            "created_at) VALUES ('RAW', 'Raw', 'Number', true, 1, now())"
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(ZERO)
    assert tables() == TABLES and triggers() == TRIGGERS


# --- A writer in flight -------------------------------------------------------------------------


def _in_thread(pool, function):
    def run_():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run_)


def _waiting(pid):
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.05)
    return False


def race(write, *, commit):
    """A system written in a transaction kept open (`write`); the reverse started meanwhile and
    seen waiting; then the writer commits or rolls back. Returns the reverse's error or None."""
    written, release = threading.Event(), threading.Event()
    pids = {}

    def writer():
        try:
            with transaction.atomic():
                write()
                written.set()
                assert release.wait(WAIT)
                if not commit:
                    raise RolledBack
        except RolledBack:
            pass
        finally:
            written.set()

    def unapply():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pids["migrate"] = cursor.fetchone()[0]
        try:
            migrate(ZERO)
        except DatabaseError as error:
            return error
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = _in_thread(pool, writer)
        assert written.wait(WAIT)
        reverse = _in_thread(pool, unapply)
        deadline = time.monotonic() + WAIT
        while "migrate" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert _waiting(pids["migrate"]), "the guard did not wait for the writer"
            assert not reverse.done()
        finally:
            release.set()
        first.result(WAIT)
        return reverse.result(WAIT)


@pytest.mark.django_db(transaction=True)
def test_a_system_committed_while_the_guard_waits_refuses_the_reverse(restore, sup):
    outcome = race(lambda: a_system(sup), commit=True)
    assert outcome is not None and "manage.py migrate" in str(outcome)
    assert ExternalSystem.objects.count() == 1
    assert applied() == ["0001_external_identifiers"] and tables() == TABLES
    assert triggers() == TRIGGERS


@pytest.mark.django_db(transaction=True)
def test_a_system_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(restore, sup):
    assert race(lambda: a_system(sup), commit=False) is None
    assert applied() == [] and tables() == set() and triggers() == set()
