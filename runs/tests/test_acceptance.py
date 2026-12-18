"""Control materials and their ranges, control values on a run, accepting or rejecting it, and what
that means for the results of its orders: review waits for acceptance, and results saved on a
rejected run are entered again."""

from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accessions.order_models import OrderedTest, OrderStatus
from core.models import AuditEvent
from results import sources
from results.models import Result
from results.review_selectors import review_queue
from results.tests.conftest import FULL_PANEL, complete, enter, review
from runs import acceptance, evidence
from runs.materials import NOTHING_CHANGED, change_material, create_material
from runs.models import ControlRange, ControlReading, Decision, Outcome, Position, Run
from runs.selectors import RUNS
from runs.services import DECIDED, MATERIAL

from .conftest import (
    add_ctrl,
    add_material,
    decide,
    line_id,
    new_run,
    record,
    revision,
    take_off,
)

pytestmark = pytest.mark.django_db


def readings(run):
    return list(
        ControlReading.objects.filter(position__run=run)
        .order_by("component__order", "number")
        .values_list("component__code", "number", "value", "outcome")
    )


def status(order):
    return OrderedTest.objects.get(pk=order.pk).status


# --- Control materials ---------------------------------------------------------------------------


def test_a_supervisor_sets_up_a_material_with_ranges_for_numeric_lines(sup, tech, panel, material):
    ranges = {
        row.component.code: (row.low, row.high)
        for row in ControlRange.objects.filter(material=material).select_related("component")
    }
    assert ranges == {"ALB": (Decimal("30.0"), Decimal("34.0")), "GLU": (Decimal("4.5"), None)}
    event = AuditEvent.objects.get(action="controlmaterial.created", object_id=str(material.pk))
    assert event.actor == sup and event.after["name"] == "Chemistry control level 1"
    with pytest.raises(PermissionDenied):
        create_material(actor=tech, test_id=panel.pk, name="Level 2", ranges={})


def test_ranges_are_numbers_lowest_first_on_numeric_lines_only(sup, panel):
    alb = line_id(panel, "ALB")
    with pytest.raises(ValidationError) as caught:
        create_material(actor=sup, test_id=panel.pk, name="L2", ranges={alb: ("34", "30")})
    assert caught.value.message_dict == {
        f"high_{alb}": ["The highest value cannot be below the lowest."]
    }
    with pytest.raises(ValidationError) as caught:
        create_material(actor=sup, test_id=panel.pk, name="L2", ranges={alb: ("abc", "")})
    assert f"low_{alb}" in caught.value.message_dict
    with pytest.raises(ValidationError):  # HW is a choice line
        create_material(
            actor=sup, test_id=panel.pk, name="L2", ranges={line_id(panel, "HW"): ("1", "2")}
        )


def test_a_material_name_is_unique_within_its_test(sup, panel, material):
    with pytest.raises(ValidationError) as caught:
        create_material(actor=sup, test_id=panel.pk, name="chemistry CONTROL level 1", ranges={})
    assert caught.value.message_dict == {
        "name": ["Another control material of this test has this name."]
    }


def test_changing_a_material_needs_a_reason_and_keeps_the_ranges_before(sup, panel, material):
    alb, glu = line_id(panel, "ALB"), line_id(panel, "GLU")
    values = {
        "actor": sup,
        "material_id": material.pk,
        "expected_revision": 1,
        "name": material.name,
        "is_active": True,
        "ranges": {alb: ("30.0", "34.0"), glu: ("4.5", "")},
    }
    with pytest.raises(ValidationError, match=NOTHING_CHANGED):
        change_material(**values, reason="No change.")
    with pytest.raises(ValidationError) as caught:
        change_material(**{**values, "ranges": {alb: ("29", "35")}}, reason=" ")
    assert "reason" in caught.value.message_dict
    change_material(**{**values, "ranges": {alb: ("29", "35")}}, reason="New lot's insert.")
    assert list(
        ControlRange.objects.filter(material=material).values_list("component_id", "low", "high")
    ) == [(alb, Decimal("29"), Decimal("35"))]
    event = AuditEvent.objects.get(action="controlmaterial.changed")
    assert event.before["ranges"][str(glu)] == ["4.500000", None]
    assert event.after["ranges"] == {str(alb): ["29", "35"]}
    assert event.reason == "New lot's insert."
    with pytest.raises(ValidationError, match="changed"):
        change_material(**values, reason="Drawn before the change.")


