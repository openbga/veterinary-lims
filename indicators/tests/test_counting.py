"""Each clock is laboratory-local. Counts for all five sources equal their stored members.

Turnaround counts an order by its first completion, whatever its status now. An open order
counts late once its due day is before the laboratory day of counting.
"""

from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from accessions.order_models import OrderStatus
from accessions.orders import cancel_order
from accessions.services import cancel_accession
from indicators.counting import MEASURES, capture, empty_totals, live_totals, records
from indicators.months import following
from reports.tests.conftest import finish, release
from reports.tests.test_amendments import amend, line
from results.tests.conftest import complete, enter, review
from turnaround.selectors import monthly_counts
from turnaround.services import save_holiday, save_target, save_weekdays

pytestmark = pytest.mark.django_db


def compare(first, counted_on=None):
    """Check the live grouped reading against the scheduler and all its drill-downs."""
    end = following(first)
    counted_on = counted_on or laboratory_today()
    stored, members = capture(first, end, counted_on)
    assert live_totals(first, end, counted_on).get(first, empty_totals()) == stored
    for key, measure in MEASURES.items():
        assert records(measure, first, end, counted_on).count() == stored[key], key
    turnaround = [row for row in members if row.family == "turnaround"]
    assert stored["counted"] == stored["finished"] + stored["overdue"]
    assert stored["counted"] + stored["not-yet-due"] == len(turnaround)
    return stored, members


def outcomes(members):
    return {row.record_id: row.outcome for row in members if row.family == "turnaround"}


def test_cancelled_accession_keeps_only_receipt_outcomes(
    period, accession, second, tech, releaser, sup, add, leaked
):
    add(decision="rejected", rejection_reason=leaked, rejection_note="Insufficient example.")
    add(decision="pending")
    finish(second, tech, releaser)
    save_target(actor=sup, test_code=second.test.code, business_days=1, expected_revision=0)
    totals, _ = compare(period)
    assert totals["received"] == totals["reviewed"] == totals["finished"] == 1
    assert totals["decided"] == totals["decisions"] == 2
    accession.refresh_from_db()
    cancel_accession(
        actor=sup,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Submitted twice.",
    )
    totals, rows = compare(period)
    assert totals["decisions"] == 2 and totals["rejected"] == 1
    assert totals["sections"] == {}
    assert totals["received"] == totals["decided"] == totals["reviewed"] == totals["finished"] == 0
    assert len(rows) == 2 and all(item.cancelled for item in rows)


def test_open_order_waits_until_past_due_and_cancelled_order_never_counts(period, second, sup):
    save_target(actor=sup, test_code=second.test.code, business_days=0, expected_revision=0)
    # Due on the day of receipt at the earliest: not yet past due on that day.
    totals, members = compare(period)
    assert totals["finished"] == totals["counted"] == totals["overdue"] == 0
    assert totals["not-yet-due"] == totals["sections"]["SEROLOGY"]["not-yet-due"] == 1
    assert outcomes(members) == {second.pk: "not-yet-due"}
    (row,) = [item for item in members if item.family == "turnaround"]
    assert row.evidence["completed"] is None
    totals, members = compare(period, following(period))
    assert totals["counted"] == totals["overdue"] == 1
    assert totals["on-time"] == totals["finished"] == totals["not-yet-due"] == 0
    assert outcomes(members) == {second.pk: "overdue"}
    cancel_order(
        actor=sup, order_id=second.pk, expected_revision=second.revision, reason="Ordered twice."
    )
    totals, _ = compare(period, following(period))
    assert totals["received"] == totals["decided"] == 1
    assert not totals["sections"] and not totals["counted"] and not totals["not-yet-due"]


def test_no_target_stays_out_and_a_returned_order_keeps_its_first_completion(
    period, second, tech, releaser, sup
):
    enter(tech, second, {"RESULT": "1:64"})
    complete(tech, second)
    totals, _ = compare(period)
    assert not totals["reviewed"] and not totals["finished"] and not totals["not-yet-due"]
    save_target(actor=sup, test_code=second.test.code, business_days=1, expected_revision=0)
    assert compare(period)[0]["finished"] == 1
    first = second.turnaround_completion.completed_at
    review(releaser, second, decision="returned", reason="Check example notes.")
    second.refresh_from_db()
    assert second.status == OrderStatus.IN_PROGRESS
    totals, members = compare(period, following(period))
    assert not totals["reviewed"] and not totals["overdue"]
    assert totals["finished"] == totals["counted"] == 1
    (row,) = [item for item in members if item.family == "turnaround"]
    assert datetime.fromisoformat(row.evidence["completed"]) == first


def test_working_days_holidays_and_due_day_inclusive_as_in_turnaround(
    period, second, tech, releaser, sup
):
    finish(second, tech, releaser)
    save_weekdays(actor=sup, weekdays=range(7), expected_revision=0, reason="Seven-day staffing.")
    receipt = period + timedelta(days=2)
    # The database records the true first transition even with the application clock pinned.
    from accessions.days import laboratory_date

    completed = laboratory_date(second.turnaround_completion.completed_at)
    days = (completed - receipt).days
    assert days > 1
    save_target(actor=sup, test_code=second.test.code, business_days=days - 1, expected_revision=0)
    before, _ = compare(period)
    assert before["finished"] == 1 and before["on-time"] == 0
    save_holiday(actor=sup, day=receipt + timedelta(days=1), name="Synthetic closure")
    current, members = compare(period)
    (expected,) = monthly_counts(sup, period)
    assert current["on-time"] == expected["on_time"] == 1
    assert current["finished"] == expected["on_time"] + expected["late"] == 1
    finished = next(row for row in members if row.family == "turnaround")
    assert finished.evidence["due"] == completed.isoformat() and finished.outcome == "on-time"
    assert current["sections"]["SEROLOGY"]["on-time"] == 1


