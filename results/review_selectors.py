"""Reads of independent review that pages, the dashboards and later items (reports) share.

- review_queue(reader, mine=...): complete orders waiting for review, each with when it was last
  marked complete and whether `reader` entered or changed a value of it; `mine` keeps only those
  the reader may review. review_figures(reader): the count, its STAT part and the oldest time
  marked complete of review_queue(reader, mine=True), in one aggregate query: the dashboard's
  Waiting for your review, equal to the queue's rows at review_queue_url(mine=True).
- returned_orders(entrant=...): orders returned to the entrant and not complete again, each with
  its latest return; `entrant` keeps those whose values that account entered or changed.
  returned_figures(entrant): the count and the oldest return of returned_orders(entrant), in one
  aggregate query: Returned to you, equal to the list at returned_url(mine=True).
- order_reviews(order), latest_review(order), latest_completion(order): an order's reviews and
  completions.
- review_state(order), accession_review_states(accession): where an order stands for a report
  (reviewed, complete and waiting for review, open, cancelled) with its accepting review.
- reviewed_by(orders): {order id: the accepting Review} for reviewed orders.

These read; they check no role. The caller has checked the reader (results.permissions). Every
list here leaves out orders of cancelled accessions, which take no review.
"""

from datetime import UTC, datetime
from typing import NamedTuple
from urllib.parse import urlencode

