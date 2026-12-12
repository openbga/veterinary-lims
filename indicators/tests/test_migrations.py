"""Counts and their audit history survive a requested reversal."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.audit import record_event
from core.models import AuditEvent
from indicators.models import MonthlyRevision

pytestmark = pytest.mark.django_db(transaction=True)

APPLIED = ("indicators", "0001_monthly_indicators")
EMPTY = ("indicators", None)


def migrate(target):
    MigrationExecutor(connection).migrate([target])


def test_reverse_empty_and_forward_again():
    migrate(EMPTY)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure('indicators_keep_count()'), "
            "to_regprocedure('indicators_require_event()')"
        )
        assert cursor.fetchone() == (None, None)
    assert not any(
        name.startswith("indicators_") for name in connection.introspection.table_names()
    )
    migrate(APPLIED)
    assert not MonthlyRevision.objects.exists()


def test_reverse_aborts_even_for_retained_history_alone(sup):
    with transaction.atomic():
        event = record_event(
            actor=sup,
            action="indicators.closed",
            obj=MonthlyRevision(pk=5000),
            reason="Synthetic retained history.",
        )
    with pytest.raises(IntegrityError, match="cannot be removed"):
        migrate(EMPTY)
    assert AuditEvent.objects.get(pk=event.pk) == event
    assert APPLIED in MigrationExecutor(connection).loader.applied_migrations


def test_reverse_aborts_with_saved_count_and_members(counted):
    rows = list(counted.members.order_by("id").values())
    with pytest.raises(IntegrityError, match="cannot be removed"):
        migrate(EMPTY)
    counted.refresh_from_db()
    assert rows and list(counted.members.order_by("id").values()) == rows


def test_demo_clock_reversal_keeps_first_completion_and_the_original_trigger(counted, second):
    from turnaround.models import Completion

    first = Completion.objects.get(order=second).completed_at
    migrate(("turnaround", "0001_initial"))
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure('turnaround_date_fresh_example()'), "
            "to_regprocedure('turnaround_seed_write(xid)'), "
            "to_regprocedure('turnaround_record_completion()') IS NOT NULL"
        )
        assert cursor.fetchone() == (None, None, True)
    assert Completion.objects.get(order=second).completed_at == first
    migrate(("turnaround", "0002_dated_demonstration"))
    assert Completion.objects.get(order=second).completed_at == first
    assert MonthlyRevision.objects.get(pk=counted.pk).totals == counted.totals
