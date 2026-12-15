"""Staff reads of turnaround work. The worklist, dashboard and report use the same due day.

A positive target counts working days after the local receipt day. A zero-day target counts
the first working day on or after receipt. The current calendar and the numeric target for
the *ordered revision's code* apply at read time, including when reviewing an earlier month.
"""

from calendar import monthrange
from datetime import date

from django.contrib.postgres.aggregates import BoolOr
from django.db.models import Count, DateField, Exists, F, Func, OuterRef, Q, Subquery
from django.db.models.functions import TruncDate

from accessions.days import laboratory_today, laboratory_zone
from accessions.models import Status
from accessions.order_models import OPEN_STATUSES, OrderedTest, OrderStatus
from accessions.order_selectors import open_orders, with_frozen_test, with_order_details
from catalog.models import Section

from .models import MONDAY_TO_FRIDAY, Holiday, Target
from .permissions import require_reader


class BusinessDueDay(Func):
    """Scalar date expression for a receipt day and a target in working days.

    Skip whole weeks first. The skipped span contains exactly weeks * days_per_week
    scheduled weekdays; restore any of those lost to holidays when selecting the last
    few days. This bounds the final scan by the holiday count and a week, independent
    of how many years the target spans. Read the calendar and orders in one statement.
    """

    arity = 2
    output_field = DateField()
    template = f"""(
        WITH inputs(receipt, target) AS (VALUES (%(expressions)s)),
        calendar AS (
            SELECT coalesce((SELECT mask FROM turnaround_workingweek WHERE id = 1),
                            {MONDAY_TO_FRIDAY}) AS mask
        ), span AS (
            SELECT receipt - (target = 0)::integer AS anchor, greatest(target, 1) AS needed,
                   mask, bit_count(mask::bit(7))::integer AS days_per_week
              FROM inputs, calendar WHERE target IS NOT NULL
        ), weeks AS (
            SELECT *, (needed - 1) / days_per_week AS full_weeks FROM span
        ), tail AS (
            SELECT *, anchor + 7 * full_weeks AS start_day,
                   needed - full_weeks * days_per_week AS remaining FROM weeks
        )
        SELECT (
            SELECT start_day + step FROM generate_series(
                1, 7 * (1 + (SELECT count(*)::integer FROM turnaround_holiday
                              WHERE active AND day > anchor))
            ) AS step
             WHERE (mask & (1 << (extract(isodow FROM start_day + step)::integer - 1))) <> 0
               AND NOT EXISTS (SELECT 1 FROM turnaround_holiday
                                WHERE active AND day = start_day + step)
             ORDER BY step OFFSET remaining - 1 + (
                 SELECT count(*) FROM turnaround_holiday
                  WHERE active AND day > anchor AND day <= start_day
                    AND (mask & (1 << (extract(isodow FROM day)::integer - 1))) <> 0
             ) LIMIT 1
        ) FROM tail
    )"""


def _with_deadlines(rows):
    target = Target.objects.filter(test_id=OuterRef("frozen_code"))
    return (
        with_frozen_test(rows)
        .alias(receipt_day=TruncDate("accession__received_at", tzinfo=laboratory_zone()))
        .annotate(
            target_days=Subquery(target.values("business_days")),
            is_demo_target=Exists(target.filter(is_demo=True)),
            uses_demo_calendar=Exists(Holiday.objects.filter(active=True, is_demo=True)),
        )
        .annotate(due_day=BusinessDueDay("receipt_day", "target_days"))
    )


def with_due_days(rows):
    """Open orders (accessions.order_selectors.open_orders) with `target_days` and `due_day`, as
    the Turnaround list reads them: for the bench dashboard's section rows (turnaround.dashboard).
    Checks no role; the caller has."""
    return _with_deadlines(rows)


def _uncancelled():
    return OrderedTest.objects.exclude(status=OrderStatus.CANCELLED).exclude(
        accession__status=Status.CANCELLED
    )


def order_deadline(actor, order):
    """The order with its due day, or None for a missing or cancelled order/accession."""
    require_reader(actor)
    return (
        _with_deadlines(with_order_details(_uncancelled()))
        .filter(pk=getattr(order, "pk", order))
        .first()
    )


def filter_deadline(queryset, deadline, today):
    """Narrow an annotated open-order queryset to the deadline selected on the list."""
    if deadline == "overdue":
        return queryset.filter(due_day__lt=today)
    if deadline == "today":
        return queryset.filter(due_day=today)
    if deadline == "unscheduled":
        return queryset.filter(target_days__isnull=True)
    if not deadline:
        return queryset
    raise ValueError("Choose a turnaround deadline from the list.")


def scheduled_orders(actor, *, section=None, deadline="", today=None):
    """Open orders, STAT first then oldest receipt, with the current target and due day."""
    require_reader(actor)
    today = today or laboratory_today()
    rows = _with_deadlines(open_orders(today))
    if section is not None:
        rows = rows.filter(test__section=section)
    return filter_deadline(rows, deadline, today).order_by("queue", "pk")


def section_deadlines(actor, *, today=None):
    """Dashboard counts and list links use exactly the same open orders and local day."""
    today = today or laboratory_today()
    rows = scheduled_orders(actor, today=today)
    counts = {
        group["test__section_id"]: group
        for group in rows.order_by()
        .values("test__section_id")
        .annotate(
            overdue=Count("pk", filter=Q(due_day__lt=today)),
            due_today=Count("pk", filter=Q(due_day=today)),
            demo_targets=BoolOr("is_demo_target", filter=Q(target_days__isnull=False)),
            demo_calendar=BoolOr("uses_demo_calendar"),
        )
    }
    sections = list(Section.objects.filter(Q(is_active=True) | Q(pk__in=counts)))
    for section in sections:
        group = counts.get(section.pk, {})
        section.overdue = group.get("overdue", 0)
        section.due_today = group.get("due_today", 0)
    return {
        "sections": sections,
        "demo_targets": any(row["demo_targets"] for row in counts.values()),
        "demo_calendar": any(row["demo_calendar"] for row in counts.values()),
        "overdue": sum(row["overdue"] for row in counts.values()),
        "due_today": sum(row["due_today"] for row in counts.values()),
    }


def monthly_counts(actor, month):
    """One row per frozen test code for noncancelled orders received in the local month.

    Each order contributes to exactly one outcome. A finished order predating the completion
    record is kept in the separate unknown count whenever a target exists.
    """
    require_reader(actor)
    if type(month) is not date:
        raise ValueError("Choose a calendar month.")
    first = month.replace(day=1)
    last = month.replace(day=monthrange(month.year, month.month)[1])
    finished = Q(status__in=(OrderStatus.COMPLETE, OrderStatus.REVIEWED))
    has_target = Q(target_days__isnull=False)
    rows = (
        _with_deadlines(_uncancelled())
        .filter(receipt_day__range=(first, last))
        .alias(
            completed_day=TruncDate("turnaround_completion__completed_at", tzinfo=laboratory_zone())
        )
    )
    return list(
        rows.values("is_demo_target", "uses_demo_calendar", test_code=F("frozen_code"))
        .annotate(
            total=Count("pk"),
            no_target=Count("pk", filter=Q(target_days__isnull=True)),
            open_count=Count("pk", filter=has_target & Q(status__in=OPEN_STATUSES)),
            on_time=Count("pk", filter=finished & Q(completed_day__lte=F("due_day"))),
            late=Count("pk", filter=finished & Q(completed_day__gt=F("due_day"))),
            unknown_completion=Count(
                "pk", filter=finished & has_target & Q(completed_day__isnull=True)
            ),
        )
        .order_by("test_code")
    )
