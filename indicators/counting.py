"""One definition of each source for live totals, individual lists and month close.

The scheduler reads all five sources in ONE statement at READ COMMITTED. A target, a
decision or an acceptance committed midway cannot split the count and its records.
A page uses the same projections inside one_reading, grouping in PostgreSQL so it
never loads a year's worth of individual records.

Turnaround also depends on the laboratory day of counting: an open order whose due day
is before it counts as late. A close uses its own day, a page uses today.
"""

from dataclasses import dataclass

from django.db.models import Case, CharField, Count, F, Q, Value, When
from django.db.models.functions import Coalesce, JSONObject, TruncDate, TruncMonth

from accessions.days import day_start, laboratory_zone
from accessions.models import Accession, Status
from accessions.order_models import OPEN_STATUSES, OrderedTest, OrderStatus
from accessions.specimen_models import Decision
from accessions.specimen_selectors import received_specimens
from reports.models import ReportVersion
from results.review_models import Decision as ReviewDecision
from results.review_models import Review
from turnaround.selectors import with_due_days

from .models import Member

FIELDS = ("family", "record_id", "outcome", "section_code", "reason_code", "cancelled", "evidence")
ORDER_FAMILIES = ("reviewed", "turnaround")
# Each turnaround order has exactly one outcome. Orders not yet due stay out of the share.
FINISHED = ("on-time", "late")
COUNTED = (*FINISHED, "overdue")


@dataclass(frozen=True)
class Measure:
    label: str
    family: str
    filters: dict


# The denominator has a link of its own, even when it is zero.
MEASURES = {
    "received": Measure("Accessions received", "accessions", {}),
    "decided": Measure("Specimens decided", "specimens", {"cancelled": False}),
    "reviewed": Measure("Orders reviewed", "reviewed", {}),
    "decisions": Measure("Receipt decisions", "specimens", {}),
    "rejected": Measure("Rejected", "specimens", {"outcome": Decision.REJECTED}),
    "deviation": Measure("Accepted with a deviation", "specimens", {"outcome": Decision.DEVIATION}),
    "counted": Measure("Finished or open past due", "turnaround", {"outcome__in": COUNTED}),
    "on-time": Measure("Finished on time", "turnaround", {"outcome": "on-time"}),
    "finished": Measure(
        "Finished with a target and known first completion",
        "turnaround",
        {"outcome__in": FINISHED},
    ),
    "overdue": Measure("Open past due, counted late", "turnaround", {"outcome": "overdue"}),
    "not-yet-due": Measure("Open, not yet due", "turnaround", {"outcome": "not-yet-due"}),
    "released": Measure("Versions released", "versions", {}),
    "amended": Measure("Amended versions", "versions", {"outcome": "amended"}),
}


def _source(
    rows,
    family,
    instant,
    first,
    end,
    code,
    *,
    key="pk",
    outcome=None,
    section=None,
    reason=None,
    cancelled=None,
    **extra,
):
    """A small, typed projection shared with Member. The end is exclusive."""
    labels = {}
    section_code = reason_code = Value("")
    if section:
        section_code = F(f"{section}__code")
        labels["section"] = F(f"{section}__name")
    if reason:
        reason_code = Coalesce(f"{reason}__code", Value(""))
        labels["reason"] = F(f"{reason}__label")
    return (
        rows.filter(**{f"{instant}__gte": day_start(first), f"{instant}__lt": day_start(end)})
        .order_by()
        .annotate(
            family=Value(family),
            record_id=F(key),
            section_code=section_code,
            reason_code=reason_code,
            outcome=Value("") if outcome is None else outcome,
            cancelled=Value(False) if cancelled is None else cancelled,
            measured_month=TruncMonth(instant, tzinfo=laboratory_zone()),
            section_name=labels.get("section", Value("")),
            reason_name=labels.get("reason", Value("")),
            evidence=JSONObject(code=code, at=instant, **labels, **extra),
        )
    )


