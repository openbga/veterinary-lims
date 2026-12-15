"""The queue and dashboard read the same specimen rows. Detail and writes read the same facts."""

import json
from dataclasses import dataclass

from django.db.models import Case, CharField, Exists, F, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.utils.crypto import salted_hmac

from accessions.days import laboratory_date, laboratory_zone
from accessions.models import Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_selectors import with_frozen_test
from accessions.specimen_models import TESTABLE, Specimen
from catalog.models import Test
from reports.models import Kind as ReportKind
from reports.models import ReportedOrder, ReportedState, ReportVersion

from .models import LOCATIONS, AppliedClass, Event, Kind, RetentionClass, Schedule


def _token(values):
    return salted_hmac("retention.reading", json.dumps(values), algorithm="sha256").hexdigest()


def class_claim(test, current):
    return _token([test.pk, test.revision, current.pk if current else None])


def tests_with_class():
    current = RetentionClass.objects.filter(test_id=OuterRef("pk")).order_by("-number")
    return Test.objects.only("code", "name", "is_active").annotate(
        class_name=Subquery(current.values("name")[:1]),
        version=Subquery(current.values("number")[:1]),
        days=Subquery(current.values("days")[:1]),
        positive_days=Subquery(current.values("positive_days")[:1]),
    )


def _schedules():
    """Compare the newest review only. Old versions stay in history, never becoming current again.

    The final release fixes the exact set of reviewed orders. Any new work takes the accession
    out of Final, and a subsequent release has its own id. Changes of class affect open entries
    only, never an outcome already recorded.
    """
    latest = ReportVersion.objects.filter(accession_id=OuterRef("specimen__accession_id")).order_by(
        "-number"
    )
    changed = AppliedClass.objects.filter(
        schedule_id=OuterRef("pk"),
        policy__test__retention_classes__number__gt=F("policy__number"),
    )
    same = Q(
        specimen_revision=F("specimen__revision"),
        accession_revision=F("specimen__accession__revision"),
        specimen__accession__status=Status.FINAL,
        report_id=Subquery(latest.values("pk")[:1]),
        zone=laboratory_zone().key,
    )
    return (
        Schedule.objects.filter(specimen_id=OuterRef("pk"))
        .annotate(
            current_day=Case(When(same & ~Exists(changed), then="due_on")),
            same_facts=same,
        )
        .order_by("-pk")
    )


@dataclass(frozen=True)
class Refusal:
    status: str  # what a list row shows instead of Needs review
    message: str  # why the review is refused, on the record and in the review form


# Why a retention review would be refused now, in the order they are checked. A specimen with
# none of these can be reviewed, and only such a specimen without a current date needs review.
REFUSALS = {
    "cancelled": Refusal("Accession cancelled", "The accession is cancelled."),
    "recorded": Refusal("Disposal recorded", "Disposal has already been recorded."),
    "no_orders": Refusal("No eligible orders", "No eligible orders on this specimen."),
    "not_final": Refusal(
        "Awaiting final report",
        "A current final report must include every noncancelled order as reviewed.",
    ),
    "no_class": Refusal(
        "No retention class", "A supervisor needs to set a retention class for every test below."
    ),
}


def _refusal():
    """The one rule for whether a review is possible: a REFUSALS key, or "" when it is.

    The review service, the record, the Needs review filter and its counts all read this
    annotation. It needs the `last_kind` annotation and the `latest_kind` alias of specimens().
    """
    orders = OrderedTest.objects.filter(specimen_id=OuterRef("pk")).exclude(
        status=OrderStatus.CANCELLED
    )
    # A reviewed row for the order in its accession's latest report version.
    reported = ReportedOrder.objects.filter(
        order_id=OuterRef("pk"),
        state=ReportedState.REVIEWED,
        version_id=Subquery(
            ReportVersion.objects.filter(accession_id=OuterRef(OuterRef("accession_id")))
            .order_by("-number")
            .values("pk")[:1]
        ),
    )
    classes = RetentionClass.objects.filter(test_id=OuterRef("test_id"))
    return Case(
        When(accession__status=Status.CANCELLED, then=Value("cancelled")),
        When(last_kind=Kind.DISPOSAL, then=Value("recorded")),
        When(
            Q(parent__isnull=True) & ~Q(decision__in=TESTABLE) | ~Exists(orders),
            then=Value("no_orders"),
        ),
        When(
            ~Q(accession__status=Status.FINAL)
            | ~Q(latest_kind=ReportKind.FINAL)
            | Exists(orders.filter(~Q(status=OrderStatus.REVIEWED) | ~Exists(reported))),
            then=Value("not_final"),
        ),
        When(Exists(orders.filter(~Exists(classes))), then=Value("no_class")),
        default=Value(""),
        output_field=CharField(),
    )


