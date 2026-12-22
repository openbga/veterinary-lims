"""Reads of results that pages and later items share (review, reports, the portal).

- order_results(order): the lines of an order in print order, each with its result (or None),
  the interval it was judged against and its flag.
- order_history(order): every revision of every line of an order, oldest first, with its values,
  reason, who and when; and the comment's changes and the order's status moves from the audit
  trail.
- comment_of(order), comment_text_at(comment, revision): the comment, and its text at a revision.
- value_authors(order): the accounts that entered or changed any value of an order (every
  ResultRevision's author, the first entries included, and whoever added, changed or withdrew an
  image; writing the comment is not a value). authors_by_order(orders): the same for many orders.
- result_counts(queryset): orders with `entered_count`, the lines that have a result.
- entry_progress(queryset): result_counts plus `line_count` and `is_ready` (Ready to complete);
  filter_progress(queryset, progress) narrows it to not started, partly entered or ready.
- accession_results(accession): every order of an accession with its lines, as order_results.

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff
on staff pages). No portal page reads results in this item.
"""

from typing import NamedTuple

from django.db.models import (
    BooleanField,
    Count,
    ExpressionWrapper,
    F,
    Func,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
)
from django.db.models.fields.json import KeyTransform
from django.db.models.functions import Coalesce

from accessions.order_models import OrderStatus
from accessions.order_selectors import accession_orders
from catalog.revisions import revision_components
from core.models import AuditEvent

from .models import OrderComment, OrderFileRevision, Result, ResultRevision
from .sources import sources_checked, waiting_for_source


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
    orders = list(accession_orders(accession).annotate(waiting_for_source=waiting_for_source()))
    results = {}
    for result in Result.objects.filter(order__accession_id=_id(accession)).select_related(
        "choice", "unit", "entered_by", "changed_by"
    ):
        results.setdefault(result.order_id, []).append(result)
    return [(order, _lines(order, results.get(order.pk, []))) for order in orders]


def comment_of(order):
    """The comment on `order`, or None."""
    return OrderComment.objects.filter(order_id=_id(order)).select_related("written_by").first()


def comment_text_at(comment, revision):
    """The text `comment` (an OrderComment) had at `revision`, from its audit trail (each write
    records the text and revision after it); "" at revision 0, before the first; None when the
    trail does not say."""
    if revision == 0:
        return ""
    event = (
        AuditEvent.objects.filter(
            object_type="results.ordercomment",
            object_id=str(comment.pk),
            action__in=list(COMMENT_TITLES),
            after__revision=revision,
        )
        .order_by("pk")
        .first()
    )
    return None if event is None else (event.after or {}).get("text")


def value_authors(order):
    """The ids of the accounts that entered or changed any value of `order` (an OrderedTest or its
    id): the authors of its results' revisions, the first entries included, and of its images'.
    The comment is not a value. Independent review asks this to refuse a reviewer who is one of
    them."""
    return authors_by_order([_id(order)]).get(_id(order), set())


def authors_by_order(orders):
    """{order id: value_authors of it} for `orders` (ids, or a queryset of OrderedTest) that have
    an author, in two queries: the one rule for a single order under its lock and for a check of
    many (authorizations' coverage check)."""
    found = {}
    for rows in (
        ResultRevision.objects.filter(result__order__in=orders).values_list(
            "result__order_id", "changed_by_id"
        ),
        OrderFileRevision.objects.filter(
            file__order__in=orders, file__rendition__isnull=False
        ).values_list("file__order_id", "changed_by_id"),
    ):
        for order_id, account_id in rows.order_by().distinct():
            found.setdefault(order_id, set()).add(account_id)
    return found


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


# An order is ready to complete when it is in progress and every line its test revision froze has a
# result: the worklist's pill, its Mark complete button, its filter and its count chip.
READY = Q(status=OrderStatus.IN_PROGRESS, entered_count__gte=F("line_count"))


def entry_progress(queryset):
    """result_counts(queryset) with `line_count`, the lines the order's test revision froze (the
    length of its components, as revision_components reads them), and `is_ready`."""
    from .corrections import NEEDS_CORRECTION

    ready = READY & sources_checked()
    for needs_correction in NEEDS_CORRECTION.values():
        ready &= ~Q(needs_correction())
    return (
        result_counts(queryset)
        .annotate(
            waiting_for_source=waiting_for_source(),
            line_count=Func(
                KeyTransform("components", "test_revision__content"),
                function="jsonb_array_length",
                output_field=IntegerField(),
            ),
        )
        .annotate(is_ready=ExpressionWrapper(ready, output_field=BooleanField()))
    )


