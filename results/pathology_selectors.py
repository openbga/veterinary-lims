"""Case worklists use the ordered revision and the latest assignment, inside one staff reading."""

from datetime import timedelta

from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce, Concat, NullIf, Trim
from django.utils import timezone

from accessions.models import Priority, Status
from accessions.order_models import OPEN_STATUSES, OrderedTest, OrderStatus
from accessions.order_selectors import Row, with_order_details
from accessions.specimen_models import TESTABLE
from accounts.models import User
from catalog.models import ResultKind
from reports.models import ReportedOrder, ReportedState
from turnaround.selectors import with_due_days

from . import signout
from .case_selectors import BODY_CODE, awaiting_summary, can_open
from .pathology_models import CaseAssignment, PreliminaryReportDeadline

ASSIGNMENT_ROLES = ("supervisor", "pathologist")


def eligible_pathologists():
    """Members of the Pathologist role, who alone can sign out the case they are given."""
    return User.objects.filter(
        is_active=True, client__isnull=True, groups__name=signout.SIGNING_ROLE
    ).distinct()


def latest_assignment(order_id):
    return (
        CaseAssignment.objects.filter(order_id=order_id)
        .select_related("pathologist", "recorded_by")
        .order_by("-number")
        .first()
    )


def preliminary_deadline():
    return PreliminaryReportDeadline.objects.first()


def preliminary_enabled():
    """SQL: the laboratory's current deadline sets hours, so the alert is on."""
    current = PreliminaryReportDeadline.objects.order_by("-number").values("number")[:1]
    return Exists(
        PreliminaryReportDeadline.objects.filter(number=Subquery(current), hours__isnull=False)
    )


def _uncancelled():
    return OrderedTest.objects.exclude(accession__status=Status.CANCELLED).exclude(
        status=OrderStatus.CANCELLED
    )


def _narrative():
    return Q(test_revision__content__components__contains=[{"kind": ResultKind.NARRATIVE}])


def _body_order():
    # The same frozen test and specimen shape that allows Record necropsy case.
    return Q(
        status=OrderStatus.ORDERED,
        specimen__parent__isnull=True,
        specimen__specimen_type__code=BODY_CODE,
        specimen__decision__in=TESTABLE,
        test_revision__content__components__0__kind=ResultKind.TEXT,
        test_revision__content__components__1__isnull=True,
    )


def is_case_order(order, components):
    return (
        hasattr(order, "necropsy_case")
        or any(line.kind == ResultKind.NARRATIVE for line in components)
        or can_open(order)
    )


def case_orders():
    return _uncancelled().filter(_narrative() | _body_order() | Q(necropsy_case__isnull=False))


def open_cases(rows):
    return rows.filter(Q(status__in=(*OPEN_STATUSES, OrderStatus.COMPLETE)) | Q(awaiting_summary()))


def outside_section(rows):
    siblings = (
        _uncancelled()
        .filter(accession_id=OuterRef("accession_id"), status__in=OPEN_STATUSES)
        .exclude(
            test_revision__content__test__section__id=OuterRef(
                "test_revision__content__test__section__id"
            )
        )
        .order_by()
        .values("accession_id")
        .annotate(total=Count("pk"))
        .values("total")
    )
    return rows.annotate(
        outside_section_count=Coalesce(Subquery(siblings, output_field=IntegerField()), 0)
    )


def worklist_rows(user):
    assignment = CaseAssignment.objects.filter(order_id=OuterRef("pk")).order_by("-number")
    rows = (
        with_order_details(case_orders())
        # Whom each case is about, named under its accession number: the submitter, the owner, and
        # the specimen's own subject with what its name and signalment read (the animal, the
        # copied species and breed, a pool), in the list's one query.
        .select_related(
            "necropsy_case__first_finding",
            "accession__submitter",
            "accession__owner",
            "specimen__subject__animal",
            "specimen__subject__species",
            "specimen__subject__breed",
            "specimen__subject__pool",
        )
        .alias(
            urgency=Case(When(priority=Priority.STAT, then=Value(0)), default=Value(1)),
            queue=Row(F("urgency"), F("accession__received_at")),
        )
        .annotate(
            current_pathologist_id=Subquery(assignment.values("pathologist_id")[:1]),
            case_summary_signed=Case(
                When(necropsy_case__isnull=False, then=~awaiting_summary()), default=False
            ),
        )
    )
    assigned = User.objects.filter(pk=OuterRef("current_pathologist_id")).annotate(
        assignment_name=Coalesce(
            NullIf(Trim(Concat("first_name", Value(" "), "last_name")), Value("")),
            F("username"),
        )
    )
    rows = rows.annotate(
        pathologist_name=Subquery(assigned.values("assignment_name")[:1]),
        pathologist_eligible=Exists(
            eligible_pathologists().filter(pk=OuterRef("current_pathologist_id"))
        ),
    )
    # An assignee who loses the role still appears in history. Check current
    # eligibility in the same statement as the list and its dashboard counts.
    rows = rows.annotate(
        mine=Case(
            When(current_pathologist_id=user.pk, pathologist_eligible=True, then=True),
            default=False,
        )
    )
    return with_due_days(outside_section(rows))


def late_preliminary_reports(rows):
    setting = preliminary_deadline()
    if setting is None or setting.hours is None:
        return rows.none()
    # Only a released version that reports this order's reviewed findings clears it. Every version
    # lists the accession's orders, so one that shows this order as pending does not.
    reported = ReportedOrder.objects.filter(order_id=OuterRef("pk"), state=ReportedState.REVIEWED)
    return rows.filter(
        ~Exists(reported),
        necropsy_case__first_finding__changed_at__lt=timezone.now()
        - timedelta(hours=setting.hours),
    )
