"""Authorized hold register, dashboard counts and immutable report-version lookup."""

from django.db.models import Case, Count, Exists, F, JSONField, OuterRef, Value, When
from django.db.models.fields.json import KeyTextTransform, KeyTransform
from django.db.models.functions import Cast

from accessions.days import within_days
from core.concurrency import one_reading
from core.lists import ListQuery
from reports.models import ReportedOrder, ReportedState, ReportVersion
from reports.permissions import require_supervisor
from runs.models import Position

from . import rules
from .forms import RegisterFilter, ReportFilter
from .models import Hold

IN_FORCE = {"state": "active"}


def register_rows(user):
    require_supervisor(user)
    return with_state(Hold.objects.select_related("test", "accession", "run", "lift"))


def with_state(rows):
    return rules.with_day(rows).annotate(
        state=Case(
            When(lift__isnull=False, then=Value("lifted")),
            When(starts_on__gt=F("local_day"), then=Value("scheduled")),
            When(ends_on__lt=F("local_day"), then=Value("expired")),
            default=Value("active"),
        )
    )


REGISTER = ListQuery(
    rows=register_rows,
    roles=("supervisor",),
    form_class=RegisterFilter,
    search_fields=("reference", "accession__number", "test__code", "test__name", "run__number"),
    filter_fields={"state": "state"},
)


def totals(user, today=None):
    # Every matching order is counted once, even when several holds cover it.
    with one_reading():
        rows = REGISTER.filtered(user, IN_FORCE)
        return {"count": rows.count(), "parts": {"orders": rules.covered_orders(rows).count()}}


def _reported(test=None, run=None):
    rows = ReportedOrder.objects.filter(version_id=OuterRef("pk"), state=ReportedState.REVIEWED)
    if test:
        rows = rows.filter(order__test_id=test.pk)
    if run:
        # Reviewed while the order was on the run as it stands: an order taken off it has its
        # results entered again, and a review before the order joined the run came from elsewhere.
        rows = rows.filter(
            Exists(
                Position.objects.filter(
                    run_id=run.pk,
                    order_id=OuterRef("order_id"),
                    removed_at__isnull=True,
                    added_at__lte=OuterRef("review__reviewed_at"),
                )
            )
        )
    return Exists(rows)


def report_rows(user):
    require_supervisor(user)
    # Read the submitter as released, without fetching the PDF or result lines.
    submitter = KeyTransform("submitter", Cast(F("content"), JSONField()))
    return ReportVersion.objects.filter(_reported()).annotate(
        submitter_name=KeyTextTransform("organization", submitter),
        submitter_site=KeyTextTransform("site", submitter),
        additional=Count("deliveries"),
    )


def _refine(versions, cleaned):
    test, run = cleaned.get("test"), cleaned.get("run")
    if test or run:
        # Both name the same reviewed order.
        versions = versions.filter(_reported(test, run))
    return within_days(
        versions, "released_at", cleaned.get("released_from"), cleaned.get("released_to")
    )


AFFECTED = ListQuery(
    rows=report_rows,
    roles=("supervisor",),
    form_class=ReportFilter,
    search_fields=("code", "submitter_name"),
    refine=_refine,
)
