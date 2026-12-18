"""What a run says about the results of its orders, for result entry, completion and review
(results.sources).

- An order on a run that is not accepted yet waits for the run's acceptance before review.
- An order taken off a run before the run was accepted (by its rejection, or by a removal while
  the run was undecided) has its results saved while on that run entered again (a new revision,
  even of the same value) before it is marked complete or reviewed. A calculated line follows its
  inputs. A position is only removed while its run is undecided, or by the rejection itself.

Reads only: the run's decision is taken once, under the run's lock and the orders' (runs.
acceptance), so a reading under the order's lock is the decision as it stands.
"""

from django.db.models import Exists, OuterRef, Q

from results.models import Result
from results.sources import Source

from .models import Decision, Position, Run

WAITING = (
    "This order's run is waiting for acceptance. Its results are reviewed once someone other "
    "than the run's operator accepts the run."
)
REENTER = (
    "This order was taken off a run that was not accepted. Enter again the results saved while it "
    "was on that run, on a new run or here, before the order is marked complete or reviewed."
)
REFUSALS = (WAITING, REENTER)


def _taken_off(order_ref):
    """The order's positions taken off their run, which is only done before the run is accepted:
    by a removal while it is undecided or by its rejection."""
    return Position.objects.filter(order_id=order_ref, removed_at__isnull=False)


def reentry(order_ids):
    """{order id: frozenset of the component ids to enter again} for the orders given that have
    any: lines (not calculated) whose current value was saved while the order was on a run it was
    then taken off without the run's acceptance."""
    windows = {}
    for order_id, added, removed in Position.objects.filter(
        order_id__in=order_ids, removed_at__isnull=False
    ).values_list("order_id", "added_at", "removed_at"):
        windows.setdefault(order_id, []).append((added, removed))
    found = {}
    if not windows:
        return found
    for result in Result.objects.filter(order_id__in=list(windows), calculation__isnull=True).only(
        "order_id", "component_id", "changed_at"
    ):
        if any(a <= result.changed_at <= d for a, d in windows[result.order_id]):
            found.setdefault(result.order_id, set()).add(result.component_id)
    return {pk: frozenset(lines) for pk, lines in found.items()}


def runs_left(order):
    """The numbers of the runs `order` was taken off without their acceptance while a current value
    (of a line not calculated) was saved on it, oldest first."""
    saved = list(
        Result.objects.filter(order_id=order.pk, calculation__isnull=True).values_list(
            "changed_at", flat=True
        )
    )
    return [
        number
        for number, added, removed in _taken_off(order.pk)
        .order_by("removed_at", "pk")
        .values_list("run__number", "added_at", "removed_at")
        if any(added <= changed <= removed for changed in saved)
    ]


def left_with(results):
    """{result id: the numbers of the runs its order was taken off without their acceptance while
    this value was saved, oldest first} for the Results given: what a value entered again names."""
    windows = {}
    for order_id, number, added, removed in (
        Position.objects.filter(
            order_id__in={result.order_id for result in results}, removed_at__isnull=False
        )
        .order_by("removed_at", "pk")
        .values_list("order_id", "run__number", "added_at", "removed_at")
    ):
        windows.setdefault(order_id, []).append((number, added, removed))
    return {
        result.pk: [
            number
            for number, added, removed in windows.get(result.order_id, ())
            if added <= result.changed_at <= removed
        ]
        for result in results
    }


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
        record={"run": run, "left": runs_left(order) if recheck else []},
        recheck=recheck,
        recheck_message=REENTER,
        unreviewable=WAITING if waiting else "",
    )


def names(review_ids):
    """No outside laboratory performs work on a run: an empty (review id, name) query that callers
    can iterate or put in Exists (reports.earlier)."""
    return Run.objects.none().values_list("pk", "instrument")


def changed(original):
    return False


def waiting():
    # Nothing here waits for a report from elsewhere (the worklist's Awaiting report).
    return Q(pk__in=[])


def needs_recheck():
    """SQL of read()'s recheck: a line of the order (OuterRef pk), not calculated, last saved while
    the order was on a run it was then taken off without the run's acceptance."""
    return Exists(
        Result.objects.filter(order_id=OuterRef("pk"), calculation__isnull=True).filter(
            Exists(
                Position.objects.filter(
                    order_id=OuterRef("order_id"),
                    added_at__lte=OuterRef("changed_at"),
                    removed_at__gte=OuterRef("changed_at"),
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
