"""Legal cases and their signatures. Lock the acting account, accession, then specimen."""

import json
from datetime import UTC, datetime

from allauth.account.adapter import get_adapter
from allauth.core import ratelimit
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.debug import sensitive_variables

from accessions.models import Accession
from accessions.permissions import require_receiver
from accessions.specimen_models import Specimen
from accessions.specimen_permissions import require_specimen_corrector, require_specimen_recorder
from accounts import confirmation
from accounts.acting import hold_actor
from accounts.models import User
from core import signoffs
from core.audit import record_event
from core.models import SignOffMeaning
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .chain import STALE, facts, read_chains
from .models import CustodyEvent, LegalCase

CANCELLED = "This accession is cancelled. Its custody record is read-only."
MARKED = "This accession is already marked as a legal case."
NO_PASSWORD = "You need a password on your account to sign a custody entry."
LAST_TRANSFER = (
    "This is the last transfer, so no other transfer names its recipient. "
    "Use Correct transfer to change the recipient."
)
SAME_NAME = "Enter the corrected name. It matches the current name."
OTHER_PARTY = (
    "Use a name other than the person who handed over this transfer and the recipient of the next."
)


def claim(actor, accession, chain=None, corrects_id=None, *, handover=False):
    """Bind the form to the account, action, revisions and complete specimen history it saw."""
    values = [actor.pk, accession.pk, accession.revision]
    if chain is not None:
        values.extend([chain.specimen.pk, chain.specimen.revision, chain.checksum, corrects_id])
    if handover:
        values.append("handover")
    return salted_hmac("custody.shown", json.dumps(values), algorithm="sha256").hexdigest()


def _check(shown, current):
    if not isinstance(shown, str) or not constant_time_compare(shown, current):
        raise ValidationError(STALE)


def _accession(pk):
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Custody records must be saved at READ COMMITTED isolation.")
    accession = Accession.objects.select_for_update().filter(pk=pk).first()
    if not accession:
        raise ValidationError("This accession is unavailable.")
    if accession.is_cancelled:
        raise ValidationError(CANCELLED)
    return accession


@transaction.atomic
def mark_case(*, actor, accession_id, shown):
    actor = hold_actor(actor)
    if actor is None:
        raise PermissionDenied
    require_receiver(actor)
    accession = _accession(accession_id)
    _check(shown, claim(actor, accession))
    if LegalCase.objects.filter(pk=accession.pk).exists():
        raise ValidationError(MARKED)
    case = LegalCase.objects.create(
        accession=accession,
        marked_by=actor,
        marked_name=signoffs.name_of(actor),
        marked_at=timezone.now(),
    )
    record_event(actor=actor, action="custody.marked", obj=case, after={"accession": accession.pk})
    return case


@sensitive_variables()
def _confirm_password(request, password):
    """Use the sign-in adapter and its failure history before opening the write transaction.
    Neither accept nor establish a reusable browser confirmation. Consume only this check.
    """
    user = request.user
    if not user.has_usable_password():
        raise ValidationError(NO_PASSWORD)
    if not isinstance(password, str) or not password:
        raise ValidationError({"confirm_password": "Enter your password to sign this entry."})
    if not ratelimit.consume(request, action="reauthenticate", user=user):
        raise ValidationError("Too many attempts to confirm it is you. Wait a minute and retry.")
    request.__dict__.pop(confirmation.CHECKED, None)
    try:
        accepted = get_adapter(request).reauthenticate(user, password)
    except ValidationError as error:
        raise ValidationError({"confirm_password": error.messages}) from None
    checked = request.__dict__.pop(confirmation.CHECKED, None)
    if not accepted or not checked:
        raise ValidationError({"confirm_password": "Incorrect password."})
    return checked


def _text(name, value):
    if not isinstance(value, str):
        raise ValidationError({name: "Enter text."})
    field = CustodyEvent._meta.get_field(name)
    text = value.strip()
    if (not text and not field.blank) or len(text) > field.max_length or "\x00" in text:
        raise ValidationError({name: f"Enter up to {field.max_length} characters."})
    if name != "reason" and not text.isprintable():
        raise ValidationError({name: "Use a single line of visible text."})
    return text


def _event(chain, corrects_id, *, handed_by, handed_to, occurred_at, seal, reason, pair=False):
    if not isinstance(occurred_at, datetime) or timezone.is_naive(occurred_at):
        raise ValidationError({"occurred_at": "Enter the date and time of the transfer."})
    try:
        instant = occurred_at.astimezone(UTC)
        local = instant.astimezone(occurred_at.tzinfo)
    except OverflowError, ValueError:
        raise ValidationError({"occurred_at": "Enter a valid transfer time."}) from None
    if local.replace(tzinfo=None) != occurred_at.replace(tzinfo=None):
        raise ValidationError({"occurred_at": "This local clock time does not exist."})
    if instant > timezone.now():
        raise ValidationError({"occurred_at": "The transfer time cannot be in the future."})
    transfer = len(chain.transfers) + 1
    if corrects_id is not None:
        target = next((e for e in chain.transfers.values() if e.pk == corrects_id), None)
        if target is None:
            raise ValidationError(STALE)
        transfer = target.transfer
    event = CustodyEvent(
        specimen=chain.specimen,
        case_id=chain.specimen.accession_id,
        number=len(chain.entries) + 1,
        transfer=transfer,
        corrects_id=corrects_id,
        handed_by=_text("handed_by", handed_by),
        handed_to=_text("handed_to", handed_to),
        occurred_at=instant,
        seal=_text("seal", seal),
        reason=_text("reason", reason),
    )
    if event.handed_by == event.handed_to:
        raise ValidationError({"handed_to": "Name two distinct parties."})
    chain.check_next(event, pair=pair)
    return event


