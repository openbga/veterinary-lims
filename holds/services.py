"""Supervisors place an immutable hold or record its one early lift.

The refusals a supervisor can meet on the forms are in the person's language (core.language); the
others guard callers that skip the forms and are in English."""

from contextlib import contextmanager
from datetime import date
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils.translation import gettext_lazy as _

from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accounts.acting import holding
from catalog.models import Test
from core.audit import record_event
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock
from reports.permissions import require_supervisor
from results.values import storable
from runs.models import Position, Run

from . import rules
from .models import REASON_MAX, REFERENCE_MAX, HeldOrder, Hold, Lift

INVALID_PERIOD = _("The last day must be on or after the first day.")
EXPIRED = _("The last day has passed. Choose today or a later day.")
CLOSED = _("This hold has already ended. No change was made.")
ORDERS = _("Select one or more orders of the same accession. Leave out cancelled work.")
ONE_SCOPE = "Select a test, specific orders or a run."
RUN_EMPTY = _("This run is decided and has no orders left to hold. Select another run.")


def _require(actor):
    if not isinstance(actor, get_user_model()) or not actor.pk:
        raise PermissionDenied
    require_supervisor(actor)


@contextmanager
def _change(actor):
    _require(actor)
    with holding(actor) as current:
        _require(current)
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_setting('transaction_isolation')")
            if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
                raise ValidationError("Changes to result holds require READ COMMITTED.")
        rules.lock(shared=False)
        yield current


def _text(key, value, limit):
    if not isinstance(value, str):
        raise ValidationError({key: "Enter text."})
    try:
        storable(value)
    except ValidationError as exc:
        raise ValidationError({key: exc.messages}) from exc
    value = value.strip()
    if key == "reason" and not value:
        raise ValidationError({key: "Give a reason."})
    if len(value) > limit:
        raise ValidationError({key: f"Keep this to {limit} characters."})
    return value


def _id(value):
    return type(value) is int and 0 < value < 2**63


def _scope(test_id, order_ids, run_id):
    """The order, test and run identities never change. Recheck eligibility after locking."""
    if [test_id, order_ids, run_id].count(None) != 2:
        raise ValidationError(ONE_SCOPE)
    if run_id is not None:
        if not _id(run_id) or not share_lock(Run, [run_id], mode="key share"):
            raise ValidationError({"run": "Select a run from the list."})
        # A decided run never changes, so one left with no orders could never cover any.
        current = Position.objects.filter(run_id=run_id, order__isnull=False, removed_at=None)
        if Run.objects.filter(pk=run_id).exclude(decision="").exists() and not current.exists():
            raise ValidationError({"run": RUN_EMPTY})
        return None, []
    if test_id is not None:
        if not _id(test_id) or not share_lock(Test, [test_id]):
            raise ValidationError({"test": "Select a test from the list."})
        return None, []
    if not isinstance(order_ids, (list, tuple)) or not order_ids or not all(map(_id, order_ids)):
        raise ValidationError({"orders": ORDERS})
    ids = sorted(set(order_ids))
    accessions = set(OrderedTest.objects.filter(pk__in=ids).values_list("accession_id", flat=True))
    if len(accessions) != 1:
        raise ValidationError({"orders": ORDERS})
    accession_id = accessions.pop()
    share_lock(Accession, [accession_id])
    share_lock(OrderedTest, ids)
    if rules.live_orders().filter(pk__in=ids, accession_id=accession_id).count() != len(ids):
        raise ValidationError({"orders": ORDERS})
    return accession_id, ids


@transaction.atomic
def place_hold(
    *, actor, starts_on, ends_on, reason, reference="", test_id=None, order_ids=None, run_id=None
):
    with _change(actor) as current:
        if type(starts_on) is not date or type(ends_on) is not date:
            raise ValidationError("Give the first and last days of the hold.")
        if ends_on < starts_on:
            raise ValidationError({"ends_on": INVALID_PERIOD})
        accession_id, ids = _scope(test_id, order_ids, run_id)
        now = rules.clock()
        if ends_on < laboratory_date(now):
            raise ValidationError({"ends_on": EXPIRED})
        hold = Hold.objects.create(
            test_id=test_id,
            accession_id=accession_id,
            run_id=run_id,
            order_count=len(ids),
            starts_on=starts_on,
            ends_on=ends_on,
            zone=settings.TIME_ZONE,
            placed_by=current,
            placed_at=now,
            reason=_text("reason", reason, REASON_MAX),
            reference=_text("reference", reference, REFERENCE_MAX),
        )
        HeldOrder.objects.bulk_create(HeldOrder(hold=hold, order_id=pk) for pk in ids)
        # Narrative and reference stay in the restricted record, outside general audit views.
        record_event(
            actor=current,
            action="hold.placed",
            obj=hold,
            after={
                "test": test_id,
                "accession": accession_id,
                "orders": ids,
                "run": run_id,
                "starts_on": starts_on.isoformat(),
                "ends_on": ends_on.isoformat(),
                "zone": hold.zone,
            },
        )
        return hold


@transaction.atomic
def lift_hold(*, actor, hold_id, reason):
    with _change(actor) as current:
        hold = Hold.objects.filter(pk=hold_id).first() if _id(hold_id) else None
        if not hold:
            raise ValidationError("This hold is unavailable.")
        now = rules.clock()
        if hasattr(hold, "lift") or now.astimezone(ZoneInfo(hold.zone)).date() > hold.ends_on:
            raise ValidationError(CLOSED)
        lift = Lift.objects.create(
            hold=hold, lifted_by=current, lifted_at=now, reason=_text("reason", reason, REASON_MAX)
        )
        record_event(actor=current, action="hold.lifted", obj=hold, after={"lift": lift.pk})
        return lift