def specimens():
    """Use scalar subqueries so a specimen appears once even with several orders and entries."""
    events = Event.objects.filter(specimen_id=OuterRef("pk")).order_by("-pk")
    locations = events.filter(kind__in=LOCATIONS)
    reviews = _schedules()
    reports = ReportVersion.objects.filter(accession_id=OuterRef("accession_id")).order_by(
        "-number"
    )
    return (
        Specimen.objects.select_related("accession", "parent")
        .only(
            "code",
            "decision",
            "is_demonstration",
            "revision",
            "parent__code",
            "parent__is_demonstration",
            "made_on",
            "accession__number",
            "accession__status",
            "accession__received_at",
            "accession__revision",
        )
        .annotate(
            last_kind=Subquery(events.values("kind")[:1]),
            location_ref=Subquery(locations.values("location")[:1]),
            same_facts=Subquery(reviews.values("same_facts")[:1]),
        )
        .alias(latest_kind=Coalesce(Subquery(reports.values("kind")[:1]), Value("")))
        .annotate(
            due_day=Case(
                When(last_kind=Kind.DISPOSAL, then=None),
                default=Subquery(reviews.values("current_day")[:1]),
            ),
            recorded=Case(When(last_kind=Kind.DISPOSAL, then=True), default=False),
            refusal=_refusal(),
        )
    )


def filter_state(rows, state, today):
    if state == "due":
        return rows.filter(due_day__lte=today)
    if state == "scheduled":
        return rows.filter(due_day__gt=today)
    if state == "review":
        # No current date, and a supervisor can review it now (the same rule the service uses).
        return rows.filter(due_day__isnull=True, refusal="")
    if state == "recorded":
        return rows.filter(recorded=True)
    return rows


@dataclass(frozen=True)
class OrderRow:
    order: OrderedTest
    reported: ReportedOrder | None
    policy: RetentionClass | None


@dataclass(frozen=True)
class Reading:
    specimen: Specimen
    report: ReportVersion | None
    orders: list[OrderRow]
    schedule: Schedule | None
    event: Event | None
    location: Event | None

    @property
    def released_on(self):
        if self.report and self.report.kind == ReportKind.FINAL:
            return laboratory_date(self.report.released_at)

    @property
    def blocked(self):
        if self.specimen.accession.status == Status.CANCELLED:
            return REFUSALS["cancelled"].message
        if self.specimen.recorded:
            return REFUSALS["recorded"].message
        return ""

    @property
    def review_block(self):
        """The specimen's `refusal` annotation (specimens()), read in the same snapshot or lock."""
        refusal = self.specimen.refusal
        return REFUSALS[refusal].message if refusal else ""

    def disposal_block(self, today):
        if reason := self.review_block:
            return reason
        if self.specimen.due_day is None:
            return "A supervisor needs to review retention for the current records."
        if self.specimen.due_day > today:
            return f"The first due day is {self.specimen.due_day}."
        return ""

    def claim(self, action):
        """A form covers this action, the whole review and any concurrent entry."""
        return _token(
            [
                action,
                self.specimen.pk,
                self.specimen.revision,
                self.specimen.accession.revision,
                self.specimen.accession.status,
                laboratory_zone().key,
                self.report.pk if self.report else None,
                self.schedule.pk if self.schedule else None,
                self.event.pk if self.event else None,
                [
                    (row.order.pk, row.order.revision, row.policy.pk if row.policy else None)
                    for row in self.orders
                ],
            ]
        )


def read(specimen):
    """After authorization, in the page's snapshot or the accession's lock."""
    report = (
        ReportVersion.objects.filter(accession_id=specimen.accession_id)
        .only("code", "kind", "released_at")
        .order_by("-number")
        .first()
    )
    orders = list(
        with_frozen_test(OrderedTest.objects.filter(specimen=specimen))
        .exclude(status=OrderStatus.CANCELLED)
        .only("test_id", "revision", "status")
        .annotate(code=F("frozen_code"))
        .order_by("pk")
    )
    classes = {
        policy.test_id: policy
        for policy in RetentionClass.objects.filter(test_id__in=[order.test_id for order in orders])
        .only("test_id", "number", "name", "days", "positive_days")
        .order_by("test_id", "-number")
        .distinct("test_id")
    }
    reported = (
        {
            row.order_id: row
            for row in ReportedOrder.objects.filter(
                version=report, order__specimen=specimen, state=ReportedState.REVIEWED
            ).only("order_id")
        }
        if report
        else {}
    )
    events = (
        Event.objects.filter(specimen=specimen)
        .only("kind", "location", "occurred_at", "recorded_at", "recorded_by_id")
        .order_by("-pk")
    )
    return Reading(
        specimen,
        report,
        [OrderRow(order, reported.get(order.pk), classes.get(order.test_id)) for order in orders],
        Schedule.objects.filter(specimen=specimen).order_by("-pk").first(),
        events.select_related("recorded_by")
        .only(
            "kind",
            "location",
            "occurred_at",
            "recorded_at",
            "recorded_by__first_name",
            "recorded_by__last_name",
            "recorded_by__username",
        )
        .first(),
        events.filter(kind__in=LOCATIONS).first(),
    )
