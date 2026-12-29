"""Set up a run, add orders and controls to it and remove them, each change audited.

Who: the roles that enter results (results.permissions.ENTRY_ROLES). The operator is an active
account with one of those roles, held with the person acting until the change commits
(accounts.acting.hold_actors).

Locks, in this order: the accounts, the run FOR UPDATE (a change to an existing run), then the
orders added FOR SHARE, ascending, after their accessions FOR SHARE. Result entry, completion and
cancellation take an order FOR UPDATE, so an order cannot close while it is being added. The
database keeps one current run per order (a partial unique index) and refuses an order of another
test, a closed order or a position outside the layout (migration 0001).

Each change after creation names the run revision the person saw and adds one to it. A decided
run no longer changes (runs.acceptance).

What a form of a run can be refused for is marked for the catalogues (gettext_noop) and worded there
in the person's language (runs.views); the other refusals guard callers that skip the forms and are
in English.
"""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from django.utils.translation import gettext_noop

from accessions.days import laboratory_today
from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_selectors import open_orders
from accessions.specimen_models import TESTABLE
from accounts.acting import hold_actors
from accounts.models import User
from accounts.roles import has_role
from catalog.models import Test
from core.audit import record_event
from core.numbering import next_number
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock
from results.permissions import ENTRY_ROLES
from results.services import _move_status
from results.values import storable

from .evidence import reentry
from .models import (
    CONTROL_MAX,
    INSTRUMENT_MAX,
    REASON_MAX,
    ControlMaterial,
    Layout,
    Position,
    Run,
    RunCounter,
    capacity,
    position_of,
)

STALE = gettext_noop(
    "This run changed. Nothing was saved. Check the current run before trying again."
)
FULL = gettext_noop("The run has no free position for these. Choose fewer or start another run.")
TAKEN = gettext_noop(
    "An order you chose is already on a run or is no longer open. Check the list again."
)
OPERATOR = gettext_noop("Choose an active person who enters results.")
TEST_RETIRED = gettext_noop("Choose an active test.")
FAR_DAY = gettext_noop("Use a day within a year of today.")
NO_WELL = gettext_noop("Enter a well on this plate, such as A1.")
NO_POSITION = gettext_noop("Enter a position from 1 to %(last)s.")
PLACE_TAKEN = gettext_noop("Another order or control already uses this place.")
NO_REASON = gettext_noop("Enter a reason.")
DECIDED = gettext_noop("This run is decided and no longer changes. Set up a new run.")
MATERIAL = gettext_noop("Choose an active control material of the run's test.")
REVIEWED_STAYS = gettext_noop(
    "This order is reviewed already, so it stays on the run. Its results change only through an "
    "amendment."
)
DAYS_AROUND = 366  # how far from today a set-up day may be


def eligible_operators():
    """Active staff with a role that enters results; admin includes them (accounts.roles)."""
    return (
        User.objects.filter(
            is_active=True, client__isnull=True, groups__name__in=(*ENTRY_ROLES, "admin")
        )
        .distinct()
        .order_by("username", "pk")
    )


def on_a_run():
    return Exists(Position.objects.filter(order_id=OuterRef("pk"), removed_at__isnull=True))


def eligible_orders(test_id):
    """Open orders of the test on accepted specimens, not on a run and not sent out, in the
    worklist's order: STAT first, then the oldest received (accessions.order_selectors)."""
    return (
        open_orders()
        .filter(test_id=test_id, referral_history__isnull=True)
        .filter(Q(specimen__parent__isnull=False) | Q(specimen__decision__in=TESTABLE))
        .exclude(on_a_run())
        .order_by("queue", "pk")
    )


def _require(actor):
    if not isinstance(actor, User) or actor.pk is None:
        raise PermissionDenied
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Run changes require READ COMMITTED isolation.")


def _held(actor, *others):
    """The acting account (and any other named) as held now; the actor must enter results."""
    _require(actor)
    held = {account.pk: account for account in hold_actors([actor, *others])}
    current = held.get(actor.pk)
    if current is None or not has_role(current, *ENTRY_ROLES):
        raise PermissionDenied("Your role does not permit this action.")
    return current, held


def _key(value, field="__all__"):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValidationError({field: "Choose a record from the list."})
    return value


def _text(value, field, limit, *, blank):
    """`value` without the spaces around it; `blank` is the refusal when nothing is left."""
    if not isinstance(value, str):
        raise ValidationError({field: "Enter text."})
    value = storable(value).strip()
    if not value:
        raise ValidationError({field: blank})
    if len(value) > limit:
        raise ValidationError({field: f"Use at most {limit} characters."})
    return value


