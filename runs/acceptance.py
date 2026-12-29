"""Record the values measured on a run's controls, and accept or reject the run.

Who: the roles that enter results (results.permissions.ENTRY_ROLES) record control values. Someone
with one of those roles other than the run's operator accepts or rejects it, once.

Controls. A control naming a material (runs.models.ControlMaterial) takes one value per numeric
line of the run's test. Each value is judged against the material's range for that line as it is
now, and the reading keeps that range: within, outside or, with no range set, not evaluated. A
second value for the same line is a correction and needs a reason; so is the same value recorded
again after the material's range for the line changed, which judges it against the range now.

Accepting needs something recorded on the run (a result on one of its orders or a control value)
and is decided from the outcome each control's latest reading kept, never from the material's
range now against an old outcome: a value on every line a control's material has a range for now,
judged when it was recorded (one recorded before the line had a range is recorded again first),
and no latest reading outside the range it was judged against, even on a line whose range was
cleared or that was retired since. A reading within the range it was judged against stands when
the range changes later.

Rejecting needs a reason. It takes every order off the run, with that reason, so each can be put
on a new run; an order marked complete goes back in progress. Their results stay as recorded, and
those saved while the order was on the run are entered again before the order is marked complete
or reviewed (runs.evidence). A run holding a reviewed order is not rejected.

Locks, in this order: the acting account, the run FOR UPDATE, then (rejecting) the accessions of
its orders FOR UPDATE and the orders FOR UPDATE, each ascending; the same order as results.services
and the run's column entry (runs.entry), which holds the run FOR SHARE first.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from catalog.models import Component, ResultKind
from core.audit import record_event
from results.models import Result
from results.selectors import entry_progress
from results.services import _move_status

from .evidence import reentry
from .materials import number, numeric_lines, ranges_of
from .models import REASON_MAX, ControlReading, Decision, Outcome, Position, judge
from .services import NO_REASON, _bump, _held, _locked_run, _text

# Marked for the catalogues: the run's page and its forms word them in the person's language
# (runs.views).
OPERATOR_DECIDES = gettext_noop("Someone other than the run's operator accepts or rejects it.")
NOTHING_RECORDED = gettext_noop("Nothing on this run has a result or a control value yet.")
CONTROL_MISSING = gettext_noop(
    "Record every control value that has a range before accepting the run."
)
CONTROL_OUTSIDE = gettext_noop(
    "A control value is outside its range. Reject the run, or correct the value."
)
CONTROL_UNJUDGED = gettext_noop(
    "A control value was recorded before its line had a range. Record the value again, so that it "
    "is judged against the range, before accepting the run."
)
ORDERS_OPEN = gettext_noop(
    "An order on this run has a line without a result. Enter it, say why it was not done or take "
    "the order off the run before accepting."
)
REENTRY_OPEN = gettext_noop(
    "An order on this run has results to enter again from a run it was taken off without "
    "acceptance. Enter them on this run, or take the order off the run, before accepting."
)
REVIEWED_ON_RUN = gettext_noop(
    "An order on this run is reviewed already. Its results change only through an amendment."
)
NO_VALUES = gettext_noop("Enter at least one control value.")
DECISION_NEEDED = "Choose whether to accept or reject the run."
REASON_UNUSED = gettext_noop("A reason is only for rejecting the run: leave it empty to accept.")
REJECTION_REASON = gettext_noop("Enter why the run is rejected.")
VALUES_UNCHANGED = gettext_noop("A reason is only for changing a recorded value.")
STALE_VALUES = gettext_noop(
    "This run's controls changed. Nothing was saved. Check the run before trying again."
)


def controls(run):
    """The run's current controls that name a material, in position order."""
    return list(
        Position.objects.filter(run=run, removed_at__isnull=True, material__isnull=False)
        .select_related("material")
        .order_by("number")
    )


def current_readings(position_ids):
    """{(position id, component id): the latest ControlReading} for the positions given."""
    found = {}
    for row in (
        ControlReading.objects.filter(position_id__in=position_ids)
        .select_related("recorded_by")
        .order_by("position_id", "component_id", "number")
    ):
        found[row.position_id, row.component_id] = row
    return found


def value_lines(run, readings):
    """The lines control values are shown and recorded on: the active numeric lines of the run's
    test and, so that its value can still be read and corrected, a numeric line retired since that
    has a current reading on the run (`readings`: current_readings), in print order."""
    kept = {component_id for _position_id, component_id in readings}
    return list(
        Component.objects.filter(test_id=run.test_id, kind=ResultKind.NUMERIC)
        .filter(Q(is_active=True) | Q(pk__in=kept))
        .select_related("unit")
        .order_by("order", "code", "pk")
    )


