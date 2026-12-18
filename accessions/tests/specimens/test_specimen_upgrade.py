"""Migrations 0003 and 0004 on the way up and down: an accession database from before them
upgrades and takes specimens; reversing either is refused while any record of the accessions app
(an accession, a specimen, a rejection reason) or an audit event of one exists, including one being
written while the reverse starts, and the refusal leaves every migration of the app applied; an
empty database reverses cleanly."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader

from accessions.models import Accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import add_specimen, create_rejection_reason
from core.audit import record_event

from ..migration_helpers import (
    BEFORE_FIELDS,
    current_receipt_columns,
    specimen_at_specimen_schema,
    subject_at_specimen_schema,
)

# The reverse unapplies the later items that follow the specimen rules before it reaches the
# guard: on a busy machine that alone can take longer than a quarter of a minute.
WAIT = 60
BEFORE = ("accessions", "0002_accession_database_rules")
SPECIMEN_RULE = ("accessions", "0004_specimen_database_rules")


class RolledBack(Exception):
    pass


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'accessions' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def leaf():
    """The accessions app's latest migration: a refused reverse stops there, whichever item's
    guard (the first run on the way down) refused it."""
    graph = MigrationLoader(None, ignore_no_migrations=True).graph
    return next(name for app, name in graph.leaf_nodes() if app == "accessions")


def tables():
    return set(connection.introspection.table_names())


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_cleanly_and_upgrades_again(restore):
    migrate([BEFORE])
    assert "accessions_specimen" not in tables()
    assert applied()[-1] == BEFORE[1]
    migrate()
    assert applied()[-1] == leaf()
    assert {"accessions_specimen", "accessions_rejectionreason"} <= tables()


def accession_rows():
    return list(Accession.objects.values(*BEFORE_FIELDS))


@pytest.mark.django_db(transaction=True)
def test_accessions_from_before_upgrade_and_take_specimens(restore, receive, rex, cs, serum):
    migrate([BEFORE])
    with current_receipt_columns():
        accession = receive(animals=[rex])
    before = accession_rows()
    migrate()
    assert accession_rows() == before
    specimen = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
    )
    assert specimen.code == f"{accession.number}-1"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept", ["accession", "specimen", "reason", "event"])
def test_reversing_is_refused_while_anything_is_kept(restore, receive, rex, add, sup, kept):
    if kept == "accession":
        receive(animals=[rex])
    elif kept == "specimen":
        add()
    elif kept == "reason":
        RejectionReason.objects.create(code="LEAKED", label="Leaked")
    else:
        row = RejectionReason.objects.create(code="GONE", label="Gone")
        with transaction.atomic():
            record_event(actor=sup, action="rejectionreason.created", obj=row, after={})
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE accessions_rejectionreason DISABLE TRIGGER USER")
            cursor.execute("DELETE FROM accessions_rejectionreason")
            cursor.execute("ALTER TABLE accessions_rejectionreason ENABLE TRIGGER USER")
    before = applied()
    with pytest.raises(DatabaseError, match="Accession records or their history exist"):
        migrate([("accessions", "0003_specimens_and_rejection_reasons")])
    assert applied() == before
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE])
    assert applied() == before


@pytest.mark.django_db(transaction=True)
def test_the_tables_guard_refuses_rows_written_without_the_rules(restore, cs):
    migrate([("accessions", "0003_specimens_and_rejection_reasons")])
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO accessions_rejectionreason (code, label, is_active, revision, "
            "created_at) VALUES ('LEAKED', 'Leaked', true, 1, now())"
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE])
    assert "accessions_rejectionreason" in tables()


def _in_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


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


def race(add, *, commit):
    """A record written in a transaction kept open (`add`: a rejection reason, which needs no
    accession, so a rolled-back one leaves the database empty); the reverse of 0004 started
    meanwhile and seen waiting; then the writer commits or rolls back. Returns the reverse's error,
    or None."""
    added, release = threading.Event(), threading.Event()
    pids = {}

    def write():
        try:
            with transaction.atomic():
                add()
                added.set()
                assert release.wait(WAIT)
                if not commit:
                    raise RolledBack
        except RolledBack:
            pass

    def unapply():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pids["migrate"] = cursor.fetchone()[0]
        try:
            migrate([("accessions", "0003_specimens_and_rejection_reasons")])
        except DatabaseError as error:
            return error
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = _in_thread(pool, write)
        assert added.wait(WAIT)
        reverse = _in_thread(pool, unapply)
        deadline = time.monotonic() + WAIT
        while "migrate" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert _waiting(pids["migrate"]), "the guard did not wait for the writer"
            assert not reverse.done()
        finally:
            release.set()
        writer.result(WAIT)
        return reverse.result(WAIT)


@contextmanager
def specimen_schema():
    """Run the predecessor's race with its physical schema, restoring the tip even on failure."""
    migrate([SPECIMEN_RULE])
    try:
        yield
    finally:
        migrate()


@pytest.fixture
def prepare_specimen_writer(rex, cs, serum):
    def prepare():
        subject = subject_at_specimen_schema(cs, rex)
        return lambda: specimen_at_specimen_schema(cs, subject, serum)

    return prepare


@pytest.fixture
def add_reason(sup):
    return lambda: create_rejection_reason(actor=sup, code="HAEMOLYSED", label="Haemolysed")


@pytest.mark.django_db(transaction=True)
def test_a_specimen_committed_while_the_guard_waits_refuses_the_reverse(
    restore, prepare_specimen_writer
):
    # Ruled (V07): prepare the receipt only after the real reverse. The specimen writer
    # locks and reads the accession using only fields that existed in its release.
    with specimen_schema():
        writer = prepare_specimen_writer()
        with patch.object(Accession, "objects", Accession.objects.only(*BEFORE_FIELDS)):
            outcome = race(writer, commit=True)
        assert outcome is not None and "manage.py migrate" in str(outcome)
        assert Specimen.objects.count() == 1
        assert applied()[-1] == "0004_specimen_database_rules"


@pytest.mark.django_db(transaction=True)
def test_a_reason_committed_while_the_guard_waits_refuses_the_reverse(restore, add_reason):
    with specimen_schema():
        outcome = race(add_reason, commit=True)
        assert outcome is not None and "manage.py migrate" in str(outcome)
        assert RejectionReason.objects.count() == 1
        assert applied()[-1] == "0004_specimen_database_rules"


@pytest.mark.django_db(transaction=True)
def test_a_reason_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(restore, add_reason):
    assert race(add_reason, commit=False) is None
    assert applied()[-1] == "0003_specimens_and_rejection_reasons"
