"""The same hold governs both decisions, re-review and every reviewed line a version repeats."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accessions.days import day_start, laboratory_date
from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import cancel
from accessions.tests.order_fixtures import place as order_tests
from catalog.lab_tests import update_test
from core.models import AuditEvent
from holds import rules, services
from holds.models import HeldOrder, Hold, Lift
from holds.selectors import totals
from holds.tests.examples import place
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import claim_now, finish, release
from reports.tests.test_amendments import amend, line
from reports.tests.test_database import insert, next_row, row_of
from results.models import Review
from results.review_selectors import review_figures, review_queue
from results.tests.conftest import complete, enter, review, review_claim

pytestmark = pytest.mark.django_db


def lift(user, hold):
    return services.lift_hold(actor=user, hold_id=hold.pk, reason="Checked the original record.")


def test_overlap_covers_both_decisions_and_does_not_waive_independence(
    order, second, complete_order_of, tech, sup, reviewer, authorize_review
):
    done = complete_order_of(order)
    earlier = review_claim(done)
    first = place(sup, order, second, reference="EXAMPLE-28")
    extra = place(sup, test_id=order.test_id)
    assert first.order_count == 2 and first.accession == order.accession
    assert totals(sup) == {"count": 2, "parts": {"orders": 2}}
    assert review_queue(reviewer).get().on_hold
    assert review_figures(reviewer).count == 0
    for decision in ("accepted", "returned"):
        with pytest.raises(ValidationError, match="on hold"):
            review(
                reviewer,
                done,
                decision=decision,
                reason="Recheck." if decision == "returned" else "",
                shown=earlier,
            )
    assert not Review.objects.exists()
    lift(sup, first)
    assert totals(sup) == {"count": 1, "parts": {"orders": 1}}
    with pytest.raises(ValidationError, match="on hold"):
        review(reviewer, done)
    lift(sup, extra)
    assert review_figures(reviewer).count == 1
    # The entrant holds a review grant too, so only independence refuses the review.
    with pytest.raises(ValidationError, match="someone else"):
        review(authorize_review(tech), done)
    review(reviewer, done)
    assert Review.objects.get().reviewed_by == reviewer


def test_test_scope_spans_old_and_new_revisions_retirement_and_new_orders(
    order, sup, tech, panel, add, cs
):
    hold = place(sup, test_id=panel.pk)
    panel.refresh_from_db()
    updated = update_test(
        actor=sup,
        test_id=panel.pk,
        name="Example new name",
        reason="New label.",
        expected_revision=panel.revision,
    )
    newer = order_tests(tech, add(decision="accepted"), updated)[0]
    assert newer.test_revision_id != order.test_revision_id
    update_test(
        actor=sup,
        test_id=panel.pk,
        expected_revision=updated.revision,
        is_active=False,
        reason="Retired.",
    )
    assert rules.held_orders(OrderedTest.objects.all()).count() == 2
    cancel(cs, newer)
    assert totals(sup)["parts"] == {"orders": 1}
    with pytest.raises(ValidationError, match="cancelled"):
        place(sup, newer)
    lift(sup, hold)
    assert not rules.blocked([order.pk])


def test_cancelled_accessions_and_different_accessions_cannot_be_selected(
    order, sup, cs, rex, receive, add, tech, panel
):
    other = receive(animals=[rex])
    specimen = add(accession_id=other.pk, subject=other.subjects.get().pk, decision="accepted")
    another = order_tests(tech, specimen, panel)[0]
    with pytest.raises(ValidationError, match="same accession"):
        place(sup, order, another)
    place(sup, another)
    other.refresh_from_db()
    cancel_accession(
        actor=cs, accession_id=other.pk, expected_revision=other.revision, reason="Duplicate."
    )
    assert totals(sup)["parts"] == {"orders": 0}
    with pytest.raises(ValidationError, match="cancelled"):
        place(sup, another)


def test_unrelated_preliminary_allowed_but_repeated_reviewed_result_blocks_next_release(
    sup, accession, reviewed_order, second, releaser, tech
):
    pending = place(sup, second)
    first = release(releaser, accession).version
    frozen = row_of(first)
    assert first.reported_orders.get(order=second).state == "pending"
    lift(sup, pending)
    finish(second, tech, releaser)
    earlier = claim_now(accession)
    repeated = place(sup, reviewed_order)
    with pytest.raises(ValidationError, match="on hold"):
        release(releaser, accession, shown=earlier)
    assert ReportVersion.objects.count() == 1 and row_of(first) == frozen
    lift(sup, repeated)
    assert release(releaser, accession).version.number == 2


def test_amendment_and_new_values_allowed_but_held_re_review_and_release_wait(
    sup, accession, reviewed_order, releaser, tech
):
    first = release(releaser, accession).version
    frozen = row_of(first)
    pending = place(sup, reviewed_order)
    amend(sup, accession, line(reviewed_order))
    enter(tech, reviewed_order, {"ALB": "23.2"}, reason="Correct the example.")
    complete(tech, reviewed_order)
    with pytest.raises(ValidationError, match="on hold"):
        review(releaser, reviewed_order)
    lift(sup, pending)
    review(releaser, reviewed_order)
    test_hold = place(sup, test_id=reviewed_order.test_id)
    with pytest.raises(ValidationError, match="on hold"):
        release(releaser, accession)
    lift(sup, test_hold)
    assert release(releaser, accession).version.amendment_id
    assert row_of(first) == frozen


def test_typed_arguments_and_lift_finality(sup, order):
    today = laboratory_date(rules.clock())
    for bad in [
        {},
        {"test_id": True},
        {"test_id": 2**63},
        {"order_ids": [False]},
        {"order_ids": [order.pk], "test_id": order.test_id},
        *[{"order_ids": [order.pk], "reason": s} for s in ["", " \u2002 ", "a\x00b", "a" * 1001]],
        {"order_ids": [order.pk], "reference": "a" * 161},
        {"order_ids": [order.pk], "starts_on": datetime.now(UTC)},
        {"order_ids": [order.pk], "ends_on": today - timedelta(days=1)},
        {
            "order_ids": [order.pk],
            "starts_on": today - timedelta(days=5),
            "ends_on": today - timedelta(days=1),
        },
    ]:
        with pytest.raises(ValidationError):
            place(sup, **bad)
    assert not Hold.objects.exists()
    future = today + timedelta(days=4)
    scheduled = place(sup, order, starts_on=future, ends_on=future)
    assert not rules.blocked([order.pk])
    with pytest.raises(ValidationError):
        services.lift_hold(actor=sup, hold_id=scheduled.pk, reason=" ")
    lift(sup, scheduled)
    with pytest.raises(ValidationError, match="already ended"):
        lift(sup, scheduled)
    assert not rules.active(datetime.combine(future, datetime.min.time(), tzinfo=UTC)).exists()


@pytest.mark.parametrize(
    ("day", "start", "hours"),
    [(date(2032, 3, 14), 5, 23), (date(2032, 11, 7), 4, 25)],
)
def test_local_dates_include_both_midnights_across_clock_changes(
    settings, day, start, hours, sup, order
):
    settings.TIME_ZONE = "America/New_York"
    hold = place(sup, order, starts_on=day, ends_on=day)
    instant = datetime(day.year, day.month, day.day, start, tzinfo=UTC)
    next_day = instant + timedelta(hours=hours)
    tick = timedelta(microseconds=1)
    with timezone.override("Asia/Tokyo"):
        assert not rules.active(instant - tick).exists()
        assert rules.active(instant).get() == hold
        assert rules.active(next_day - tick).get() == hold
        assert not rules.active(next_day).exists()
    with patch("holds.rules.clock", return_value=next_day), pytest.raises(ValidationError):
        lift(sup, hold)


@pytest.mark.parametrize("action", ["review", "release"])
def test_decision_uses_the_clock_after_waiting_until_the_first_day(
    action, order, accession, complete_order_of, sup, releaser
):
    done = complete_order_of(order)
    if action == "release":
        review(releaser, done)
    tomorrow = laboratory_date(rules.clock()) + timedelta(days=1)
    place(sup, order, starts_on=tomorrow, ends_on=tomorrow)
    # The read was before midnight. Simulate the statement after the locks being
    # issued on the next laboratory day, when the scheduled hold is in force.
    with patch("holds.rules.Now", return_value=day_start(tomorrow)):
        assert not rules.blocked([order.pk])
        with pytest.raises(ValidationError, match="on hold"):
            if action == "review":
                review(releaser, done)
            else:
                release(releaser, accession)


def test_history_is_append_only_private_and_atomic(sup, order, second):
    with (
        patch("holds.services.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        place(sup, order)
    assert not Hold.objects.exists() and not HeldOrder.objects.exists()
    hold = place(sup, order, reference="EXTERNAL-A102", reason="Private example")
    with (
        patch("holds.services.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        lift(sup, hold)
    assert rules.blocked([order.pk]) and not Lift.objects.exists()
    end = lift(sup, hold)
    events = AuditEvent.objects.filter(object_type="holds.hold", object_id=str(hold.pk))
    assert set(events.values_list("action", flat=True)) == {"hold.placed", "hold.lifted"}
    for event in events:
        assert event.actor_id == sup.pk and not event.reason
        assert "Private example" not in str(event.after)
        assert hold.reference not in str(event.after)
    assert end.lifted_by == hold.placed_by == sup and hold.placed_at <= end.lifted_at
    for model, field in [(Hold, "reason"), (HeldOrder, "order_id"), (Lift, "reason")]:
        with pytest.raises(IntegrityError, match="history"), transaction.atomic():
            model.objects.update(**{field: second.pk if model == HeldOrder else "Edited"})
        with pytest.raises(IntegrityError, match="history"), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(f"DELETE FROM {model._meta.db_table}")
    with pytest.raises(IntegrityError, match="selection"), transaction.atomic():
        HeldOrder.objects.create(hold=hold, order=second)


def test_database_refuses_both_review_and_report_even_when_a_page_check_is_skipped(
    sup, complete_order_of, order, releaser, accession
):
    done = complete_order_of(order)
    first = place(sup, done)
    with pytest.raises(IntegrityError, match="on hold"), transaction.atomic():
        Review.objects.create(
            order=done,
            number=1,
            reviewed_by=releaser,
            order_revision=done.revision,
            decision="accepted",
        )
    with (
        patch("holds.rules.blocked", return_value=False),
        pytest.raises(ValidationError, match="on hold"),
    ):
        review(releaser, done)
    lift(sup, first)
    accepted = review(releaser, done).review
    version = release(releaser, accession).version
    place(sup, test_id=done.test_id)
    with pytest.raises(IntegrityError, match="on hold"), transaction.atomic():
        later = insert(next_row(version))
        ReportedOrder.objects.create(
            version_id=later, order=done, state="reviewed", review=accepted
        )
    assert ReportVersion.objects.count() == 1


def test_supervisor_rechecked_after_account_change(sup, order):
    hold = place(sup, order)
    type(sup).objects.filter(pk=sup.pk).update(is_active=False)
    with pytest.raises(PermissionDenied):
        lift(sup, hold)
    with pytest.raises(PermissionDenied):
        place(sup, order)