def _locked_run(run_id, expected_revision):
    run = Run.objects.select_for_update().filter(pk=_key(run_id)).first()
    if run is None or type(expected_revision) is not int or run.revision != expected_revision:
        raise ValidationError(STALE)
    if run.decision:
        raise ValidationError(DECIDED)
    return run


def _free_numbers(run):
    used = set(
        Position.objects.filter(run=run, removed_at__isnull=True).values_list("number", flat=True)
    )
    return [n for n in range(1, capacity(run.layout) + 1) if n not in used]


def _locked_orders(test_id, order_ids, *, gathering=False):
    """The orders chosen, held, in queue order; each one must still be eligible. When
    `gathering`, those taken meanwhile (another run, a cancellation) are left out instead."""
    if not isinstance(order_ids, (list, tuple, set, frozenset)) or not order_ids:
        raise ValidationError({"orders": "Choose at least one order."})
    ids = sorted({_key(pk, "orders") for pk in order_ids})
    accessions = sorted(
        set(OrderedTest.objects.filter(pk__in=ids).values_list("accession_id", flat=True))
    )
    share_lock(Accession, accessions)
    share_lock(OrderedTest, ids)
    found = list(eligible_orders(test_id).filter(pk__in=ids))
    if len(found) != len(ids) and not gathering:
        raise ValidationError(TAKEN)
    return found


def _place(run, orders, actor, now):
    free = _free_numbers(run)
    if len(orders) > len(free):
        raise ValidationError(FULL)
    rows = [
        Position(run=run, number=number, order=order, added_by=actor, added_at=now)
        for number, order in zip(free, orders, strict=False)
    ]
    try:
        with transaction.atomic():
            Position.objects.bulk_create(rows)
    except IntegrityError as error:
        if getattr(error.__cause__, "sqlstate", None) != "23505":
            raise
        raise ValidationError(TAKEN) from error
    return rows


def _bump(run):
    run.revision += 1
    run.save(update_fields=["revision"])


@transaction.atomic
def create_run(
    *, actor, test_id, set_up_on, instrument, operator_id, layout, gather=True, order_ids=None
):
    """A new run of one test. With `gather`, the open orders of the test not yet on a run fill it
    in queue order up to its capacity; otherwise `order_ids` (possibly none) are placed."""
    operator_id = _key(operator_id, "operator")
    current, held = _held(actor, User(pk=operator_id))
    operator = held.get(operator_id)
    if operator is None or not has_role(operator, *ENTRY_ROLES):
        raise ValidationError({"operator": OPERATOR})
    share_lock(Test, [_key(test_id, "test")])
    test = Test.objects.filter(pk=test_id, is_active=True).first()
    if test is None:
        raise ValidationError({"test": TEST_RETIRED})
    today = laboratory_today()
    if type(set_up_on) is not datetime.date or abs((set_up_on - today).days) > DAYS_AROUND:
        raise ValidationError({"set_up_on": FAR_DAY})
    if layout not in Layout.values:
        raise ValidationError({"layout": "Choose a layout from the list."})
    if type(gather) is not bool:
        raise ValidationError({"gather": "Say yes or no."})
    instrument = _text(instrument, "instrument", INSTRUMENT_MAX, blank="Enter the instrument.")
    if gather:
        if order_ids:
            raise ValidationError("Gather the open orders or choose them, not both.")
        candidates = list(eligible_orders(test.pk).values_list("pk", flat=True)[: capacity(layout)])
        orders = _locked_orders(test.pk, candidates, gathering=True) if candidates else []
    else:
        orders = _locked_orders(test.pk, order_ids) if order_ids else []
    if len(orders) > capacity(layout):
        raise ValidationError(FULL)
    now = timezone.now()
    year = str(today.year)
    run = Run(
        test=test,
        set_up_on=set_up_on,
        instrument=instrument,
        operator=operator,
        layout=layout,
        created_by=current,
        created_at=now,
    )
    run.full_clean(exclude=["number"])
    run.number = f"RUN-{year[2:]}-{next_number(RunCounter, year):04d}"
    run.save()
    rows = _place(run, orders, current, now)
    record_event(
        actor=current,
        action="run.created",
        obj=run,
        after={
            "number": run.number,
            "test": test.pk,
            "set_up_on": set_up_on.isoformat(),
            "instrument": instrument,
            "operator": operator.pk,
            "layout": layout,
            "orders": [row.order_id for row in rows],
        },
    )
    return run