@sensitive_variables()
def _hold(request, checked, authorize, accession_id, specimen_id):
    """In the write, after the password check: hold the acting account and recheck its role and
    that the checked password is still its own, then lock the accession and its specimen."""
    actor = hold_actor(request.user)
    if actor is None:
        raise PermissionDenied
    authorize(actor)
    # hold_actor protects access but allows password updates. Hold that field as well.
    share_lock(User, [actor.pk])
    actor.refresh_from_db()
    if not actor.has_usable_password() or not constant_time_compare(checked, actor.password):
        raise ValidationError({"confirm_password": "Your password changed. Enter it again."})
    accession = _accession(accession_id)
    if not LegalCase.objects.filter(pk=accession.pk).exists():
        raise ValidationError("This accession is not marked as a legal case.")
    specimen = (
        Specimen.objects.select_for_update().filter(pk=specimen_id, accession=accession).first()
    )
    if not specimen:
        raise ValidationError("This specimen does not belong to this accession.")
    authorize(actor)
    return actor, accession, specimen


def _sign(request, actor, accession, chain, event):
    """Sign `event` as the next entry of `chain`, chained to the checksum of the entry before it,
    and add it to the chain. The caller inserts it."""
    event.recorded_by = actor
    # Allocate the integer id first. The event can then be inserted once, with a required
    # one-to-one signature already naming that id. A rollback consumes no entry number.
    with connection.cursor() as cursor:
        cursor.execute("SELECT nextval(pg_get_serial_sequence('custody_custodyevent', 'id'))")
        event.pk = cursor.fetchone()[0]
    event.signature = signoffs.sign(
        signer=actor,
        meaning=SignOffMeaning.APPROVED,
        record_type=CustodyEvent._meta.label_lower,
        record_id=event.pk,
        facts=facts(accession, chain.specimen, event, chain.checksum),
        request_ref=getattr(request, "request_id", ""),
    )
    chain.verify(accession, event)
    return event


def _audit(actor, accession, event, action, **extra):
    # Party names, seals and the full correction reason stay in the signed record.
    record_event(
        actor=actor,
        action=action,
        obj=event,
        after={
            "accession": accession.pk,
            "specimen": event.specimen_id,
            "entry": event.number,
            "transfer": event.transfer,
            "signature": event.signature_id,
            "corrects": event.corrects_id,
            **extra,
        },
    )


@sensitive_variables()
def sign_transfer(
    *,
    request,
    accession_id,
    specimen_id,
    shown,
    confirm_password,
    handed_by,
    handed_to,
    occurred_at,
    seal,
    corrects_id=None,
    reason="",
):
    authorize = require_specimen_corrector if corrects_id is not None else require_specimen_recorder
    authorize(request.user)
    checked = _confirm_password(request, confirm_password)
    with transaction.atomic():
        actor, accession, specimen = _hold(request, checked, authorize, accession_id, specimen_id)
        chain = read_chains(accession, specimen)[specimen.pk]
        _check(shown, claim(actor, accession, chain, corrects_id))
        event = _event(
            chain,
            corrects_id,
            handed_by=handed_by,
            handed_to=handed_to,
            occurred_at=occurred_at,
            seal=seal,
            reason=reason,
        )
        _sign(request, actor, accession, chain, event)
        event.save(force_insert=True)
        _audit(actor, accession, event, "custody.corrected" if corrects_id else "custody.recorded")
        return event


@sensitive_variables()
def correct_handover(
    *, request, accession_id, specimen_id, entry_id, shown, confirm_password, name, reason
):
    """Rename the party who received one transfer and handed over the next. Two corrections with
    one reason, signed one after the other and committed together: the first replaces the
    recipient of the entry `entry_id`, the second the giver of the current entry of the following
    transfer. Every other detail of both entries stays as signed."""
    require_specimen_corrector(request.user)
    checked = _confirm_password(request, confirm_password)
    with transaction.atomic():
        actor, accession, specimen = _hold(
            request, checked, require_specimen_corrector, accession_id, specimen_id
        )
        chain = read_chains(accession, specimen)[specimen.pk]
        _check(shown, claim(actor, accession, chain, entry_id, handover=True))
        received = next((e for e in chain.transfers.values() if e.pk == entry_id), None)
        following = chain.transfers.get(received.transfer + 1) if received else None
        if following is None:
            raise ValidationError(STALE)
        try:
            name = _text("handed_to", name)
        except ValidationError as error:
            raise ValidationError({"name": error.message_dict["handed_to"]}) from None
        if name == received.handed_to:
            raise ValidationError({"name": SAME_NAME})
        if name in (received.handed_by, following.handed_to):
            raise ValidationError({"name": OTHER_PARTY})
        events = []
        for target, changed in ((received, "handed_to"), (following, "handed_by")):
            parties = {"handed_by": target.handed_by, "handed_to": target.handed_to, changed: name}
            event = _event(
                chain,
                target.pk,
                **parties,
                occurred_at=target.occurred_at,
                seal=target.seal,
                reason=reason,
                pair=target is received,
            )
            events.append(_sign(request, actor, accession, chain, event))
        if chain.pending is not None:
            raise ValidationError(STALE)
        for event in events:
            event.save(force_insert=True)
            _audit(
                actor,
                accession,
                event,
                "custody.handover_corrected",
                paired_with=event.paired_with,
            )
        return events