# --- Controls and their values -------------------------------------------------------------------


def test_a_control_names_an_active_material_of_the_runs_test(
    sup, tech, order, panel, material, chem
):
    run = new_run(tech, panel)
    row = add_material(tech, run, material, place="5")
    assert (row.number, row.control, row.material_id) == (5, material.name, material.pk)
    other = create_material(actor=sup, test_id=chem.pk, name="Chemistry level 1", ranges={})
    with pytest.raises(ValidationError) as caught:
        add_material(tech, run, other)
    assert caught.value.message_dict == {"material": [MATERIAL]}
    change_material(
        actor=sup,
        material_id=material.pk,
        expected_revision=1,
        name=material.name,
        is_active=False,
        ranges={},
        reason="Lot finished.",
    )
    with pytest.raises(ValidationError):
        add_material(tech, run, material)


def test_control_values_are_judged_against_the_range_and_keep_it(tech, order, panel, material):
    """A value keeps the text typed, trailing zeros included."""
    run = new_run(tech, panel)
    control = add_material(tech, run, material)
    alb, glu, ratio = (line_id(panel, code) for code in ("ALB", "GLU", "RATIO"))
    record(
        tech, run, {(control.pk, alb): "35.1", (control.pk, glu): "4.5", (control.pk, ratio): "2"}
    )
    assert readings(run) == [
        ("ALB", 1, Decimal("35.1"), Outcome.OUTSIDE),
        ("GLU", 1, Decimal("4.5"), Outcome.WITHIN),
        ("RATIO", 1, Decimal("2"), Outcome.NOT_EVALUATED),
    ]
    first = ControlReading.objects.get(component_id=alb)
    assert (first.low, first.high) == (Decimal("30.0"), Decimal("34.0"))
    with pytest.raises(ValidationError) as caught:
        record(tech, run, {(control.pk, alb): "33.0"})
    assert "reason" in caught.value.message_dict
    record(tech, run, {(control.pk, alb): "33.0"}, reason="Mistyped from the analyser print.")
    assert readings(run)[:2] == [
        ("ALB", 1, Decimal("35.1"), Outcome.OUTSIDE),
        ("ALB", 2, Decimal("33.0"), Outcome.WITHIN),
    ]
    assert ControlReading.objects.get(component_id=alb, number=2).value_text == "33.0"
    record(tech, run, {(control.pk, alb): "33.00"}, reason="Two places on the print.")
    assert ControlReading.objects.get(component_id=alb, number=3).shown_value == "33.00"
    with pytest.raises(ValidationError, match="Enter at least one control value"):
        record(tech, run, {(control.pk, alb): "+033.00"})
    with pytest.raises(ValidationError, match="Enter at least one control value"):
        record(tech, run, {(control.pk, alb): "33.00"})
    with pytest.raises(ValidationError) as caught:
        record(tech, run, {(control.pk, alb): "1e3"})
    assert f"value_{control.pk}_{alb}" in caught.value.message_dict


# --- Accepting and rejecting ---------------------------------------------------------------------


