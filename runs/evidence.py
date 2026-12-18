"""What a run says about the results of its orders, for result entry, completion and review
(results.sources).

- An order on a run that is not accepted yet waits for the run's acceptance before review.
- An order that was on a run when it was rejected has its results saved while on that run entered
  again (a new revision, even of the same value) before it is marked complete or reviewed. A
  calculated line follows its inputs.

Reads only: the run's decision is taken once, under the run's lock and the orders' (runs.
acceptance), so a reading under the order's lock is the decision as it stands.
"""

from django.db.models import Exists, F, OuterRef, Q

from results.models import Result
from results.sources import Source

from .models import Decision, Position

WAITING = (
    "This order's run is waiting for acceptance. Its results are reviewed once someone other "
    "than the run's operator accepts the run."
)
REENTER = (
    "This order was on a run that was rejected. Enter again the results saved on that run, on a "
    "new run or here, before the order is marked complete or reviewed."
)
REFUSALS = (WAITING, REENTER)


def _rejected(order_ref):
    """The order's positions on a run rejected while it was on it."""
    return Position.objects.filter(
        order_id=order_ref,
        run__decision=Decision.REJECTED,
        removed_at__gte=F("run__decided_at"),
    )


def reentry(order_ids):
    """{order id: frozenset of the component ids to enter again} for the orders given that have
    any: lines (not calculated) whose current value was saved while the order was on a run until
    that run was rejected."""
    windows = {}
    for order_id, added, decided in Position.objects.filter(
        order_id__in=order_ids,
        run__decision=Decision.REJECTED,
        removed_at__gte=F("run__decided_at"),
    ).values_list("order_id", "added_at", "run__decided_at"):
        windows.setdefault(order_id, []).append((added, decided))
    found = {}
    if not windows:
        return found
    for result in Result.objects.filter(order_id__in=list(windows), calculation__isnull=True).only(
        "order_id", "component_id", "changed_at"
    ):
        if any(a <= result.changed_at <= d for a, d in windows[result.order_id]):
            found.setdefault(result.order_id, set()).add(result.component_id)
    return {pk: frozenset(lines) for pk, lines in found.items()}


def rejected_runs(order):
    """The numbers of the runs rejected while `order` was on them, oldest first."""
    return list(
        _rejected(order.pk).order_by("removed_at", "pk").values_list("run__number", flat=True)
    )


def read(order, *, locked):
    row = (
        Position.objects.filter(order_id=order.pk, removed_at__isnull=True)
        .select_related("run")
        .first()
    )
    recheck = reentry([order.pk]).get(order.pk, frozenset())
    if row is None and not recheck:
        return None
    run = row.run if row else None
    waiting = run is not None and run.decision != Decision.ACCEPTED
    return Source(
        template="runs/_source.html",
        record={"run": run, "rejected": rejected_runs(order) if recheck else []},
        recheck=recheck,
        recheck_message=REENTER,
        unreviewable=WAITING if waiting else "",
    )


def names(review_ids):
    return []


def changed(original):
    return False


def waiting():
    # Nothing here waits for a report from elsewhere (the worklist's Awaiting report).
    return Q(pk__in=[])


def needs_recheck():
    """SQL of read()'s recheck: a line of the order (OuterRef pk), not calculated, last saved while
    the order was on a run until that run was rejected."""
    return Exists(
        Result.objects.filter(order_id=OuterRef("pk"), calculation__isnull=True).filter(
            Exists(
                Position.objects.filter(
                    order_id=OuterRef("order_id"),
                    run__decision=Decision.REJECTED,
                    removed_at__gte=F("run__decided_at"),
                    added_at__lte=OuterRef("changed_at"),
                    run__decided_at__gte=OuterRef("changed_at"),
                )
            )
        )
    )


def held_from_review():
    """SQL of read()'s unreviewable: the order (OuterRef pk) is on a run not accepted yet."""
    return Exists(
        Position.objects.filter(order_id=OuterRef("pk"), removed_at__isnull=True).exclude(
            run__decision=Decision.ACCEPTED
        )
    )
