"""Administrative history for referrals.

Every change holds the account, accession, specimen and order, then the referral
and current file. Result entry, review, amendments and release take the same
accession lock. Advancing the order revision also invalidates a result or review
form drawn against another source. A register edit locks only the laboratory.
"""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext_noop

from accessions.days import laboratory_date, laboratory_today
from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.permissions import RECEIVE_ROLES
from accessions.specimen_models import Specimen
from accounts.acting import hold_actor, holding
from accounts.models import User
from accounts.roles import require_role
from attachments.models import Attachment
from attachments.services import attach, withdraw_attachment
from core.audit import record_event, snapshot
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock
from results.corrections import correction_of
from results.models import Result
from results.services import _move_status
from results.values import storable

from .models import Laboratory, Referral

_CHANGE = object()
# Marked for translation: what a person can be refused on a form, which words it in their language
# (clients.forms.WordedRefusals). The other refusals guard calls that no form makes: the action is
# not offered then, or the order has moved on since the form was drawn (STALE).
STALE = gettext_noop(
    "The order or referral changed. Reopen it and check the current record before saving."
)
LAB_CHANGED = gettext_noop("This laboratory changed. Check its current name, status and deadline.")
LAB_UNCHANGED = gettext_noop("The laboratory details have not changed.")
LAB_TAKEN = gettext_noop("Another laboratory already uses this code or active name.")
NOT_OPEN = "A cancelled order or accession cannot take a referral or a report."
REVIEWED = "A reviewed source is locked. Reopen its results in an amendment to correct it."
# On the referral's page, in the person's language too.
ALL_LINES = gettext_noop(
    "Select every result of this order in the amendment to replace its report."
)
WAITING = "Record the referral laboratory’s report before entering results."
REPLACE = "The referral report was withdrawn. Record a replacement before entering results."
RECHECK = "Check the saved lines against the new referral report and save them with a reason."


def _require(actor, *roles):
    if not isinstance(actor, User):
        raise PermissionDenied
    require_role(actor, *roles)
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Referral changes require READ COMMITTED isolation.")


def _text(value, field, *, required=True):
    if not isinstance(value, str):
        raise ValidationError({field: "Enter text."})
    value = storable(value).strip()
    if required and not value:
        raise ValidationError({field: "This field is required."})
    return value


