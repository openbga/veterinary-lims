"""An empty app reverses; a saved record or any of its retained audit history refuses."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from queue import Queue

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from core.models import AuditEvent
from turnaround.models import Holiday
from turnaround.tests.test_configuration import account

pytestmark = pytest.mark.django_db(transaction=True)

APPLIED = ("turnaround", "0001_initial")
EMPTY = ("turnaround", None)


def migrate(target):
    MigrationExecutor(connection).migrate([target])


def test_empty_calendar_and_target_tables_reverse_cleanly():
    migrate(EMPTY)
    try:
        assert not any(
            name.startswith("turnaround_") for name in connection.introspection.table_names()
        )
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regprocedure('turnaround_record_completion()')")
            assert cursor.fetchone() == (None,)
    finally:
        migrate(APPLIED)


@pytest.mark.parametrize("model", ["workingweek", "holiday", "target", "completion"])
def test_retained_audit_alone_blocks_a_reverse(model):
    AuditEvent.objects.create(
        actor=account(),
        object_type=f"turnaround.{model}",
        object_id="4",
        action="turnaround.example",
        reason="Synthetic record",
    )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(EMPTY)
    assert APPLIED in MigrationExecutor(connection).loader.applied_migrations


@pytest.mark.parametrize("commit", [False, True])
def test_reverse_decides_after_earlier_writer_finishes(commit):
    """Observe the guard waiting on our writer via pg_stat_activity before commit/rollback."""
    order = Queue()

    def reverse():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                order.put(cursor.fetchone()[0])
            try:
                migrate(EMPTY)
            except DatabaseError as error:
                return str(error)
            return ""
        finally:
            connections.close_all()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                row = Holiday.objects.create(day=date(2025, 1, 2), name="Example closure")
                future = pool.submit(reverse)
                pid = order.get(timeout=20)
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute(
                            "SELECT %s = ANY(pg_blocking_pids(%s))",
                            [connection.connection.info.backend_pid, pid],
                        )
                        if cursor.fetchone()[0]:
                            break
                    time.sleep(0.025)
                else:
                    pytest.fail("The reverse did not wait for the writer.")
                if not commit:
                    transaction.set_rollback(True)
            refused = future.result(timeout=20)
        if commit:
            assert "manage.py migrate" in refused and Holiday.objects.get().pk == row.pk
        else:
            assert refused == ""
            assert APPLIED not in MigrationExecutor(connection).loader.applied_migrations
    finally:
        migrate(APPLIED)
