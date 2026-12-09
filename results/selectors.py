"""Reads of results that pages and later items share (review, reports, the portal).

- order_results(order): the lines of an order in print order, each with its result (or None),
  the interval it was judged against and its flag.
- order_history(order): every revision of every line of an order, oldest first, with its values,
  reason, who and when; and the comment's changes and the order's status moves from the audit
  trail.
- value_authors(order): the accounts that entered or changed any value of an order (every
  ResultRevision's author, the first entries included; writing the comment is not a value).
- result_counts(queryset): orders with `entered_count`, the lines that have a result.
- accession_results(accession): every order of an accession with its lines, as order_results.
- with_frozen_test(queryset): orders with the test's name and code as ordered (the order
  worklist's, accessions.order_selectors, once this branch stands on the order tests' review round).

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff
on staff pages). No portal page reads results in this item.
"""

from typing import NamedTuple

from django.db.models import Count, F, Func, IntegerField, OuterRef, Subquery, TextField
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Coalesce

from accessions.order_selectors import accession_orders
from catalog.revisions import revision_components
from core.models import AuditEvent

from .models import OrderComment, Result, ResultRevision

try:
    # The order tests' review round (e8f68d1) adds it; this branch's base does not have it yet.
    from accessions.order_selectors import with_frozen_test
except ImportError:  # removed with the rebase onto the order tests' head

    class _Row(Func):
        function = "ROW"
        output_field = TextField()

    def with_frozen_test(queryset):
        """`queryset` of orders with the aliases `frozen_name` and `frozen_code` (the test's name
        and code in the revision ordered, as the pages show them) and `frozen_test`, a key
        sorting by that name and then code."""
        test = KeyTransform("test", "test_revision__content")
        return queryset.alias(
            frozen_name=KeyTextTransform("name", test), frozen_code=KeyTextTransform("code", test)
        ).alias(frozen_test=_Row(F("frozen_name"), F("frozen_code")))


def _id(record):
    return getattr(record, "pk", record)


class ResultLine(NamedTuple):
    """One line of an order: the component as the order's test revision froze it
    (catalog.revisions.RevisionComponent) and its Result, or None while nothing is entered."""

    component: object
    result: Result | None


def _lines(order, results):
    found = {result.component_id: result for result in results}
    return [
        ResultLine(line, found.get(line.component_id))
        for line in revision_components(order.test_revision)
    ]


def order_results(order):
    """The lines of `order` (an OrderedTest with its test revision read along) in print order,
    each with its Result (its choice, unit and the accounts read along) or None. One query."""
    results = Result.objects.filter(order_id=order.pk).select_related(
        "choice", "unit", "entered_by", "changed_by"
    )
    return _lines(order, results)


def accession_results(accession):
    """Every order of `accession` (cancelled ones too, as accessions.order_selectors.
    accession_orders gives them) as (order, lines), lines as order_results (their choice, unit
    and accounts read along). Two queries whatever the number of orders and lines."""
    orders = list(accession_orders(accession))
    results = {}
    for result in Result.objects.filter(order__accession_id=_id(accession)).select_related(
        "choice", "unit", "entered_by", "changed_by"
    ):
        results.setdefault(result.order_id, []).append(result)
    return [(order, _lines(order, results.get(order.pk, []))) for order in orders]


def comment_of(order):
    """The comment on `order`, or None."""
    return OrderComment.objects.filter(order_id=_id(order)).select_related("written_by").first()


def value_authors(order):
    """The ids of the accounts that entered or changed any value of `order` (an OrderedTest or its
    id): the authors of its results' revisions, the first entries included. The comment is not a
    value. Independent review asks this to refuse a reviewer who is one of them."""
    return set(
        ResultRevision.objects.filter(result__order_id=_id(order))
        .values_list("changed_by_id", flat=True)
        .distinct()
    )


def result_counts(queryset):
    """`queryset` of orders, each with `entered_count`: how many of its lines have a result (a
    value or the reason it was not done). One subquery; the number of lines is in the order's
    test revision (`line_count` on the page, from revision_components)."""
    entered = (
        Result.objects.filter(order_id=OuterRef("pk"))
        .order_by()
        .values("order_id")
        .annotate(count=Count("pk"))
        .values("count")
    )
    return queryset.annotate(
        entered_count=Coalesce(Subquery(entered, output_field=IntegerField()), 0)
    )


class HistoryEntry(NamedTuple):
    at: object
    actor: object
    title: str
    line: str  # the component's code and name, or "" for the order
    revision: ResultRevision | None  # a value as saved
    reason: str
    detail: str
    sort: tuple


ORDER_TITLES = {
    "orderedtest.results_started": "Results started",
    "orderedtest.completed": "Marked complete",
}
COMMENT_TITLES = {
    "ordercomment.written": "Comment written",
    "ordercomment.changed": "Comment changed",
}


def order_history(order):
    """The history of `order`'s results, oldest first: each revision of each line (its values,
    and for a change its reason), the comment as written and changed, and the order's moves to in
    progress and complete. The order's own history (ordered, cancelled) is accessions'."""
    names = {
        line.component_id: f"{line.name} ({line.code})"
        for line in revision_components(order.test_revision)
    }
    entries = []
    revisions = (
        ResultRevision.objects.filter(result__order_id=order.pk)
        .select_related("result", "choice", "changed_by")
        .order_by("changed_at", "result_id", "number")
    )
    for revision in revisions:
        entries.append(
            HistoryEntry(
                at=revision.changed_at,
                actor=revision.changed_by,
                title="Result entered" if revision.number == 1 else "Result changed",
                line=names.get(revision.result.component_id, ""),
                revision=revision,
                reason=revision.reason,
                detail="",
                sort=(revision.changed_at, 1, revision.result_id, revision.number),
            )
        )
    comment = OrderComment.objects.filter(order_id=order.pk).values_list("pk", flat=True).first()
    events = AuditEvent.objects.filter(
        object_type="accessions.orderedtest",
        object_id=str(order.pk),
        action__in=list(ORDER_TITLES),
    )
    if comment is not None:
        events = events | AuditEvent.objects.filter(
            object_type="results.ordercomment",
            object_id=str(comment),
            action__in=list(COMMENT_TITLES),
        )
    for event in events.select_related("actor").order_by("occurred_at", "pk"):
        after = event.after or {}
        if event.action in COMMENT_TITLES:
            title, detail = COMMENT_TITLES[event.action], after.get("text", "")
        else:
            title, detail = ORDER_TITLES[event.action], ""
        entries.append(
            HistoryEntry(
                at=event.occurred_at,
                actor=event.actor,
                title=title,
                line="",
                revision=None,
                reason=event.reason,
                detail=detail,
                sort=(event.occurred_at, 2, 0, 0),
            )
        )
    entries.sort(key=lambda entry: entry.sort)
    return entries
