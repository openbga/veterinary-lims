"""Setting up a run, adding and removing orders and controls, and the database's own rules."""

import datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accessions.days import laboratory_today
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import cancel, place
from core.models import AuditEvent
from runs.models import Layout, Position, Run, position_of, well
from runs.services import FULL, STALE, TAKEN, eligible_orders

from .conftest import add_ctrl, add_to, new_run, take_off

pytestmark = pytest.mark.django_db


def current(run):
    return list(
        Position.objects.filter(run=run, removed_at__isnull=True)
        .order_by("number")
        .values_list("number", "order_id", "control")
    )


@pytest.mark.parametrize(
    ("layout", "number", "expected"),
    [
        (Layout.PLATE_96, 1, "A1"),
        (Layout.PLATE_96, 2, "B1"),
        (Layout.PLATE_96, 8, "H1"),
        (Layout.PLATE_96, 9, "A2"),
        (Layout.PLATE_96, 96, "H12"),
        (Layout.PLATE_24, 5, "A2"),
        (Layout.PLATE_384, 384, "P24"),
        (Layout.LIST, 7, ""),
    ],
)
def test_wells_fill_down_each_column(layout, number, expected):
    assert well(layout, number) == expected
    if expected:
        assert position_of(layout, expected.lower()) == number


@pytest.mark.parametrize("text", ["", "I1", "A13", "A0", "A01", "1", "AA"])
def test_a_well_outside_the_plate_is_no_position(text):
    assert position_of(Layout.PLATE_96, text) is None


def test_list_positions_are_whole_numbers_within_the_limit():
    assert position_of(Layout.LIST, "12") == 12
    assert position_of(Layout.LIST, "0") is None
    assert position_of(Layout.LIST, "385") is None


def test_a_new_run_gathers_open_orders_stat_first_then_oldest(tech, order, more_orders, panel):
    routine = more_orders(1)[0]
    stat = more_orders(1, priority="stat")[0]
    run = new_run(tech, panel)
    assert run.number == f"RUN-{laboratory_today():%y}-0001"
    assert current(run) == [(1, stat.pk, ""), (2, order.pk, ""), (3, routine.pk, "")]
    event = AuditEvent.objects.get(action="run.created", object_id=str(run.pk))
    assert event.actor == tech
    assert event.after["orders"] == [stat.pk, order.pk, routine.pk]
    assert new_run(tech, panel).number.endswith("-0002")


def test_gathering_leaves_out_orders_on_a_run_cancelled_or_of_another_test(
    tech, sup, order, more_orders, panel, chem, specimen
):
    cancelled = more_orders(1)[0]
    cancel(sup, cancelled)
    first = new_run(tech, panel)
    assert [row[1] for row in current(first)] == [order.pk]
    other = place(tech, specimen, chem)[0]
    second = new_run(tech, panel)
    assert current(second) == []
    assert other.pk not in eligible_orders(panel.pk).values_list("pk", flat=True)


def test_a_run_can_start_empty_and_take_chosen_orders(tech, order, more_orders, panel):
    later = more_orders(2)
    run = new_run(tech, panel, gather=False)
    assert current(run) == []
    add_to(tech, run, [later[1]])
    assert current(run) == [(1, later[1].pk, "")]
    assert Run.objects.get(pk=run.pk).revision == 2
    with pytest.raises(ValidationError) as caught:
        add_to(tech, run, [later[1]])
    assert TAKEN in caught.value.messages


def test_a_change_drawn_at_an_old_revision_is_refused(tech, order, panel):
    run = new_run(tech, panel, gather=False)
    add_ctrl(tech, run)
    with pytest.raises(ValidationError) as caught:
        from runs.services import add_orders

        add_orders(actor=tech, run_id=run.pk, expected_revision=1, order_ids=[order.pk])
    assert STALE in caught.value.messages


def test_an_order_is_on_one_run_at_a_time(tech, order, panel):
    first = new_run(tech, panel)
    second = new_run(tech, panel, gather=False)
    with pytest.raises(ValidationError):
        add_to(tech, second, [order])
    with pytest.raises(IntegrityError), transaction.atomic():
        Position.objects.create(run=second, number=1, order=order, added_by=tech)
    take_off(tech, first, Position.objects.get(run=first, order=order))
    add_to(tech, second, [order])
    assert current(second) == [(1, order.pk, "")]


def test_controls_take_a_chosen_well_or_the_first_free_one(tech, order, panel):
    run = new_run(tech, panel, layout=Layout.PLATE_96)
    assert add_ctrl(tech, run, "Negative control", "h12").number == 96
    assert add_ctrl(tech, run, "Positive control").number == 2
    with pytest.raises(ValidationError) as caught:
        add_ctrl(tech, run, "Blank", "A1")
    assert "already uses" in str(caught.value)
    with pytest.raises(ValidationError) as caught:
        add_ctrl(tech, run, "Blank", "Z9")
    assert "Enter a well" in str(caught.value)
    with pytest.raises(ValidationError):
        add_ctrl(tech, run, "   ")