def filter_progress(queryset, progress):
    """Narrow an entry_progress queryset: "none" (no line has a result), "some" (some have, not yet
    ready to complete), "ready" (ready to complete) or "" (all)."""
    if progress == "none":
        return queryset.filter(entered_count=0)
    if progress == "some":
        return queryset.filter(entered_count__gt=0).filter(is_ready=False)
    if progress == "ready":
        return queryset.filter(is_ready=True)
    if not progress:
        return queryset
    raise ValueError("Choose how many lines are entered from the list.")


class HistoryEntry(NamedTuple):
    at: object
    actor: object
    title: str
    line: str  # the component's code and name, or "" for the order
    revision: ResultRevision | None  # a value as saved
    reason: str
    detail: str
    sort: tuple
    action: str = ""  # the audit action the entry records (core.history.ACTION_KINDS)


ORDER_TITLES = {
    "orderedtest.source_changed": "Reopened to check a changed report",
    "orderedtest.results_started": "Results started",
    "orderedtest.reopened": "Reopened for amendment",
    "orderedtest.amendment_withdrawn": "Amendment withdrawn",
    "orderedtest.completed": "Marked complete",
    "orderedtest.reviewed": "Reviewed: results accepted",
    "orderedtest.returned": "Returned to the entrant",
    "orderedtest.run_rejected": "Taken off a rejected run",
    "orderedtest.run_removed": "Taken off a run before its acceptance",
}
COMMENT_TITLES = {
    "ordercomment.written": "Comment written",
    "ordercomment.changed": "Comment changed",
}


def order_history(order):
    """The history of `order`'s results, oldest first: each revision of each line (its values,
    and for a change its reason), the comment as written and changed, and the order's moves to in
    progress and complete, and its reviews (accepted, or returned with the reason), its reopening
    for an amendment and the amendment's withdrawal, and its coming off a run that was rejected
    or not accepted yet, each with its reason. The order's own history (ordered, cancelled) is
    accessions'."""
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
                action="result.entered" if revision.number == 1 else "result.changed",
            )
        )
    files = (
        OrderFileRevision.objects.filter(file__order=order)
        .select_related("file__attachment", "changed_by")
        .defer("file__rendition")
    )
    for row in files:
        state = (
            "Withdrawn" if row.withdrawn else "Print in report" if row.selected else "Staff only"
        )
        title = (
            "File withdrawn"
            if row.withdrawn
            else "File added"
            if row.number == 1
            else "Image edited"
        )
        detail = " · ".join(filter(None, [row.file.attachment.original_name, row.caption, state]))
        entries.append(
            HistoryEntry(
                row.changed_at,
                row.changed_by,
                title,
                "",
                None,
                row.reason,
                detail,
                (row.changed_at, 1, row.file_id, row.number),
                "orderedtest.file_withdrawn"
                if row.withdrawn
                else "orderedtest.file_added"
                if row.number == 1
                else "orderedtest.image_changed",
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
    # For a narrative, read any return reason and the frozen signer's name from
    # the review itself. The audit event carries only the identifiers.
    from .signout import required

    approvals = {}
    if required(order):
        approvals = {row.number: row for row in order.reviews.select_related("sign_off")}
    for event in events.select_related("actor").order_by("occurred_at", "pk"):
        after = event.after or {}
        if event.action in COMMENT_TITLES:
            title, detail = COMMENT_TITLES[event.action], after.get("text", "")
        else:
            title, detail = ORDER_TITLES[event.action], ""
            if event.action == "orderedtest.reopened" and after.get("report"):
                detail = f"Amendment to report {after['report']}"
            elif event.action == "orderedtest.amendment_withdrawn":
                detail = (
                    f"Amendment to report {after.get('report', '')} withdrawn. "
                    "The order returns to its reported review."
                )
            elif event.action in ("orderedtest.run_rejected", "orderedtest.run_removed"):
                detail = f"Run {after.get('run', '')}"
        reason, actor = event.reason, event.actor
        if review := approvals.get(after.get("review")):
            reason = review.reason
            if signature := review.sign_off:
                title = "Signed out · Approved"
                detail = f"{signature.signer_name} ({signature.signer_roles})"
                actor = None
        entries.append(
            HistoryEntry(
                at=event.occurred_at,
                actor=actor,
                title=title,
                line="",
                revision=None,
                reason=reason,
                detail=detail,
                sort=(event.occurred_at, 2, 0, 0),
                action=event.action,
            )
        )
    entries.sort(key=lambda entry: entry.sort)
    return entries