def sources(first, end, counted_on):
    """The dates of the four clocks and the query each measure narrows.

    Worklists group orders under the test's current section. Its code and name are
    copied at close. The numeric target is looked up by the ordered revision's code.

    A known first completion decides turnaround, whatever the order's status now: an
    amendment that reopens the order leaves it. An order never completed is open. It
    is late once its due day is before `counted_on`, the laboratory day of counting.
    An order finished at an unknown time stays out, even after it reopens.
    """
    reviewed = (
        Review.objects.filter(decision=ReviewDecision.ACCEPTED)
        .exclude(order__status=OrderStatus.CANCELLED)
        .exclude(order__accession__status=Status.CANCELLED)
    )
    turnaround = (
        with_due_days(
            OrderedTest.objects.filter(
                Q(turnaround_completion__completed_at__isnull=False)
                | Q(status__in=OPEN_STATUSES, turnaround_completion__isnull=True)
            )
            .exclude(status=OrderStatus.CANCELLED)
            .exclude(accession__status=Status.CANCELLED)
        )
        .filter(target_days__isnull=False)
        .alias(
            completed_day=TruncDate("turnaround_completion__completed_at", tzinfo=laboratory_zone())
        )
    )
    return {
        "accessions": _source(
            Accession.objects.exclude(status=Status.CANCELLED),
            "accessions",
            "received_at",
            first,
            end,
            "number",
        ),
        "specimens": _source(
            received_specimens().exclude(decision=Decision.PENDING),
            "specimens",
            "decided_at",
            first,
            end,
            "code",
            outcome=F("decision"),
            reason="rejection_reason",
            cancelled=Q(accession__status=Status.CANCELLED),
            demo="is_demonstration",
        ),
        "reviewed": _source(
            reviewed,
            "reviewed",
            "reviewed_at",
            first,
            end,
            "order__specimen__code",
            key="order_id",
            section="order__test__section",
            test="order__test_revision__content__test__code",
            demo="order__specimen__is_demonstration",
        ),
        "turnaround": _source(
            turnaround,
            "turnaround",
            "accession__received_at",
            first,
            end,
            "specimen__code",
            section="test__section",
            outcome=Case(
                When(completed_day__lte=F("due_day"), then=Value("on-time")),
                When(completed_day__isnull=False, then=Value("late")),
                When(due_day__lt=counted_on, then=Value("overdue")),
                default=Value("not-yet-due"),
                output_field=CharField(),
            ),
            test="frozen_code",
            target="target_days",
            due="due_day",
            completed="turnaround_completion__completed_at",
            demo="specimen__is_demonstration",
        ),
        "versions": _source(
            ReportVersion.objects.all(),
            "versions",
            "released_at",
            first,
            end,
            "code",
            outcome=Case(
                When(amendment_id__isnull=False, then=Value("amended")),
                default=F("kind"),
                output_field=CharField(),
            ),
        ),
    }


def _members(family, rows):
    # One order once per month, even after a second acceptance for an amendment.
    # Both callers have already restricted the clock to exactly one local month.
    if family == "reviewed":
        rows = rows.order_by("order_id", "-reviewed_at", "-pk").distinct("order_id")
    return rows.values(*FIELDS)


def records(measure, first, end, counted_on, *, revision=None, section="", reason=""):
    """The caller has checked the supervisor and the chosen revision. A saved count
    lists its saved records. A live list uses the same day of counting as its figure."""
    family = measure.family
    if revision:
        rows = Member.objects.filter(revision=revision, family=family)
    else:
        rows = sources(first, end, counted_on)[family]
    rows = rows.filter(**measure.filters)
    if section:
        rows = rows.filter(section_code=section)
    if reason:
        rows = rows.filter(reason_code=reason)
    if not revision and family == "reviewed":
        return _members(family, rows)
    return rows.order_by("record_id").values(*FIELDS)


def empty_totals():
    return {**dict.fromkeys(MEASURES, 0), "sections": {}, "reasons": {}}


# The measures each section of an order measure breaks down.
SECTION_MEASURES = tuple(key for key, m in MEASURES.items() if m.family in ORDER_FAMILIES)


def _matches(row, filters):
    """Python's reading of a measure's filters, as records() applies them in SQL."""
    for lookup, wanted in filters.items():
        field, _, test = lookup.partition("__")
        if (row[field] not in wanted) if test == "in" else (row[field] != wanted):
            return False
    return True


def _count(totals, row, n, section_name, reason_name):
    section = None
    if row["section_code"]:
        section = totals["sections"].setdefault(
            row["section_code"], {"name": section_name, **dict.fromkeys(SECTION_MEASURES, 0)}
        )
    if row["reason_code"]:
        reason = totals["reasons"].setdefault(
            row["reason_code"], {"label": reason_name, "count": 0}
        )
        reason["count"] += n
    for key, measure in MEASURES.items():
        if row["family"] == measure.family and _matches(row, measure.filters):
            totals[key] += n
            if section:
                section[key] += n


def live_totals(first, end, counted_on):
    """Group just the open period. A caller may also need months awaiting first close."""
    totals = {}
    for family, rows in sources(first, end, counted_on).items():
        grouped = rows.values(
            "measured_month",
            "family",
            "outcome",
            "section_code",
            "section_name",
            "reason_code",
            "reason_name",
            "cancelled",
        ).annotate(n=Count("record_id", distinct=family == "reviewed"))
        for row in grouped:
            month = row["measured_month"].date()
            counts = totals.setdefault(month, empty_totals())
            _count(counts, row, row["n"], row["section_name"], row["reason_name"])
    return totals


def capture(first, end, counted_on):
    """One statement for a month's membership. The saved totals come from those very rows."""
    projections = [_members(name, rows) for name, rows in sources(first, end, counted_on).items()]
    totals = empty_totals()
    members = []
    for row in projections[0].union(*projections[1:], all=True).iterator():
        evidence = row["evidence"]
        _count(totals, row, 1, evidence.get("section"), evidence.get("reason"))
        members.append(Member(**row))
    return totals, members