def refusal(run, rows=None, readings=None, ranges=None):
    """Why `run` cannot be accepted as it stands, or None: decided the same way under lock and in
    the page's reading. The controls are decided from the outcome each latest reading kept: a
    line of the test's active numeric lines that has a range now needs a reading that was judged
    (not one recorded before the range was set), and no latest reading is outside the range it
    was judged against, whatever the material's range or the line became since. Every open order
    on the run has each of its lines entered, none still to enter again after a run that was not
    accepted, so the acceptance covers all of its results."""
    rows = controls(run) if rows is None else rows
    readings = current_readings([row.pk for row in rows]) if readings is None else readings
    ranges = ranges_of({row.material_id for row in rows}) if ranges is None else ranges
    orders = OrderedTest.objects.filter(
        run_positions__run=run, run_positions__removed_at__isnull=True
    )
    recorded = bool(readings) or Result.objects.filter(order__in=orders).exists()
    if not recorded:
        return NOTHING_RECORDED
    lines = set(numeric_lines(run.test_id).values_list("pk", flat=True))
    for row in rows:
        for pk in ranges.get(row.material_id, {}):
            if pk not in lines:
                continue
            reading = readings.get((row.pk, pk))
            if reading is None:
                return CONTROL_MISSING
            if reading.outcome == Outcome.OUTSIDE:
                return CONTROL_OUTSIDE
            if reading.outcome == Outcome.NOT_EVALUATED:
                return CONTROL_UNJUDGED
    # A latest reading outside the range it was judged against stops acceptance although that
    # range was cleared or its line retired since: the value is corrected or the run rejected.
    if any(reading.outcome == Outcome.OUTSIDE for reading in readings.values()):
        return CONTROL_OUTSIDE
    open_orders = entry_progress(
        orders.filter(status__in=(OrderStatus.ORDERED, OrderStatus.IN_PROGRESS)).exclude(
            accession__status="cancelled"
        )
    )
    if any(order.entered_count < order.line_count for order in open_orders):
        return ORDERS_OPEN
    if reentry([order.pk for order in open_orders]):
        return REENTRY_OPEN
    return None


@transaction.atomic
def record_controls(*, actor, run_id, expected_revision, values, reason=""):
    """Save the values given (`values`: {(position id, component id): text}) together, or none.
    Blank values are left as they are, and so is a value given as it is recorded while the
    material's range for the line is the one the reading kept. The same value given after that
    range changed is recorded again, judged against the range now: a correction, with a reason.
    A line retired since takes a correction of the value it has, not a first value."""
    current, _ = _held(actor)
    run = _locked_run(run_id, expected_revision)
    if not isinstance(values, dict):
        raise ValidationError(NO_VALUES)
    rows = {row.pk: row for row in controls(run)}
    lines = {line.pk for line in numeric_lines(run.test_id)}
    ranges = ranges_of({row.material_id for row in rows.values()})
    readings = current_readings(list(rows))
    if not isinstance(reason, str):
        raise ValidationError({"reason": "Enter text."})
    reason = reason.strip()
    errors, given = {}, {}
    for key, text in values.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise ValidationError(STALE_VALUES)
        position_id, component_id = key
        if position_id not in rows or (component_id not in lines and key not in readings):
            raise ValidationError(STALE_VALUES)
        field = f"value_{position_id}_{component_id}"
        try:
            value = number(text, field)
        except ValidationError as exc:
            errors.update(exc.error_dict)
            continue
        if value is None:
            continue
        earlier = readings.get(key)
        limit = ranges.get(rows[position_id].material_id, {}).get(component_id)
        # Plain digits, its trailing zeros kept: "+04.20" is stored as "4.20".
        text = format(value, "f")
        if earlier is not None and earlier.value_text == text and earlier.judged_against(limit):
            continue
        given[key] = (value, text, earlier, limit)
    if errors:
        raise ValidationError(errors)
    if not given:
        raise ValidationError(NO_VALUES)
    correcting = any(earlier is not None for _value, _text, earlier, _limit in given.values())
    if correcting:
        reason = _text(reason, "reason", REASON_MAX, blank=NO_REASON)
    elif reason:
        raise ValidationError({"reason": VALUES_UNCHANGED})
    now = timezone.now()
    saved = []
    for (position_id, component_id), (value, text, earlier, limit) in sorted(given.items()):
        low, high = (limit.low, limit.high) if limit else (None, None)
        saved.append(
            ControlReading.objects.create(
                position_id=position_id,
                component_id=component_id,
                number=1 + (earlier.number if earlier else 0),
                value=value,
                value_text=text,
                low=low,
                high=high,
                outcome=judge(value, low, high),
                reason=reason if earlier else "",
                recorded_at=now,
                recorded_by=current,
            )
        )
    _bump(run)
    record_event(
        actor=current,
        action="run.controls_recorded",
        obj=run,
        after={
            "readings": [
                {
                    "position": rows[row.position_id].number,
                    "component": row.component_id,
                    "number": row.number,
                    "value": row.value_text,
                    "outcome": row.outcome,
                }
                for row in saved
            ]
        },
        reason=reason if correcting else "",
    )
    return saved