from django.db.models import (
    Case,
    Count,
    DateTimeField,
    Exists,
    Min,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.urls import reverse

from accessions.models import Priority, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_selectors import accession_orders, with_frozen_test, with_order_details
from authorizations.permissions import covered

from .models import OrderFileRevision, Result, ResultRevision
from .review_models import Decision, OrderCompletion, Review
from .reviews import RESULT_HOLDS
from .sources import held_from_review


def _id(record):
    return getattr(record, "pk", record)


def _authored_by(account):
    """Whether the order (OuterRef pk) has a value `account` (an account or its id) entered or
    changed: a revision of one of its results by that account, the first entries included."""
    return Exists(
        ResultRevision.objects.filter(result__order_id=OuterRef("pk"), changed_by_id=_id(account))
    ) | Exists(
        OrderFileRevision.objects.filter(
            file__order_id=OuterRef("pk"), file__rendition__isnull=False, changed_by_id=_id(account)
        )
    )


# What waited_since gives an order complete with no recorded completion: earlier than any recorded
# one, so such an order sorts first, as the longest waiting. Never shown (the figure gives None).
UNRECORDED = datetime(1, 1, 2, tzinfo=UTC)


def waited_since():
    """The one expression for since when a complete order has waited: the time it was last marked
    complete (its latest OrderCompletion), or UNRECORDED when none is recorded. The queue sorts by
    it and the figure's oldest is its least value, so the oldest the figure gives is the list's
    first in time."""
    return Coalesce(
        _latest_completion("completed_at"), Value(UNRECORDED, output_field=DateTimeField())
    )


def _latest_completion(field):
    return Subquery(
        OrderCompletion.objects.filter(order_id=OuterRef("pk"))
        .order_by("-number")
        .values(field)[:1]
    )


def _latest_review(field):
    return Subquery(
        Review.objects.filter(order_id=OuterRef("pk")).order_by("-number").values(field)[:1]
    )


def _flagged():
    """Count each line once, whether it has an ordinary mark, a critical mark or both."""
    return Subquery(
        Result.objects.filter(order_id=OuterRef("pk"))
        .exclude(flag="", critical_flag="")
        .order_by()
        .values("order_id")
        .annotate(count=Count("pk"))
        .values("count")
    )


def _live(queryset):
    return queryset.exclude(accession__status=Status.CANCELLED).select_related(
        "specimen__subject__pool"
    )


def urgency():
    """0 for a STAT order, 1 for a routine one: sorts STAT first."""
    return Case(When(priority=Priority.STAT, then=Value(0)), default=Value(1))


# The rows of review_queue a reader may review now: the queue page's default filter and the
# dashboard's Waiting for your review ask the same.
REVIEWABLE = {"authored": False, "authorized": True, "on_hold": False, "held_by_source": False}


def review_queue(reader, *, mine=False):
    """Complete orders on accessions that are not cancelled, each with `completed_at` and
    `completed_by_id` (when it was last marked complete, and by whom: None for an order completed
    before completions were recorded and found in no history), `waited_since` (the sort key,
    waited_since()), `flagged` (how many of its lines are flagged, or None), `authored`
    (whether `reader` entered or changed a value of it), `authorized` (the personal grant and
    any required certificate), `on_hold` and `held_by_source` (whether an installed app holds
    it from review for now: sources.held_from_review, a run not accepted yet). `mine`: only
    those `reader` may review now (REVIEWABLE): authorized, not authored, not on hold and not
    held by a source. Sorted STAT first, then the longest waiting (an unknown time first).
    Rows carry with_order_details and with_frozen_test."""
    authored = _authored_by(reader)
    blocked = Q()
    for provider in RESULT_HOLDS.values():
        blocked |= Q(provider.active_for_order())
    held = held_from_review()
    queryset = with_frozen_test(
        with_order_details(_live(OrderedTest.objects.filter(status=OrderStatus.COMPLETE)))
    ).annotate(
        completed_at=_latest_completion("completed_at"),
        completed_by_id=_latest_completion("completed_by_id"),
        waited_since=waited_since(),
        flagged=_flagged(),
        authored=authored,
        authorized=covered(reader, "review"),
        on_hold=blocked if blocked else Value(False),
        held_by_source=held if held is not None else Value(False),
    )
    if mine:
        queryset = queryset.filter(**REVIEWABLE)
    return queryset.order_by(urgency(), "waited_since", "pk")


class Figure(NamedTuple):
    """A dashboard figure: how many, the part of them the figure names (STAT; 0 where it names
    none) and the oldest time it gives (None when there are none, or none is known)."""

    count: int
    part: int
    oldest: object


def review_figures(reader):
    """Waiting for your review: the orders of review_queue(reader, mine=True), their STAT part and
    the oldest time marked complete (waited_since's least: None when the longest waiting has no
    recorded completion, as the list shows it), from one aggregate query."""
    totals = review_queue(reader, mine=True).aggregate(
        count=Count("pk"),
        part=Count("pk", filter=Q(priority=Priority.STAT)),
        oldest=Min("waited_since"),
    )
    oldest = None if totals["oldest"] == UNRECORDED else totals["oldest"]
    return Figure(totals["count"], totals["part"], oldest)


def returned_orders(*, entrant=None, reader=None):
    """Orders returned to the entrant and not complete again (in progress, with a review, which
    must itself be a return, even in an amendment) on accessions that are not cancelled,
    each with `returned_at`, `returned_by_id` and `return_reason` (its latest return) and
    `flagged`. `entrant`: only those whose values that account entered or changed. `reader`:
    each with `authored`, whether that account entered or changed a value of it (the list's
    filter Returned to you keeps those, which is returned_orders(entrant=reader)). Sorted STAT
    first, then the oldest return."""
    queryset = with_frozen_test(
        with_order_details(
            _live(
                OrderedTest.objects.alias(last_decision=_latest_review("decision")).filter(
                    status=OrderStatus.IN_PROGRESS, last_decision=Decision.RETURNED
                )
            )
        )
    ).annotate(
        returned_at=_latest_review("reviewed_at"),
        returned_by_id=_latest_review("reviewed_by_id"),
        return_reason=_latest_review("reason"),
        flagged=_flagged(),
    )
    if reader is not None:
        queryset = queryset.annotate(authored=_authored_by(reader))
    if entrant is not None:
        queryset = queryset.filter(_authored_by(entrant))
    return queryset.order_by(urgency(), "returned_at", "pk")


def returned_figures(entrant):
    """Returned to you: the orders of returned_orders(entrant=entrant), their STAT part and the
    oldest return, from one aggregate query."""
    totals = returned_orders(entrant=entrant).aggregate(
        count=Count("pk"),
        part=Count("pk", filter=Q(priority=Priority.STAT)),
        oldest=Min("returned_at"),
    )
    return Figure(totals["count"], totals["part"], totals["oldest"])


def review_queue_url(*, mine=False, stat=False):
    """The review queue's address showing exactly review_queue(reader, mine=mine) (narrowed to
    STAT orders with `stat`): what a dashboard figure opens."""
    params = {}
    if not mine:
        params["reviewer"] = "any"
    if stat:
        params["priority"] = Priority.STAT
    url = reverse("results:review-queue")
    return f"{url}?{urlencode(params)}" if params else url


def returned_url(*, mine=False, stat=False):
    """The returned orders' address showing exactly returned_orders(entrant=the reader) with
    `mine` (narrowed to STAT orders with `stat`)."""
    params = {}
    if mine:
        params["entrant"] = "me"
    if stat:
        params["priority"] = Priority.STAT
    url = reverse("results:returned")
    return f"{url}?{urlencode(params)}" if params else url


REVIEW_LINKS = ("reviewed_by", "sign_off")


def order_reviews(order):
    """Every review of `order` (an OrderedTest or its id), oldest first, with the reviewer."""
    return list(
        Review.objects.filter(order_id=_id(order)).select_related(*REVIEW_LINKS).order_by("number")
    )


def latest_review(order):
    """The latest review of `order`, or None."""
    return (
        Review.objects.filter(order_id=_id(order))
        .select_related(*REVIEW_LINKS)
        .order_by("-number")
        .first()
    )


def latest_completion(order):
    """The latest completion of `order` (who marked it complete and when), or None."""
    return (
        OrderCompletion.objects.filter(order_id=_id(order))
        .select_related("completed_by")
        .order_by("-number")
        .first()
    )


def reviewed_by(orders):
    """{order id: its accepting Review (with the reviewer)} for those of `orders` (OrderedTests or
    ids) that are reviewed. One query."""
    ids = [_id(order) for order in orders]
    return {
        review.order_id: review
        for review in Review.objects.filter(
            order_id__in=ids, decision=Decision.ACCEPTED, order__status=OrderStatus.REVIEWED
        )
        .select_related(*REVIEW_LINKS)
        .order_by("order_id", "-number")
        .distinct("order_id")
    }


class ReviewState(NamedTuple):
    """Where an order stands for a report."""

    order: OrderedTest
    state: str  # REVIEWED, WAITING, OPEN or CANCELLED
    review: Review | None  # the accepting review of a reviewed order, else None


REVIEWED = "reviewed"  # accepted in review: its results are locked
WAITING = "complete"  # complete, not reviewed yet
OPEN = "open"  # ordered or in progress (a returned order included)
CANCELLED = "cancelled"


def _state(order):
    if order.status == OrderStatus.REVIEWED:
        return REVIEWED
    if order.status == OrderStatus.COMPLETE:
        return WAITING
    if order.status == OrderStatus.CANCELLED:
        return CANCELLED
    return OPEN


def review_state(order):
    """ReviewState of `order` (an OrderedTest as read)."""
    review = reviewed_by([order]).get(order.pk) if order.status == OrderStatus.REVIEWED else None
    return ReviewState(order, _state(order), review)


def accession_review_states(accession):
    """ReviewState of every order of `accession` (an Accession or its id), cancelled ones too, in
    accessions.order_selectors.accession_orders' order. Two queries."""
    orders = list(accession_orders(accession))
    accepted = reviewed_by([order for order in orders if order.status == OrderStatus.REVIEWED])
    return [ReviewState(order, _state(order), accepted.get(order.pk)) for order in orders]
