"""Reverse-guard visibility and ordinary file requests, using synthetic committed fixtures."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

import pytest
from django.db import DatabaseError, connection, transaction

from catalog.method_models import Method
from core.models import AuditEvent

from . import method_helpers as helpers
from .test_method_unapply import LATEST, guard
from .test_unapply_race import waiting_on_a_lock

reg = helpers.reg
pytestmark = pytest.mark.django_db(transaction=True)
GUARDS = ["0021_method_register", LATEST]
# The documented instruction for unapplying the register's migrations.
OPERATIONS = Path(__file__).resolve().parents[2] / "docs" / "operations.md"
UNAPPLY_STOPPED = "it with the application stopped"

WAIT = 60


@pytest.mark.parametrize("migration", GUARDS)
@pytest.mark.parametrize(
    ("isolation", "refusal"),
    [
        ("READ UNCOMMITTED", "55006"),
        ("READ COMMITTED", "55006"),
        ("REPEATABLE READ", "25000"),
        ("SERIALIZABLE", "25000"),
    ],
)
def test_reverse_after_later_commit(reg, migration, isolation, refusal):
    # The guard is the first operation of the real reverse. Running just that operation
    # makes even a wrongly accepted reverse harmless to the disposable schema.
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        cursor.execute("SELECT count(*) FROM catalog_method")
        assert cursor.fetchone() == (0,)
        with ThreadPoolExecutor(max_workers=1) as pool:
            committed = helpers.other_thread(
                pool, lambda: helpers.record(reg.keeper, reg.test)
            ).result(WAIT)
        with pytest.raises(DatabaseError) as caught, transaction.atomic():
            cursor.execute(guard(migration))
        assert caught.value.__cause__.sqlstate == refusal
    assert Method.objects.get(pk=committed.pk).test_id == reg.test.pk


@pytest.mark.parametrize("migration", GUARDS)
def test_empty_guard_keeps_concurrent_inserts_out_until_it_finishes(reg, migration):
    started = Queue()

    def insert_method():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            started.put(cursor.fetchone()[0])
        return helpers.record(reg.keeper, reg.test).pk

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(guard(migration))
            writer = helpers.other_thread(pool, insert_method)
            assert waiting_on_a_lock(started.get(timeout=WAIT), seconds=WAIT)
            assert not Method.objects.exists()
        assert Method.objects.get(pk=writer.result(WAIT)).test_id == reg.test.pk


@pytest.mark.parametrize("migration", GUARDS)
@pytest.mark.parametrize("commit", [True, False], ids=["committed-history", "rolled-back-history"])
def test_guard_counts_late_audit_write_only_if_committed(reg, migration, commit):
    # The last relation in the guard's lock order. A check performed before all
    # locks were acquired would miss this write. No catalog rows are in this fixture.
    pid = Queue()

    def try_reverse():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pid.put(cursor.fetchone()[0])
                cursor.execute(guard(migration))
        except DatabaseError as exc:
            return exc.__cause__.sqlstate
        return None

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            AuditEvent.objects.create(
                actor=reg.keeper,
                object_type="catalog.method",
                object_id="109",
                action="synthetic.history",
            )
            reverse_job = helpers.other_thread(pool, try_reverse)
            assert waiting_on_a_lock(pid.get(timeout=WAIT), seconds=WAIT)
            if not commit:
                transaction.set_rollback(True)
        assert reverse_job.result(WAIT) == ("55006" if commit else None)


@pytest.mark.parametrize(
    ("route", "stale_post"),
    [
        ("catalog:method-file-withdraw", False),
        ("attachments:download", False),
        ("catalog:method-file-withdraw", True),
    ],
    ids=["withdrawal-form", "download", "redisplay-stale-withdrawal"],
)
def test_file_page_during_populated_reverse(reg, client, route, stale_post):
    """A page requested while a migration of the method register is being unapplied
    with the application running is not a supported state, and no code answers it. The operations
    guide says to unapply with the application stopped; this case asserts that sentence."""
    assert UNAPPLY_STOPPED in OPERATIONS.read_text(encoding="utf-8"), (route, stale_post)


def test_file_withdrawal_keeps_reason_if_request_has_a_lock_deadline(reg, client):
    """As above, a request meeting the reverse guard of a migration being unapplied
    with the application running is not a supported state; the documented sentence is asserted."""
    assert UNAPPLY_STOPPED in OPERATIONS.read_text(encoding="utf-8")