def test_review_once_per_month_and_amended_release_at_exact_cutoff(
    period, accession, second, tech, releaser, sup, monkeypatch
):
    next_month = following(period)
    cutoff = day_start(next_month)
    finish(second, tech, releaser)
    initial = release(releaser, accession).version
    sample = line(second, "RESULT")
    amend(sup, accession, sample)
    one, _ = compare(period)
    assert one["released"] == 1 and one["amended"] == 0
    when = cutoff - timedelta(microseconds=1)
    monkeypatch.setattr(timezone, "now", lambda: when)
    enter(tech, second, {"RESULT": "1:128"}, reason="Correction.")
    complete(tech, second)
    review(releaser, second)
    first_amendment = release(releaser, accession).version
    assert first_amendment.amendment.base == initial
    amend(sup, accession, sample)
    when = cutoff
    enter(tech, second, {"RESULT": "1:256"}, reason="Second correction.")
    complete(tech, second)
    review(releaser, second)
    second_amendment = release(releaser, accession).version
    assert second_amendment.amendment.base == first_amendment
    with timezone.override("Asia/Kathmandu"):
        earlier, rows = compare(period)
        newer, _ = compare(next_month)
        both = live_totals(period, following(next_month), laboratory_today())
    assert both == {period: earlier, next_month: newer}
    assert earlier["reviewed"] == newer["reviewed"] == 1
    assert earlier["received"] == earlier["decided"] == 1
    assert newer["received"] == newer["decided"] == 0
    assert earlier["released"] == 2 and earlier["amended"] == 1
    assert newer["released"] == newer["amended"] == 1
    (order,) = [item for item in rows if item.family == "reviewed"]
    assert order.record_id == second.pk
    assert datetime.fromisoformat(order.evidence["at"]) == cutoff - timedelta(microseconds=1)


@pytest.mark.django_db(transaction=True)
def test_old_installation_has_no_known_first_completion(period, second, tech, releaser, sup):
    MigrationExecutor(connection).migrate([("turnaround", None)])
    try:
        finish(second, tech, releaser)
    finally:
        MigrationExecutor(connection).migrate([("turnaround", "0002_dated_demonstration")])
    save_target(actor=sup, test_code=second.test.code, business_days=10, expected_revision=0)
    (turnaround,) = monthly_counts(sup, period)
    assert turnaround["unknown_completion"] == 1
    totals, _ = compare(period, following(period))
    assert totals["reviewed"] == 1
    assert totals["finished"] == totals["on-time"] == 0
    # Finished at an unknown time, so neither open nor counted late.
    assert totals["counted"] == totals["overdue"] == totals["not-yet-due"] == 0


def test_an_amendment_reopening_the_order_keeps_its_first_completion(
    period, accession, second, tech, releaser, sup
):
    finish(second, tech, releaser)
    save_target(actor=sup, test_code=second.test.code, business_days=100, expected_revision=0)
    release(releaser, accession)
    first = second.turnaround_completion.completed_at
    before, _ = compare(period)
    assert before["finished"] == before["on-time"] == before["counted"] == 1
    amend(sup, accession, line(second, "RESULT"))
    second.refresh_from_db()
    assert second.status == OrderStatus.IN_PROGRESS
    after, members = compare(period, following(period))
    assert after["finished"] == after["on-time"] == after["counted"] == 1
    assert after["overdue"] == after["not-yet-due"] == 0
    assert outcomes(members) == {second.pk: "on-time"}
    (row,) = [item for item in members if item.family == "turnaround"]
    assert datetime.fromisoformat(row.evidence["completed"]) == first
    # The Turnaround page's report counts by status now, so it shows the order open.
    (report,) = monthly_counts(sup, period)
    assert (report["open_count"], report["on_time"], report["late"]) == (1, 0, 0)


def test_open_orders_count_late_once_past_due_and_wait_while_not_yet_due(
    period, order, second, sup
):
    save_target(actor=sup, test_code=order.test.code, business_days=1, expected_revision=0)
    save_target(actor=sup, test_code=second.test.code, business_days=100, expected_revision=0)
    receipt, _ = compare(period)
    assert receipt["counted"] == receipt["on-time"] == receipt["overdue"] == 0
    assert receipt["not-yet-due"] == 2
    close = following(period)
    totals, members = compare(period, close)
    assert totals["counted"] == totals["overdue"] == 1
    assert totals["on-time"] == totals["finished"] == 0
    assert totals["not-yet-due"] == 1
    assert outcomes(members) == {order.pk: "overdue", second.pk: "not-yet-due"}
    clinpath, serology = totals["sections"]["CLINPATH"], totals["sections"]["SEROLOGY"]
    assert (clinpath["counted"], clinpath["overdue"], clinpath["not-yet-due"]) == (1, 1, 0)
    assert (serology["counted"], serology["overdue"], serology["not-yet-due"]) == (0, 0, 1)
    rows = {row.record_id: row.evidence for row in members if row.family == "turnaround"}
    assert rows[order.pk]["due"] < close.isoformat() <= rows[second.pk]["due"]
    assert rows[order.pk]["completed"] is rows[second.pk]["completed"] is None