def test_a_full_plate_takes_nothing_more(tech, order, panel):
    run = new_run(tech, panel, layout=Layout.PLATE_24, gather=False)
    Position.objects.bulk_create(
        Position(run=run, number=n, control=f"Control {n}", added_by=tech) for n in range(1, 25)
    )
    with pytest.raises(ValidationError) as caught:
        add_to(tech, run, [order])
    assert FULL in caught.value.messages
    with pytest.raises(ValidationError):
        add_ctrl(tech, run)


def test_removal_keeps_the_position_with_who_and_why(tech, order, more_orders, panel):
    more_orders(1)
    run = new_run(tech, panel)
    first = Position.objects.get(run=run, number=1)
    with pytest.raises(ValidationError):
        take_off(tech, run, first, reason=" ")
    take_off(tech, run, first)
    first.refresh_from_db()
    assert first.removed_by == tech and first.removed_reason.startswith("Specimen clotted")
    assert order.pk in eligible_orders(panel.pk).values_list("pk", flat=True)
    event = AuditEvent.objects.get(action="run.position_removed")
    assert event.reason == first.removed_reason
    # The freed number is the next one used.
    assert add_ctrl(tech, run).number == 1


@pytest.mark.parametrize("role", ["client_services", "billing"])
def test_only_roles_that_enter_results_change_runs(make_user, tech, order, panel, role):
    other = make_user("other", role)
    with pytest.raises(PermissionDenied):
        new_run(other, panel, operator=tech)
    run = new_run(tech, panel)
    with pytest.raises(PermissionDenied):
        add_ctrl(other, run)


def test_the_operator_enters_results(make_user, tech, order, panel):
    desk = make_user("desk", "client_services")
    with pytest.raises(ValidationError) as caught:
        new_run(tech, panel, operator=desk)
    assert "operator" in caught.value.message_dict


def test_the_set_up_day_and_instrument_are_checked(tech, order, panel):
    with pytest.raises(ValidationError) as caught:
        new_run(tech, panel, set_up_on=laboratory_today() + datetime.timedelta(days=400))
    assert "set_up_on" in caught.value.message_dict
    with pytest.raises(ValidationError) as caught:
        new_run(tech, panel, instrument="  ")
    assert "instrument" in caught.value.message_dict


def test_the_database_keeps_runs_and_positions_as_recorded(tech, order, panel, chem, specimen):
    run = new_run(tech, panel)
    row = Position.objects.get(run=run)
    for change in (
        lambda: Run.objects.filter(pk=run.pk).update(instrument="Changed"),
        lambda: Run.objects.filter(pk=run.pk).delete(),
        lambda: Position.objects.filter(pk=row.pk).update(number=5),
        lambda: Position.objects.filter(pk=row.pk).delete(),
        lambda: Position.objects.create(run=run, number=385, control="Blank", added_by=tech),
        lambda: Position.objects.create(
            run=run, number=2, order=place(tech, specimen, chem)[0], added_by=tech
        ),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()
    Position.objects.filter(pk=row.pk).update(
        removed_at=timezone.now(), removed_by=tech, removed_reason="Entered twice."
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Position.objects.filter(pk=row.pk).update(removed_reason="Rewritten.")


def test_a_closed_order_cannot_be_placed(tech, sup, order, panel):
    run = new_run(tech, panel, gather=False)
    cancel(sup, OrderedTest.objects.get(pk=order.pk))
    with pytest.raises(ValidationError):
        add_to(tech, run, [order])
    with pytest.raises(IntegrityError), transaction.atomic():
        Position.objects.create(run=run, number=1, order=order, added_by=tech)


def test_gathering_leaves_out_orders_sent_to_a_referral_laboratory(cs, sup, tech, order, panel):
    from referrals.services import order_state, refer_order, save_laboratory

    lab = save_laboratory(actor=sup, code="EXAMPLE", name="Example Reference Lab", deadline_days=5)
    held = OrderedTest.objects.select_related("accession", "specimen").get(pk=order.pk)
    refer_order(
        actor=cs,
        order_id=order.pk,
        shown=order_state(held),
        laboratory_id=lab.pk,
        laboratory_revision=lab.revision,
    )
    assert current(new_run(tech, panel)) == []


def test_gathering_skips_an_order_taken_meanwhile(tech, order, more_orders, panel, monkeypatch):
    """Two people gathering at once: the second run takes what is still free, not an error."""
    from runs import services

    other = more_orders(1)[0]
    first = new_run(tech, panel, gather=False)
    real = services.eligible_orders
    calls = []

    def stale_then_real(test_id):
        calls.append(test_id)
        if len(calls) == 1:
            # The unlocked reading sees both orders; the first run then takes `order`.
            seen = list(real(test_id).values_list("pk", flat=True))
            add_to(tech, first, [order])
            return OrderedTest.objects.filter(pk__in=seen).order_by("pk")
        return real(test_id)

    monkeypatch.setattr(services, "eligible_orders", stale_then_real)
    second = new_run(tech, panel)
    assert current(second) == [(1, other.pk, "")]