@transaction.atomic
def add_orders(*, actor, run_id, expected_revision, order_ids):
    current, _ = _held(actor)
    run = _locked_run(run_id, expected_revision)
    orders = _locked_orders(run.test_id, order_ids)
    rows = _place(run, orders, current, timezone.now())
    _bump(run)
    record_event(
        actor=current,
        action="run.orders_added",
        obj=run,
        after={"orders": [row.order_id for row in rows], "positions": [r.number for r in rows]},
    )
    return rows


@transaction.atomic
def add_control(*, actor, run_id, expected_revision, label="", place="", material_id=None):
    """A control at the position or well given, or at the first free one: a control material of
    the run's test (`material_id`), named as the material unless `label` names it otherwise, or a
    control named by `label` alone."""
    current, _ = _held(actor)
    run = _locked_run(run_id, expected_revision)
    material = None
    if material_id is not None:
        share_lock(ControlMaterial, [_key(material_id, "material")])
        material = ControlMaterial.objects.filter(
            pk=material_id, test_id=run.test_id, is_active=True
        ).first()
        if material is None:
            raise ValidationError({"material": MATERIAL})
        if isinstance(label, str) and not label.strip():
            label = material.name
    label = _text(label, "label", CONTROL_MAX, blank="Enter the control's name.")
    if not isinstance(place, str):
        raise ValidationError({"place": "Enter a position."})
    free = _free_numbers(run)
    if place.strip():
        number = position_of(run.layout, place)
        if number is None:
            last = {"last": run.capacity}
            raise ValidationError(
                {"place": NO_WELL if run.is_plate else ValidationError(NO_POSITION, params=last)}
            )
        if number not in free:
            raise ValidationError({"place": PLACE_TAKEN})
    elif free:
        number = free[0]
    else:
        raise ValidationError(FULL)
    row = Position.objects.create(
        run=run,
        number=number,
        control=label,
        material=material,
        added_by=current,
        added_at=timezone.now(),
    )
    _bump(run)
    record_event(
        actor=current,
        action="run.control_added",
        obj=run,
        after={
            "position": number,
            "control": label,
            **({"material": material.pk} if material else {}),
        },
    )
    return row


@transaction.atomic
def remove_position(*, actor, run_id, expected_revision, position_id, reason):
    """Take an order or a control off the run. The order keeps any results entered; it becomes
    free for another run while it is open. The run was not accepted for it, so results saved while
    it was on the run are entered again (runs.evidence): the order is held after its accession, as
    a rejection holds it, takes its next revision, and goes back in progress if it was complete
    with such results. A reviewed order stays on the run, as a rejection leaves it (its results
    are locked, so none could be entered again). An order that takes no results (cancelled, or on
    a cancelled accession) comes off as it is: the database keeps such an order unchanged."""
    current, _ = _held(actor)
    run = _locked_run(run_id, expected_revision)
    row = (
        Position.objects.select_for_update()
        .filter(pk=_key(position_id), run=run, removed_at__isnull=True)
        .first()
    )
    if row is None:
        raise ValidationError(STALE)
    reason = _text(reason, "reason", REASON_MAX, blank=NO_REASON)
    order = None
    if row.order_id:
        accession = (
            Accession.objects.select_for_update().filter(orders__pk=row.order_id).order_by().first()
        )
        order = (
            OrderedTest.objects.select_for_update(of=("self",))
            .select_related("specimen")
            .get(pk=row.order_id)
        )
        order.accession = accession
        if order.status == OrderStatus.REVIEWED:
            raise ValidationError(REVIEWED_STAYS)
    row.removed_at = timezone.now()
    row.removed_by = current
    row.removed_reason = reason
    row.save(update_fields=["removed_at", "removed_by", "removed_reason"])
    _bump(run)
    if order is not None and order.status != OrderStatus.CANCELLED and not accession.is_cancelled:
        if order.status == OrderStatus.COMPLETE and reentry([order.pk]):
            _move_status(
                order,
                OrderStatus.IN_PROGRESS,
                actor=current,
                action="orderedtest.run_removed",
                cause=f"{order.test_code} on {order.specimen.code}: taken off run {run.number}",
                reason=reason,
                more={"run": run.number},
            )
        else:
            order.revision += 1
            order.save(update_fields=["revision"])
            record_event(
                actor=current,
                action="orderedtest.run_removed",
                obj=order,
                before={"revision": order.revision - 1},
                after={"revision": order.revision, "run": run.number},
                reason=reason,
            )
    record_event(
        actor=current,
        action="run.position_removed",
        obj=run,
        after={
            "position": row.number,
            "order": row.order_id,
            "control": row.control,
        },
        reason=reason,
    )
    return row