def test_someone_other_than_the_operator_accepts_once_the_controls_are_within_range(
    tech, second, order, panel, material, more_orders
):
    run = new_run(tech, panel)
    control = add_material(tech, run, material)
    alb, glu = line_id(panel, "ALB"), line_id(panel, "GLU")
    with pytest.raises(ValidationError, match=acceptance.NOTHING_RECORDED):
        decide(second, run, Decision.ACCEPTED)
    enter(tech, order, {"ALB": "31.5"})
    with pytest.raises(ValidationError, match=acceptance.OPERATOR_DECIDES):
        decide(tech, run, Decision.ACCEPTED)
    with pytest.raises(ValidationError, match=acceptance.CONTROL_MISSING):
        decide(second, run, Decision.ACCEPTED)
    record(tech, run, {(control.pk, alb): "35.1", (control.pk, glu): "5.0"})
    with pytest.raises(ValidationError, match=acceptance.CONTROL_OUTSIDE):
        decide(second, run, Decision.ACCEPTED)
    record(tech, run, {(control.pk, alb): "33.0"}, reason="Rerun of the control.")
    # Every line of each order on the run has a result before acceptance.
    with pytest.raises(ValidationError, match="line without a result"):
        decide(second, run, Decision.ACCEPTED)
    enter(
        tech,
        order,
        {"GLU": "5.20", "RATIO": "3", "HW": ("not done", "Kit expired."), "NOTE": "Clear."},
    )
    with pytest.raises(ValidationError) as caught:
        decide(second, run, Decision.ACCEPTED, reason="Fine.")
    assert caught.value.message_dict == {"reason": [acceptance.REASON_UNUSED]}
    decide(second, run, Decision.ACCEPTED)
    run = Run.objects.get(pk=run.pk)
    assert (run.decision, run.decided_by, run.decision_reason) == (Decision.ACCEPTED, second, "")
    assert AuditEvent.objects.filter(action="run.accepted", actor=second).exists()
    # A decided run no longer changes.
    for change in (
        lambda: add_ctrl(tech, run, "Blank"),
        lambda: record(tech, run, {(control.pk, glu): "5.1"}, reason="Again."),
        lambda: decide(second, run, Decision.REJECTED, reason="Second thoughts."),
    ):
        with pytest.raises(ValidationError, match=DECIDED):
            change()


def test_review_waits_for_the_runs_acceptance(
    tech, second, reviewer, order, panel, complete_order_of
):
    run = new_run(tech, panel)
    complete_order_of(order)
    assert [o.pk for o in review_queue(reviewer, mine=True)] == []
    assert [o.pk for o in review_queue(reviewer)] == [order.pk]
    with pytest.raises(ValidationError, match="waiting for acceptance"):
        review(reviewer, order)
    decide(second, run, Decision.ACCEPTED)
    assert [o.pk for o in review_queue(reviewer, mine=True)] == [order.pk]
    review(reviewer, order)
    assert status(order) == OrderStatus.REVIEWED


def test_rejecting_takes_the_orders_off_to_be_entered_again(
    tech, second, reviewer, order, more_orders, panel, complete_order_of, value
):
    waiting = more_orders(1)[0]
    run = new_run(tech, panel)
    complete_order_of(order)
    enter(tech, waiting, {"ALB": "29.0"})
    with pytest.raises(ValidationError) as caught:
        decide(second, run, Decision.REJECTED)
    assert "reason" in caught.value.message_dict
    decide(second, run, Decision.REJECTED, reason="Calibration failed; repeat tomorrow.")
    run = Run.objects.get(pk=run.pk)
    assert run.decision == Decision.REJECTED
    removed = Position.objects.filter(run=run).order_by("order_id")
    assert all(row.removed_at == run.decided_at for row in removed)
    assert {row.removed_reason for row in removed} == {
        f"Run {run.number} was rejected: Calibration failed; repeat tomorrow."
    }
    # The complete order goes back in progress, and every line saved on the run is entered again.
    assert status(order) == OrderStatus.IN_PROGRESS
    lines = {pk: set(found) for pk, found in evidence.reentry([order.pk, waiting.pk]).items()}
    numeric = {line_id(panel, code) for code in FULL_PANEL}
    assert lines == {order.pk: numeric, waiting.pk: {line_id(panel, "ALB")}}
    with pytest.raises(ValidationError, match="taken off a run that was not accepted"):
        complete(tech, order)
    # Both orders are free for a new run; once it is accepted and the lines entered again, the
    # order is complete and reviewed as before.
    again = new_run(tech, panel)
    assert set(Position.objects.filter(run=again).values_list("order_id", flat=True)) == {
        order.pk,
        waiting.pk,
    }
    enter(
        tech,
        order,
        dict(FULL_PANEL, HW=value("NEG").pk),
        reason=f"Entered again on run {again.number}.",
    )
    assert evidence.reentry([order.pk]) == {}
    complete(tech, order)
    take_off(tech, again, Position.objects.get(run=again, order=waiting))
    decide(second, again, Decision.ACCEPTED)
    review(reviewer, order)
    assert status(order) == OrderStatus.REVIEWED


