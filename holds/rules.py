"""The same active period and targets for review, release, history and the register."""

from contextlib import contextmanager

from django.contrib.postgres.functions import TransactionNow
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.db.models import DateField, Exists, F, Func, OuterRef, Q
from django.db.models.functions import Cast, Now

from accessions.models import Status
from accessions.order_models import OrderedTest, OrderStatus
from runs.models import Position

from .models import Hold

# Also acquired by the database guards in 0001. An empty register needs the same lock.
LOCK = (19564, 0)


def lock(*, shared):
    fn = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {fn}(%s, %s)", LOCK)


@contextmanager
def guard(message):
    lock(shared=True)
    try:
        yield
    except IntegrityError as exc:
        # A hold may start at midnight while the report is being drawn.
        diagnostics = getattr(exc.__cause__, "diag", None)
        if getattr(diagnostics, "constraint_name", None) == "results_on_hold":
            raise ValidationError(message) from exc
        raise


def clock():
    """A fresh instant after waiting. The transaction may have started yesterday."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


def with_day(rows, at=None):
    # A page uses one instant across counts and rows, even if it spans local midnight.
    # Each hold keeps the laboratory zone recorded when the supervisor placed it.
    local = Func(F("zone"), TransactionNow() if at is None else at, function="timezone")
    return rows.alias(local_day=Cast(local, DateField()))


def active(at=None):
    return with_day(Hold.objects.all(), at).filter(
        lift__isnull=True, starts_on__lte=F("local_day"), ends_on__gte=F("local_day")
    )


def active_for_order(at=None):
    """For an OrderedTest queryset. Test scope includes future orders and every revision. Run
    scope covers an order while it stays on the run."""
    return (
        Exists(active(at).filter(test_id=OuterRef("test_id")))
        | Exists(active(at).filter(selection__order_id=OuterRef("pk")))
        | Exists(
            active(at).filter(
                run__positions__order_id=OuterRef("pk"), run__positions__removed_at__isnull=True
            )
        )
    )


def live_orders():
    return OrderedTest.objects.exclude(status=OrderStatus.CANCELLED).exclude(
        accession__status=Status.CANCELLED
    )


def held_orders(queryset, at=None):
    return queryset.filter(active_for_order(at))


def blocked(order_ids, *, locked=False):
    # Review and release issue this statement after acquiring their locks. PostgreSQL's
    # statement timestamp is fresh even if the transaction began on the preceding day.
    at = Now() if locked else None
    return held_orders(OrderedTest.objects.filter(pk__in=order_ids), at=at).exists()


def covered_orders(holds):
    """All live orders covered by at least one of these holds, counted once even on overlap."""
    on_runs = Position.objects.filter(
        run_id__in=holds.filter(run__isnull=False).values("run_id"), removed_at__isnull=True
    )
    return live_orders().filter(
        Q(test_id__in=holds.filter(test__isnull=False).values("test_id"))
        | Q(pk__in=holds.filter(accession__isnull=False).values("selection__order_id"))
        | Q(pk__in=on_runs.values("order_id"))
    )
