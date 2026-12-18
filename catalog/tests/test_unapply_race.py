"""The reverse guard of catalog.0002_database_rules (the first to run on the way down) against a
section being added at the same moment, on PostgreSQL with real concurrent transactions.

The guard locks the three catalog tables before it counts, so it waits for a transaction that is
adding a record and then counts what that transaction committed: a committed record keeps the
migrations applied, a rolled-back one leaves the database empty and the reverse goes ahead."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from catalog.models import Section
from catalog.services import create_section
from core.models import AuditEvent

# The reverse unapplies every later catalog item, and the apps that follow them, before it
# reaches 0002's guard: on a busy machine that alone takes longer than a quarter of a minute.
WAIT = 60
REFUSED = "catalog.0001_initial cannot be unapplied"


class RolledBack(Exception):
    pass


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'catalog' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = ANY(%s)",
            # This item's three tables: the test catalog's triggers are counted by its own tests.
            [["catalog_section", "catalog_specimentype", "catalog_unit"]],
        )
        return [row[0] for row in cursor.fetchall()]


def in_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def waiting_on_a_lock(pid, seconds=WAIT):
    """Whether the backend `pid` is seen waiting for a lock within `seconds`."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.05)
    return False


def race(keeper, *, commit):
    """A section added through the service in a transaction kept open; the reverse of 0002
    started while it is open and seen waiting; then the writer commits or rolls back. Returns the
    reverse's outcome: None when it went ahead, or the error that refused it."""
    added, release = threading.Event(), threading.Event()
    pids = {}

    def write():
        try:
            with transaction.atomic():
                create_section(actor=keeper, code="RACE", name="Race section")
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
            migrate([("catalog", "0001_initial")])
        except DatabaseError as error:
            return error
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = in_thread(pool, write)
        assert added.wait(WAIT)
        reverse = in_thread(pool, unapply)
        deadline = time.monotonic() + WAIT
        while "migrate" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["migrate"]), "the guard did not wait for the writer"
            assert not reverse.done()
        finally:
            release.set()
        writer.result(WAIT)
        return reverse.result(WAIT)


@pytest.mark.django_db(transaction=True)
def test_a_section_committed_while_the_guard_waits_refuses_the_reverse(make_user):
    keeper = make_user("keeper", "supervisor")
    try:
        outcome = race(keeper, commit=True)
        assert outcome is not None and REFUSED in str(outcome)
        assert applied() == ["0001_initial", "0002_database_rules"]
        assert len(triggers()) == 6
        section = Section.objects.get(code="RACE")
        events = AuditEvent.objects.filter(object_type="catalog.section", object_id=str(section.pk))
        assert list(events.values_list("action", flat=True)) == ["section.created"]
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_a_section_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(make_user):
    keeper = make_user("keeper", "supervisor")
    try:
        assert race(keeper, commit=False) is None
        assert applied() == ["0001_initial"]
        assert triggers() == []
        assert not Section.objects.exists()
        assert not AuditEvent.objects.filter(object_type__startswith="catalog.").exists()
    finally:
        migrate()
    # This item's two migrations (the test catalog's follow them on a later branch).
    assert applied()[:2] == ["0001_initial", "0002_database_rules"] and len(triggers()) == 6
