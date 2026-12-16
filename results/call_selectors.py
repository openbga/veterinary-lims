"""Staff call log and the current critical values a call has yet to cover."""

from django.db.models import Exists, F, OuterRef, Prefetch, Q, Subquery

from accessions.models import Status
from accessions.order_models import OrderStatus
from catalog.revisions import revision_components

from .models import CallLine, Result, ResultCall, ResultRevision


def uncalled_results(reader):
    """The critical queue and both dashboard counts. ListQuery checks the reader.

    A corrected result can have exactly the same value, so match by revision.
    Only the last record of a call counts. A withdrawal has no lines.
    """
    called = CallLine.objects.filter(
        revision__result_id=OuterRef("pk"),
        revision__number=OuterRef("revision"),
        call__replacement__isnull=True,
    )
    return (
        Result.objects.exclude(critical_flag="")
        .exclude(order__status=OrderStatus.CANCELLED)
        .exclude(order__accession__status=Status.CANCELLED)
        .filter(~Exists(called))
        .select_related(
            "order__accession",
            "order__test_revision",
            "order__specimen__subject__animal",
            "order__specimen__subject__species",
        )
        .order_by("changed_at", "pk")
    )


def corrected_at():
    """When the next revision of the same line was saved, or None for the current one."""
    return Subquery(
        ResultRevision.objects.filter(
            result_id=OuterRef("result_id"), number=OuterRef("number") + 1
        )
        .order_by()
        .values("changed_at")[:1]
    )


def offered_revisions(accession, previous=None):
    """An entrant chooses saved values on this accession: each line's current revision, and
    an earlier critical revision that a call may have given before it was corrected
    (results.calls compares `corrected_at` with the call time). A correction can also keep
    an earlier value if that exact revision already belongs to the call."""
    offered = Q(number=F("result__revision")) | ~Q(critical_flag="")
    if previous is not None:
        offered |= Q(pk__in=previous.lines.values("revision_id"))
    return (
        ResultRevision.objects.filter(
            offered,
            result__order__accession=accession,
            not_done_reason="",
        )
        .exclude(result__order__status=OrderStatus.CANCELLED)
        .exclude(result__order__accession__status=Status.CANCELLED)
        .annotate(corrected_at=corrected_at())
        .select_related("result__order__test_revision", "result__order__specimen")
        .order_by("result__order__specimen_id", "result__order_id", "result_id", "number")
    )


def call_history(accession):
    """Every version with its own caller, recorder and frozen links, in recording order."""
    lines = CallLine.objects.select_related(
        "revision__result__order__test_revision", "revision__result__order__specimen"
    ).order_by("pk")
    return (
        ResultCall.objects.filter(accession=accession)
        .select_related("caller", "recorded_by", "replacement")
        .prefetch_related(Prefetch("lines", queryset=lines))
    )


def component_of(result):
    """The line of the ordered revision, even after the laboratory renames it."""
    return next(
        item
        for item in revision_components(result.order.test_revision)
        if item.component_id == result.component_id
    )