def _key(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValidationError("Choose a record from the list.")
    return value


@transaction.atomic
def save_laboratory(
    *,
    actor,
    name,
    deadline_days,
    is_active=True,
    code=None,
    laboratory_id=None,
    expected_revision=None,
    reason="",
):
    """A stable code. Retiring the entry prevents new assignments only."""
    current = hold_actor(actor)
    _require(current, "supervisor")
    if deadline_days is not None and (
        type(deadline_days) is not int or not 0 <= deadline_days <= 32767
    ):
        raise ValidationError({"deadline_days": "Enter 0 to 32767 whole days or leave blank."})
    if type(is_active) is not bool:
        raise ValidationError({"is_active": "Choose active or retired."})
    creating = laboratory_id is None
    if creating:
        if not is_active or reason or expected_revision is not None:
            raise ValidationError("A new laboratory starts active, with no correction reason.")
        laboratory = Laboratory(code=_text(code, "code").upper())
        before = {}
    else:
        laboratory = Laboratory.objects.select_for_update().filter(pk=_key(laboratory_id)).first()
        # A revision that cannot be one (0, on typing kept without it: accounts.kept) is stale too.
        if (
            laboratory is None
            or type(expected_revision) is not int
            or laboratory.revision != expected_revision
        ):
            raise ValidationError(LAB_CHANGED)
        if code is not None:
            raise ValidationError("A laboratory’s code cannot change.")
        reason = _text(reason, "reason")
        if len(reason) > 2000:
            raise ValidationError({"reason": "Keep the reason to 2000 characters."})
        before = snapshot(laboratory)
        laboratory.revision += 1
    laboratory.name = _text(name, "name")
    laboratory.deadline_days = deadline_days
    laboratory.is_active = is_active
    laboratory.full_clean()
    if before == snapshot(laboratory):
        raise ValidationError(LAB_UNCHANGED)
    try:
        with transaction.atomic():
            laboratory.save()
    except IntegrityError as error:
        if getattr(error.__cause__, "sqlstate", None) != "23505":
            raise
        raise ValidationError(LAB_TAKEN) from error
    record_event(
        actor=current,
        action="laboratory.created" if creating else "laboratory.changed",
        obj=laboratory,
        before=before,
        after=snapshot(laboratory),
        reason=reason,
    )
    return laboratory


def order_state(order):
    """Bind the displayed order, subject, specimen and receipt to this action."""
    values = [
        order.pk,
        order.revision,
        order.accession_id,
        order.accession.revision,
        order.specimen_id,
        order.specimen.revision,
    ]
    return salted_hmac("referrals.order", str(values), algorithm="sha256").hexdigest()


def _locked(order_id, shown):
    ids = (
        OrderedTest.objects.filter(pk=_key(order_id)).values("accession_id", "specimen_id").first()
    )
    if not ids:
        raise ValidationError(STALE)
    accession = Accession.objects.select_for_update().get(pk=ids["accession_id"])
    share_lock(Specimen, [ids["specimen_id"]])
    order = (
        OrderedTest.objects.select_for_update(of=("self",))
        .select_related("specimen")
        .get(pk=order_id)
    )
    order.accession = accession
    if not isinstance(shown, str) or not constant_time_compare(order_state(order), shown):
        raise ValidationError(STALE)
    if order.is_cancelled or accession.is_cancelled:
        raise ValidationError(NOT_OPEN)
    if order.status == OrderStatus.REVIEWED:
        raise ValidationError(REVIEWED)
    if not order.specimen.is_testable:
        raise ValidationError("Choose an order on an accepted specimen.")
    previous = Referral.objects.select_for_update().filter(order=order).first()
    return order, previous


def _laboratory(laboratory_id, laboratory_revision):
    share_lock(Laboratory, [_key(laboratory_id)])
    lab = Laboratory.objects.filter(pk=laboratory_id, is_active=True).first()
    if not lab or lab.revision != _key(laboratory_revision):
        raise ValidationError(LAB_CHANGED)
    return lab


def _next(order, previous, actor):
    now = timezone.now()
    row = Referral(
        order=order,
        number=1 if previous is None else previous.number + 1,
        referred_at=previous.referred_at if previous else now,
        recorded_at=now,
        recorded_by=actor,
    )
    if previous:
        row.laboratory_id = previous.laboratory_id
        row.laboratory_name = previous.laboratory_name
        row.shipped_on = previous.shipped_on
        row.tracking_number = previous.tracking_number
    return row


def _advance(order, *, source_id, actor, reason, recheck=False):
    if recheck and order.status == OrderStatus.COMPLETE:
        _move_status(
            order,
            OrderStatus.IN_PROGRESS,
            actor=actor,
            action="orderedtest.source_changed",
            cause="The referral report changed after completion.",
            reason=reason,
            more={"referral": source_id},
        )
    else:
        order.revision += 1
        order.save(update_fields=["revision"])


def _save(row, action, *, correcting, reason, files=()):
    row.reason = _text(reason, "reason", required=correcting)
    if row.reason and not correcting:
        raise ValidationError({"reason": "A reason is only for correcting an earlier entry."})
    row.full_clean()
    row.save()
    after = {"order": row.order_id, "number": row.number, "laboratory": row.laboratory_id}
    if files:
        (document,) = attach(actor=row.recorded_by, owner=row, files=files, change_key=_CHANGE)
        after["attachment"] = document.pk
    _advance(
        row.order, source_id=row.pk, actor=row.recorded_by, reason=row.reason, recheck=bool(files)
    )
    record_event(actor=row.recorded_by, action=action, obj=row, after=after, reason=row.reason)
    return row


@transaction.atomic
def refer_order(*, actor, order_id, shown, laboratory_id, laboratory_revision, reason=""):
    current = hold_actor(actor)
    _require(current, *RECEIVE_ROLES)
    order, previous = _locked(order_id, shown)
    if order.status != OrderStatus.ORDERED or Result.objects.filter(order=order).exists():
        raise ValidationError("Refer an ordered test before entering any results.")
    if previous and previous.received_on:
        raise ValidationError("Correct the laboratory together with its returned report.")
    lab = _laboratory(laboratory_id, laboratory_revision)
    if previous and (previous.laboratory_id, previous.laboratory_name) == (lab.pk, lab.name):
        raise ValidationError(gettext_noop("The referral already names this laboratory."))
    row = _next(order, previous, current)
    row.laboratory = lab
    row.laboratory_name = lab.name
    return _save(row, "referral.assigned", correcting=bool(previous), reason=reason)


def _shipment(row, shipped_on, tracking_number):
    earliest = laboratory_date(row.order.accession.received_at)
    if type(shipped_on) is not datetime.date or not earliest <= shipped_on <= laboratory_today():
        raise ValidationError(
            {"shipped_on": gettext_noop("Use a date from the accession’s receipt to today.")}
        )
    row.shipped_on = shipped_on
    row.tracking_number = _text(tracking_number, "tracking_number")


@transaction.atomic
def record_shipment(*, actor, order_id, shown, shipped_on, tracking_number, reason=""):
    current = hold_actor(actor)
    _require(current, *RECEIVE_ROLES)
    order, previous = _locked(order_id, shown)
    if not previous or previous.received_on:
        raise ValidationError("Record shipment on a referral before its report arrives.")
    row = _next(order, previous, current)
    _shipment(row, shipped_on, tracking_number)
    if (row.shipped_on, row.tracking_number) == (previous.shipped_on, previous.tracking_number):
        raise ValidationError(gettext_noop("The shipment details have not changed."))
    return _save(row, "referral.shipped", correcting=bool(previous.shipped_on), reason=reason)


def replacement_refusal(order):
    """One report supplies the whole order. A narrower amendment keeps the source."""
    correction = correction_of(order)
    if (
        correction
        and Result.objects.filter(order=order)
        .exclude(component_id__in=correction.components)
        .exists()
    ):
        return ALL_LINES
    return ""


def _file(row):
    return Attachment.objects.select_for_update().get(
        owner_type=Referral._meta.label_lower, owner_id=str(row.pk)
    )


@transaction.atomic
def receive_report(
    *,
    actor,
    order_id,
    shown,
    received_on,
    outside_accession,
    confirmed,
    files,
    reason="",
    laboratory_id=None,
    laboratory_revision=None,
    shipped_on=None,
    tracking_number=None,
):
    current = hold_actor(actor)
    _require(current, *RECEIVE_ROLES)
    order, previous = _locked(order_id, shown)
    if not previous or not previous.shipped_on:
        raise ValidationError("Record shipment before the returned report.")
    if confirmed is not True:
        raise ValidationError({"confirmed": "Confirm that the report belongs to this order."})
    if not isinstance(files, (tuple, list)) or len(files) != 1:
        raise ValidationError({"files": "Choose exactly one report."})
    row = _next(order, previous, current)
    previous_file = None
    if previous.received_on:
        if refusal := replacement_refusal(order):
            raise ValidationError(refusal)
        if laboratory_id is not None:
            lab = _laboratory(laboratory_id, laboratory_revision)
            row.laboratory = lab
            row.laboratory_name = lab.name
        if shipped_on is not None or tracking_number is not None:
            _shipment(row, shipped_on, tracking_number)
        previous_file = _file(previous)
    elif any(
        v is not None for v in (laboratory_id, laboratory_revision, shipped_on, tracking_number)
    ):
        raise ValidationError("Correct the referral or shipment before recording the report.")
    if (
        type(received_on) is not datetime.date
        or not row.shipped_on <= received_on <= laboratory_today()
    ):
        raise ValidationError(
            {"received_on": gettext_noop("Use a date from the shipping date to today.")}
        )
    row.received_on = received_on
    row.outside_accession = _text(outside_accession, "outside_accession")
    row.confirmed = True
    row = _save(
        row, "referral.received", correcting=bool(previous_file), reason=reason, files=files
    )
    if previous_file and not previous_file.is_withdrawn:
        fields = (
            "laboratory_id",
            "laboratory_name",
            "shipped_on",
            "tracking_number",
            "received_on",
            "outside_accession",
        )
        if all(getattr(row, key) == getattr(previous, key) for key in fields) and (
            _file(row).sha256 == previous_file.sha256
        ):
            raise ValidationError(gettext_noop("The report and its details have not changed."))
    return row


@transaction.atomic
def withdraw_report(*, actor, order_id, shown, source_id, reason):
    """The current order revision guards the withdrawal, as it guards replacement."""
    with holding(actor) as current:
        _require(current, "supervisor")
        order, previous = _locked(order_id, shown)
        if not previous or previous.pk != _key(source_id) or not previous.received_on:
            raise ValidationError(STALE)
        if refusal := replacement_refusal(order):
            raise ValidationError(refusal)
        reason = _text(reason, "reason")
        if len(reason) > 2000:
            raise ValidationError({"reason": "Keep the reason to 2000 characters."})
        file = withdraw_attachment(
            actor=current, attachment_id=_file(previous).pk, reason=reason, change_key=_CHANGE
        )
        _advance(order, source_id=previous.pk, actor=current, reason=reason, recheck=True)
        record_event(
            actor=current,
            action="referral.withdrawn",
            obj=previous,
            after={"order": order.pk, "attachment": file.pk},
            reason=reason,
        )
        return file