def test_the_new_runs_column_takes_the_lines_entered_again(client, tech, second, order, panel):
    from django.urls import reverse

    from runs.entry import AGAIN

    first = new_run(tech, panel)
    enter(tech, order, {"ALB": "31.5"})
    decide(second, first, Decision.REJECTED, reason="Control failed.")
    again = new_run(tech, panel)
    client.force_login(tech)
    page = client.get(reverse("runs:detail", args=[again.pk]))
    assert ("ALB", 1) in [(c[1].code, c[2]) for c in page.context["columns"]]
    alb = line_id(panel, "ALB")
    url = reverse("runs:enter", args=[again.pk, order.test_revision_id, alb])
    form = client.get(url).context["form"]
    (name,) = form.names
    assert form.rows[0]["cell"].again
    response = client.post(url, {"shown": form.initial["shown"], name: "31.5"})
    assert response.status_code == 302
    result = Result.objects.get(order=order, component_id=alb)
    assert result.revision == 2
    assert result.revisions.get(number=2).reason == AGAIN.format(run=again.number)
    assert evidence.reentry([order.pk]) == {}
    # The rejected run's own column takes nothing more.
    stale = reverse("runs:enter", args=[first.pk, order.test_revision_id, alb])
    assert client.get(stale).status_code == 302


def test_the_dashboard_list_shows_runs_others_operate_with_something_recorded(
    tech, second, order, more_orders, panel
):
    mine = new_run(tech, panel)
    empty = new_run(second, panel, gather=False)
    enter(tech, order, {"ALB": "31.5"})
    rows = RUNS.filtered(second, {"decision": "awaiting"})
    assert [run.pk for run in rows] == [mine.pk]
    assert not RUNS.filtered(tech, {"decision": "awaiting"}).exists()
    assert empty.pk in RUNS.filtered(tech, {"decision": "undecided"}).values_list("pk", flat=True)


# --- The database's own rules --------------------------------------------------------------------