@transaction.atomic
def decide_run(*, actor, run_id, expected_revision, decision, reason=""):
    """Accept or reject the run (`decision`: a Decision value), with a reason when rejecting."""
    current, _ = _held(actor)
    if decision not in Decision.values:
        raise ValidationError({"decision": DECISION_NEEDED})
    if not isinstance(reason, str):
        raise ValidationError({"reason": "Enter text."})
    run = _locked_run(run_id, expected_revision)
    if run.operator_id == current.pk:
        raise ValidationError(OPERATOR_DECIDES)
    if decision == Decision.ACCEPTED:
        if reason.strip():
            raise ValidationError({"reason": REASON_UNUSED})
        problem = refusal(run)
        if problem:
            raise ValidationError(problem)
        reason = ""
        orders = []
    else:
        reason = _text(reason, "reason", REASON_MAX, blank=REJECTION_REASON)
        orders = _take_off(run)
    # The application's clock, as results and positions are timed (runs.evidence compares them).
    now = timezone.now()
    removed = []
    for row, order in orders:
        row.removed_at, row.removed_by = now, current
        row.removed_reason = f"Run {run.number} was rejected: {reason}"
        row.save(update_fields=["removed_at", "removed_by", "removed_reason"])
        removed.append(row.order_id)
        if order is None:
            continue
        if order.status == OrderStatus.COMPLETE:
            _move_status(
                order,
                OrderStatus.IN_PROGRESS,
                actor=current,
                action="orderedtest.run_rejected",
                cause=f"{order.test_code} on {order.specimen.code}: run {run.number} rejected",
                reason=reason,
                more={"run": run.number},
            )
        else:
            order.revision += 1
            order.save(update_fields=["revision"])
            record_event(
                actor=current,
                action="orderedtest.run_rejected",
                obj=order,
                before={"revision": order.revision - 1},
                after={"revision": order.revision, "run": run.number},
                reason=reason,
            )
    run.decision, run.decided_at, run.decided_by = decision, now, current
    run.decision_reason = reason
    run.revision += 1
    run.save(update_fields=["decision", "decided_at", "decided_by", "decision_reason", "revision"])
    record_event(
        actor=current,
        action=f"run.{decision}",
        obj=run,
        after={"decision": decision, **({"orders": removed} if removed else {})},
        reason=reason,
    )
    return run


def _take_off(run):
    """The run's current order positions, each with its order held FOR UPDATE (None for an order
    that takes no results: cancelled), after their accessions FOR UPDATE, ascending."""
    rows = list(
        Position.objects.select_for_update()
        .filter(run=run, removed_at__isnull=True, order__isnull=False)
        .order_by("order_id")
    )
    ids = [row.order_id for row in rows]
    accessions = sorted(
        set(OrderedTest.objects.filter(pk__in=ids).values_list("accession_id", flat=True))
    )
    held = {
        a.pk: a
        for a in Accession.objects.select_for_update().filter(pk__in=accessions).order_by("pk")
    }
    orders = {
        order.pk: order
        for order in OrderedTest.objects.select_for_update(of=("self",))
        .select_related("specimen")
        .filter(pk__in=ids)
        .order_by("pk")
    }
    if any(order.status == OrderStatus.REVIEWED for order in orders.values()):
        raise ValidationError(REVIEWED_ON_RUN)
    found = []
    for row in rows:
        order = orders[row.order_id]
        order.accession = held[order.accession_id]
        open_ = order.status != OrderStatus.CANCELLED and not order.accession.is_cancelled
        found.append((row, order if open_ else None))
    return found
