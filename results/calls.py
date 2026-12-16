"""Record a call about one or more values, without changing an order or its review."""

from datetime import UTC, datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accounts.acting import hold_actor
from accounts.roles import has_role
from core.audit import record_event

from .call_selectors import corrected_at
from .models import TEXT_MAX, CallLine, CallMethod, Result, ResultCall, ResultRevision
from .services import _held, _require_read_committed
from .values import storable

STALE = "A selected result changed or is unavailable. Check the revisions and select again."
CORRECTED_BEFORE = (
    "A selected earlier revision was corrected before the call time. Check the call time "
    "or select the revision that was current then."
)
ONE_PER_LINE = "Select one revision of each line."
CORRECTED = "This call has already been corrected. Check the call log."
CANCELLED = "Calls cannot be recorded on a cancelled accession."
RECIPIENT_MAX = ResultCall._meta.get_field("recipient").max_length


def can_correct(actor, call, *, roles=None):
    """After the entrant check, only the caller or a supervisor can correct this record."""
    return actor.pk == call.caller_id or (
        "supervisor" in roles if roles is not None else has_role(actor, "supervisor")
    )


def _text(value, field, limit):
    if not isinstance(value, str):
        raise ValidationError({field: "Enter text."})
    value = storable(value).strip()
    if len(value) > limit:
        raise ValidationError({field: f"Enter {limit} characters or fewer."})
    return value


def _prior_call(actor, accession, replaces_id):
    call = (
        ResultCall.objects.select_for_update().filter(accession=accession, pk=replaces_id).first()
    )
    if call is None or not can_correct(actor, call):
        raise PermissionDenied
    if call.withdrawn or ResultCall.objects.filter(replaces=call).exists():
        raise ValidationError(CORRECTED)
    return call


def _revisions(accession, revision_ids, original, called_at):
    """Serialize with entry and review. A line's current revision can always be given. A
    superseded revision only if it was critical and corrected after the call time, or if
    the call being corrected already names it."""
    if not revision_ids:
        raise ValidationError({"revisions": "Select at least one result."})
    if (
        not isinstance(revision_ids, (tuple, list))
        or any(type(pk) is not int or pk <= 0 for pk in revision_ids)
        or len(set(revision_ids)) != len(revision_ids)
    ):
        raise ValidationError({"revisions": STALE})
    offered = ResultRevision.objects.filter(
        pk__in=revision_ids, result__order__accession=accession, not_done_reason=""
    )
    order_ids = offered.order_by().values("result__order_id")
    orders = list(
        OrderedTest.objects.select_for_update()
        .filter(pk__in=order_ids, accession=accession)
        .exclude(status=OrderStatus.CANCELLED)
        .order_by("pk")
        .values_list("pk", flat=True)
    )
    # Always hold current lines first, then the immutable revision rows by primary key.
    results = dict(
        Result.objects.select_for_update()
        .filter(pk__in=offered.order_by().values("result_id"), order_id__in=orders)
        .order_by("pk")
        .values_list("pk", "revision")
    )
    revisions = list(
        offered.annotate(corrected_at=corrected_at()).select_for_update(of=("self",)).order_by("pk")
    )
    if len(revisions) != len(revision_ids):
        raise ValidationError({"revisions": STALE})
    if len({revision.result_id for revision in revisions}) != len(revisions):
        raise ValidationError({"revisions": ONE_PER_LINE})
    if len(results) != len(revisions):
        raise ValidationError({"revisions": STALE})
    for revision in revisions:
        if revision.pk not in original and results[revision.result_id] != revision.number:
            # A critical value given before it was corrected: the log must still show it.
            if not revision.critical_flag or revision.corrected_at is None:
                raise ValidationError({"revisions": STALE})
            if revision.corrected_at <= called_at:
                raise ValidationError({"revisions": CORRECTED_BEFORE})
        # Laboratory forms record a minute. Entry during that minute is possible.
        if called_at < revision.changed_at.astimezone(UTC).replace(second=0, microsecond=0):
            raise ValidationError({"called_at": "The call cannot precede a selected result."})
    return revisions


@transaction.atomic
def record_call(
    *,
    actor,
    accession_id,
    revision_ids,
    recipient,
    method,
    called_at,
    read_back,
    replaces_id=None,
    reason="",
    withdraw=False,
):
    """Append an attributed record and its links, or a correction with the previous caller."""
    _held(actor)
    actor = _held(hold_actor(actor))
    _require_read_committed()
    if type(accession_id) is not int or (replaces_id is not None and type(replaces_id) is not int):
        raise ValidationError("Choose a valid record.")
    accession = Accession.objects.select_for_update().filter(pk=accession_id).first()
    if accession is None or accession.is_cancelled:
        raise ValidationError(CANCELLED)
    previous = None
    original = set()
    reason = _text(reason, "reason", TEXT_MAX)
    if type(withdraw) is not bool:
        raise ValidationError("Choose whether to withdraw the call.")
    if replaces_id is not None:
        previous = _prior_call(actor, accession, replaces_id)
        original = set(previous.lines.values_list("revision_id", flat=True))
        if not reason:
            raise ValidationError({"reason": "Give a reason for correcting this call."})
    elif reason or withdraw:
        raise ValidationError("Choose a call to correct.")
    recorded_at = timezone.now()
    if withdraw:
        recipient, method = previous.recipient, previous.method
        called_at, read_back = previous.called_at, previous.read_back
        revisions = []
    else:
        recipient = _text(recipient, "recipient", RECIPIENT_MAX)
        if not recipient:
            raise ValidationError({"recipient": "Name the person who received the results."})
        if method not in CallMethod.values:
            raise ValidationError({"method": "Choose telephone or in person."})
        if type(read_back) is not bool:
            raise ValidationError({"read_back": "Say whether the results were read back."})
        if not isinstance(called_at, datetime) or timezone.is_naive(called_at):
            raise ValidationError({"called_at": "Enter the call time in the laboratory time zone."})
        called_at = called_at.astimezone(UTC)
        if called_at > recorded_at:
            raise ValidationError({"called_at": "The call cannot be in the future."})
        revisions = _revisions(accession, revision_ids, original, called_at)
        if (
            previous
            and set(revision_ids) == original
            and previous.recipient == recipient
            and previous.method == method
            and previous.called_at == called_at
            and previous.read_back == read_back
        ):
            raise ValidationError(
                "Nothing changed. Record a separate call for another conversation."
            )
    call = ResultCall.objects.create(
        accession=accession,
        caller_id=previous.caller_id if previous else actor.pk,
        called_at=called_at,
        recipient=recipient,
        method=method,
        read_back=read_back,
        recorded_by=actor,
        recorded_at=recorded_at,
        replaces=previous,
        reason=reason,
        line_count=len(revisions),
    )
    CallLine.objects.bulk_create([CallLine(call=call, revision=r) for r in revisions])
    # Free text, times of contact and result values belong only in the staff call log.
    action = "withdrawn" if withdraw else "corrected" if previous else "recorded"
    record_event(
        actor=actor,
        action=f"resultcall.{action}",
        obj=call,
        after={
            "accession": accession.pk,
            "replaces": replaces_id,
            "revisions": [r.pk for r in revisions],
        },
    )
    return call