def test_the_database_keeps_decisions_and_control_values_as_recorded(
    tech, second, order, panel, material
):
    run = new_run(tech, panel)
    control = add_material(tech, run, material)
    record(tech, run, {(control.pk, line_id(panel, "ALB")): "31.0"})
    reading = ControlReading.objects.get()
    for change in (
        lambda: ControlReading.objects.filter(pk=reading.pk).update(value=Decimal("1")),
        lambda: ControlReading.objects.filter(pk=reading.pk).delete(),
        lambda: Run.objects.filter(pk=run.pk).update(
            decision=Decision.ACCEPTED, decided_at=timezone.now(), decided_by=tech
        ),
        lambda: ControlReading.objects.create(
            position=control,
            component_id=line_id(panel, "HW"),
            value=Decimal("1"),
            outcome=Outcome.NOT_EVALUATED,
            recorded_by=tech,
        ),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()
    Run.objects.filter(pk=run.pk).update(
        decision=Decision.ACCEPTED,
        decided_at=timezone.now(),
        decided_by=second,
        revision=revision(run) + 1,
    )
    for change in (
        lambda: Run.objects.filter(pk=run.pk).update(decision=Decision.REJECTED),
        lambda: Position.objects.filter(pk=control.pk).update(
            removed_at=timezone.now(), removed_by=tech, removed_reason="Late."
        ),
        lambda: ControlReading.objects.create(
            position=control,
            component_id=line_id(panel, "GLU"),
            value=Decimal("5"),
            low=Decimal("4.5"),
            outcome=Outcome.WITHIN,
            recorded_by=tech,
        ),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()


def test_a_retired_line_with_a_range_no_longer_stops_acceptance(sup, tech, second, panel, material):
    from catalog.models import Component

    run = new_run(tech, panel, gather=False)
    control = add_material(tech, run, material)
    record(tech, run, {(control.pk, line_id(panel, "ALB")): "31.0"})
    with pytest.raises(ValidationError, match=acceptance.CONTROL_MISSING):
        decide(second, run, Decision.ACCEPTED)
    Component.objects.filter(pk=line_id(panel, "GLU")).update(is_active=False)
    decide(second, run, Decision.ACCEPTED)


def test_a_referred_order_on_a_run_still_waits_for_its_acceptance(tech, order, panel):
    from dataclasses import dataclass

    from accessions.registry import Registry

    @dataclass
    class Outside:
        @staticmethod
        def read(order, *, locked):
            return sources.Source(template="outside.html", record="outside")

    new_run(tech, panel)
    saved = sources.PROVIDERS
    sources.PROVIDERS = Registry()
    sources.PROVIDERS.register("first", Outside, app="referrals")
    for key, value in saved.items():
        sources.PROVIDERS.register(key, value, app=key)
    try:
        found = sources.source_of(OrderedTest.objects.get(pk=order.pk))
    finally:
        sources.PROVIDERS = saved
    assert found.template == "outside.html"
    assert found.unreviewable == evidence.WAITING


def test_rejecting_records_an_event_on_each_order_taken_off(tech, second, order, panel):
    run = new_run(tech, panel)
    enter(tech, order, {"ALB": "31.5"})
    decide(second, run, Decision.REJECTED, reason="Control failed.")
    event = AuditEvent.objects.get(action="orderedtest.run_rejected", object_id=str(order.pk))
    assert (event.actor, event.reason, event.after["run"]) == (
        second,
        "Control failed.",
        run.number,
    )


def test_earlier_results_query_runs_with_the_runs_provider(tech, order, panel):
    """reports.earlier puts every provider's names() in Exists, so a run's must be a query."""
    from reports import earlier

    new_run(tech, panel)
    enter(tech, order, {"ALB": "31.5"})
    assert list(evidence.names([1])) == []
    assert "runs" in dict(sources.PROVIDERS.items())
    assert list(earlier.eligible()) == []


def test_an_order_removed_before_the_decision_has_its_results_entered_again(
    tech, second, reviewer, order, panel
):
    """Taking an order off an undecided run does not let its results skip the acceptance."""
    run = new_run(tech, panel)
    enter(tech, order, {"ALB": "31.5"})
    take_off(tech, run, Position.objects.get(run=run, order=order))
    assert evidence.reentry([order.pk]) == {order.pk: frozenset({line_id(panel, "ALB")})}
    found = sources.source_of(OrderedTest.objects.get(pk=order.pk))
    assert found.recheck == {line_id(panel, "ALB")} and found.record["left"] == [run.number]
    assert OrderedTest.objects.filter(pk=order.pk).filter(evidence.needs_recheck()).exists()
    event = AuditEvent.objects.get(action="orderedtest.run_removed", object_id=str(order.pk))
    assert event.after["run"] == run.number and event.actor == tech
    # A run left with nothing saved on it is not named; a value saved on the order before it went
    # on that run is not the run's.
    later = new_run(tech, panel)
    take_off(tech, later, Position.objects.get(run=later, order=order))
    assert evidence.runs_left(order) == [run.number]
    assert evidence.reentry([order.pk]) == {order.pk: frozenset({line_id(panel, "ALB")})}
    enter(tech, order, {"ALB": "31.5"}, reason="Entered again off the run.")
    assert evidence.reentry([order.pk]) == {}
    assert evidence.runs_left(order) == []


def test_a_complete_order_removed_from_an_undecided_run_goes_back_in_progress(
    tech, order, panel, complete_order_of
):
    run = new_run(tech, panel)
    complete_order_of(order)
    before = OrderedTest.objects.get(pk=order.pk).revision
    take_off(tech, run, Position.objects.get(run=run, order=order))
    found = OrderedTest.objects.get(pk=order.pk)
    assert found.status == OrderStatus.IN_PROGRESS and found.revision == before + 1
    event = AuditEvent.objects.get(action="orderedtest.run_removed", object_id=str(order.pk))
    assert event.before["status"] == OrderStatus.COMPLETE and event.after["run"] == run.number


def test_a_new_run_is_accepted_only_once_the_lines_are_entered_again(
    tech, second, order, panel, complete_order_of, value
):
    first = new_run(tech, panel)
    complete_order_of(order)
    decide(second, first, Decision.REJECTED, reason="Control failed.")
    again = new_run(tech, panel)
    # Every line still has its value from the rejected run, so none is empty.
    assert acceptance.refusal(Run.objects.get(pk=again.pk)) == acceptance.REENTRY_OPEN
    with pytest.raises(ValidationError, match="enter again"):
        decide(second, again, Decision.ACCEPTED)
    enter(
        tech,
        order,
        dict(FULL_PANEL, HW=value("NEG").pk),
        reason=f"Entered again on run {again.number}.",
    )
    decide(second, again, Decision.ACCEPTED)
    assert Run.objects.get(pk=again.pk).decision == Decision.ACCEPTED
