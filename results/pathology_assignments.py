"""Change a case assignment or the laboratory's preliminary report deadline under lock."""

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils.crypto import constant_time_compare

from accessions.order_models import OrderedTest
from accounts.acting import hold_actors, holding
from accounts.models import User
from accounts.roles import require_role
from core.audit import record_event
from core.lab_profile import _lock_lab

from . import services, signout
from .case_models import CaseApproval, CaseSummary
from .pathology_models import (
    MAX_PRELIMINARY_HOURS,
    REASON_MAX,
    CaseAssignment,
    PreliminaryReportDeadline,
)
from .pathology_selectors import case_orders, latest_assignment, open_cases, preliminary_deadline
from .values import storable

STALE = "The case or its assignment changed. Check the current record before trying again."
CLOSED = "This case is closed to assignment."
ASSIGNEE = "Choose an active pathologist with the Pathologist role."
REASON = "Give a reason for changing the saved assignment or deadline."
DEADLINE_CHANGED = "The deadline changed. Check the current setting before saving."
ASSIGNMENT_SALT = "results.assignment.shown"
ASSIGNMENT_CLAIM_MAX = 512


def can_claim(user):
    # Only a Pathologist member can sign out the case, so only one can take or be given it.
    return signout.is_pathologist(user)


def assignment_claim(user, order, current):
    case = getattr(order, "necropsy_case", None)
    summary = approval = None
    if case is not None:
        summary = (
            CaseSummary.objects.filter(case=case)
            .order_by("-number")
            .values_list("pk", flat=True)
            .first()
        )
        approval = (
            CaseApproval.objects.filter(summary__case=case)
            .order_by("-pk")
            .values_list("pk", flat=True)
            .first()
        )
    return signing.Signer(salt=ASSIGNMENT_SALT).sign_object(
        [
            user.pk,
            order.pk,
            order.revision,
            order.accession.revision,
            order.specimen.revision,
            current.pk if current else None,
            case.pk if case else None,
            summary,
            approval,
        ]
    )


def original_assignment_claim(value, user, order):
    """A previously drawn claim this account can keep with its typed changes."""
    if not isinstance(value, str) or not value or len(value) > ASSIGNMENT_CLAIM_MAX:
        return ""
    try:
        facts = signing.Signer(salt=ASSIGNMENT_SALT).unsign_object(value)
    except signing.BadSignature:
        return ""
    return value if facts[:2] == [user.pk, order.pk] else ""


def _reason(value, previous):
    if not isinstance(value, str):
        raise ValidationError({"reason": "Write the reason as text."})
    try:
        storable(value)
    except ValidationError as error:
        raise ValidationError({"reason": error.messages}) from error
    cleaned = services.comment_text(value)
    if previous and not cleaned:
        raise ValidationError({"reason": REASON})
    if len(cleaned) > REASON_MAX:
        raise ValidationError({"reason": f"Use at most {REASON_MAX} characters."})
    return cleaned if previous else ""


@transaction.atomic
def assign_case(*, actor, order_id, shown, pathologist_id=None, reason="", claim=False):
    """A pathologist can only claim an unassigned order. A supervisor can also reassign or clear."""
    if not isinstance(actor, User) or actor.pk is None or actor._state.adding:
        raise PermissionDenied
    services._require_read_committed()
    order_id = services._key(order_id, "order", OrderedTest)
    if claim:
        pathologist_id = actor.pk
    elif pathologist_id is not None:
        pathologist_id = services._key(pathologist_id, "pathologist", User)
    participants = {actor.pk: actor}
    if pathologist_id is not None:
        participants.setdefault(pathologist_id, User(pk=pathologist_id))
    held = {account.pk: account for account in hold_actors(participants.values())}
    current_actor = held.get(actor.pk)
    if current_actor is None or (claim and not can_claim(current_actor)):
        raise PermissionDenied("Your role does not permit taking this case.")
    if not claim:
        require_role(current_actor, "supervisor")
    target = held.get(pathologist_id)
    if pathologist_id is not None and (target is None or not can_claim(target)):
        raise ValidationError({"pathologist": ASSIGNEE})

    # Lock the accession, specimen and order in the existing write order. Reviewed gross
    # findings still allow an assignment while the case summary awaits its own signature.
    order = services._locked_order(order_id, errors={})
    if not order.specimen.is_testable or not open_cases(case_orders()).filter(pk=order_id).exists():
        raise ValidationError(CLOSED)
    previous = latest_assignment(order_id)
    if not isinstance(shown, str) or not constant_time_compare(
        assignment_claim(current_actor, order, previous), shown
    ):
        raise ValidationError(STALE)
    before = previous.pathologist_id if previous else None
    if claim and before is not None:
        raise ValidationError("Someone has already taken this case.")
    if before == pathologist_id:
        raise ValidationError("Choose a different assignment before saving.")
    revision = CaseAssignment.objects.create(
        order=order,
        number=previous.number + 1 if previous else 1,
        pathologist=target,
        recorded_by=current_actor,
        reason=_reason(reason, previous),
    )
    record_event(
        actor=current_actor,
        action="results.case_assignment_changed",
        obj=revision,
        before={"pathologist": before},
        after={"order": order.pk, "pathologist": pathologist_id, "number": revision.number},
        reason=revision.reason,
    )
    return revision


@transaction.atomic
def set_preliminary_deadline(*, actor, expected_number, hours, reason=""):
    services._require_read_committed()
    with holding(actor) as current_actor:
        if current_actor is None:
            raise PermissionDenied
        require_role(current_actor, "supervisor")
        _lock_lab()
        previous = preliminary_deadline()
        number = previous.number if previous else 0
        before = previous.hours if previous else None
        if number != expected_number:
            raise ValidationError(DEADLINE_CHANGED)
        if hours is not None and (
            type(hours) is not int or not 1 <= hours <= MAX_PRELIMINARY_HOURS
        ):
            raise ValidationError({"hours": f"Enter 1 to {MAX_PRELIMINARY_HOURS} hours."})
        if hours == before:
            raise ValidationError("Enter a different deadline before saving.")
        revision = PreliminaryReportDeadline.objects.create(
            number=number + 1,
            hours=hours,
            recorded_by=current_actor,
            reason=_reason(reason, previous),
        )
        record_event(
            actor=current_actor,
            action="results.preliminary_deadline_changed",
            obj=revision,
            before={"hours": before},
            after={"hours": hours},
            reason=revision.reason,
        )
        return revision
