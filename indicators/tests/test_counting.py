"""Each clock is laboratory-local. Counts for all five sources equal their stored members."""

from datetime import datetime, timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.days import day_start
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


def compare(first):
    """Check the live grouped reading against the scheduler and all its drill-downs."""
    end = following(first)
    stored, members = capture(first, end)
    assert live_totals(first, end).get(first, empty_totals()) == stored
    for key, measure in MEASURES.items():
        assert records(measure, first, end).count() == stored[key], key
    return stored, members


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


def test_open_and_cancelled_orders_cannot_enter_finished_count(period, second, sup):
    save_target(actor=sup, test_code=second.test.code, business_days=0, expected_revision=0)
    assert compare(period)[0]["finished"] == 0
    cancel_order(
        actor=sup, order_id=second.pk, expected_revision=second.revision, reason="Ordered twice."
    )
    totals, _ = compare(period)
    assert totals["received"] == totals["decided"] == 1
    assert not totals["sections"] and not totals["finished"]


def test_no_target_and_returned_result_stay_out(period, second, tech, releaser, sup):
    enter(tech, second, {"RESULT": "1:64"})
    complete(tech, second)
    totals, _ = compare(period)
    assert not totals["reviewed"] and not totals["finished"]
    save_target(actor=sup, test_code=second.test.code, business_days=1, expected_revision=0)
    assert compare(period)[0]["finished"] == 1
    review(releaser, second, decision="returned", reason="Check example notes.")
    totals, _ = compare(period)
    assert not totals["reviewed"] and not totals["finished"]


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
    finished = next(row for row in members if row.family == "finished")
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
        both = live_totals(period, following(next_month))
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
    totals, _ = compare(period)
    assert totals["reviewed"] == 1
    assert totals["finished"] == totals["on-time"] == 0
