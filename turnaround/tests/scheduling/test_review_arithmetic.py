"""Independent review: the business-day arithmetic against a reference written from the decisions.

A positive target counts working days after the receipt day; zero is the first working day on or
after receipt; a working day is a weekday of the laboratory's week that is not an active holiday.
"""

import random
from datetime import date, datetime, timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.tests.order_fixtures import place
from turnaround.models import Holiday, Target, WorkingWeek
from turnaround.selectors import (
    BusinessDueDay,
    monthly_counts,
    order_deadline,
    scheduled_orders,
)

pytestmark = pytest.mark.django_db

SQL = "SELECT " + BusinessDueDay.template % {"expressions": "%s::date, %s::integer"}


def reference(receipt, target, weekdays, holidays):
    if target is None:
        return None

    def working(day):
        return day.weekday() in weekdays and day not in holidays

    day = receipt
    if target == 0:
        while not working(day):
            day += timedelta(days=1)
        return day
    counted = 0
    while counted < target:
        day += timedelta(days=1)
        if working(day):
            counted += 1
    return day


def database(receipt, target):
    with connection.cursor() as cursor:
        cursor.execute(SQL, [receipt, target])
        return cursor.fetchone()[0]


def calendar(mask, active, retired=()):
    WorkingWeek.objects.update_or_create(pk=1, defaults={"mask": mask})
    Holiday.objects.bulk_create(
        [Holiday(day=d, name="Review closure") for d in active]
        + [Holiday(day=d, name="Retired closure", active=False) for d in retired]
    )


def weekdays_of(mask):
    return {day for day in range(7) if mask & (1 << day)}


@pytest.mark.parametrize("seed", range(12))
def test_generated_calendars_match_the_reference(seed):
    rng = random.Random(seed)
    start = date(2025, 12, 1) + timedelta(days=rng.randrange(0, 60))
    mismatches = []
    for _ in range(6):
        mask = rng.randrange(1, 128)
        span = [start + timedelta(days=i) for i in range(-30, 400)]
        active = set(rng.sample(span, rng.randrange(0, 40)))
        # Bursts of consecutive holidays: a whole closed fortnight.
        if rng.random() < 0.5:
            first = start + timedelta(days=rng.randrange(0, 30))
            active |= {first + timedelta(days=i) for i in range(14)}
        retired = set(rng.sample(span, 10))
        with transaction.atomic():
            calendar(mask, active, retired)
            for _ in range(25):
                receipt = start + timedelta(days=rng.randrange(-5, 40))
                target = rng.choice([0, 0, 1, 1, 2, 3, 4, 5, 6, 7, 8, 9, 13, 14, 20, 45, 120])
                expected = reference(receipt, target, weekdays_of(mask), active)
                actual = database(receipt, target)
                if actual != expected:
                    mismatches.append((mask, receipt, target, expected, actual))
            transaction.set_rollback(True)
    assert mismatches == []


@pytest.mark.parametrize(
    "mask,target",
    [(0b0000001, 32767), (0b1111111, 32767), (0b0011111, 32767), (0b1000000, 500)],
)
def test_large_targets_and_one_day_weeks_match_the_reference(mask, target):
    receipt = date(2026, 12, 30)
    active = {date(2027, 1, 4), date(2027, 1, 11), date(2027, 1, 3), date(2030, 6, 3)}
    with transaction.atomic():
        calendar(mask, active)
        assert database(receipt, target) == reference(receipt, target, weekdays_of(mask), active)
        transaction.set_rollback(True)


def test_none_target_has_no_due_day():
    assert database(date(2026, 12, 9), None) is None


@pytest.fixture(autouse=True)
def laboratory_zone_far_from_utc(settings):
    settings.TIME_ZONE = "America/New_York"


@pytest.fixture
def order_at(cs, receive, rex, add):
    def order(moment, *tests, priority="routine"):
        moment = datetime.fromisoformat(moment)
        accession = receive(animals=[rex], received_at=moment, collected_on=laboratory_date(moment))
        specimen = add(
            accession_id=accession.pk, subject=accession.subjects.get().pk, decision="accepted"
        )
        return place(cs, specimen, *tests, priority=priority)

    return order


@pytest.mark.parametrize("thread_zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago", "UTC"])
def test_receipt_either_side_of_local_midnight_whatever_the_thread_zone(
    cs, order_at, chem, thread_zone
):
    # Wednesday 2025-12-31 23:59 and Thursday 2026-01-01 00:01 in New York.
    (wednesday,) = order_at("2026-01-01T04:59:00+00:00", chem)
    (thursday,) = order_at("2026-01-01T05:01:00+00:00", chem)
    Target.objects.create(test=chem, business_days=1)
    with timezone.override(thread_zone):
        assert order_deadline(cs, wednesday).due_day == date(2026, 1, 1)
        assert order_deadline(cs, thursday).due_day == date(2026, 1, 2)
        assert [(r["test_code"], r["total"]) for r in monthly_counts(cs, date(2026, 1, 1))] == [
            ("CHEM", 1)
        ]
        assert [(r["test_code"], r["total"]) for r in monthly_counts(cs, date(2025, 12, 1))] == [
            ("CHEM", 1)
        ]


@pytest.mark.parametrize(
    "instant,overdue,due_today",
    [
        # Due Monday 2026-01-05. 01:30 UTC Tuesday is still Monday evening in New York.
        ("2026-01-06T01:30:00+00:00", 0, 1),
        # 23:30 UTC Monday is Monday afternoon locally.
        ("2026-01-05T23:30:00+00:00", 0, 1),
        # 05:01 UTC Tuesday is just after local midnight: overdue.
        ("2026-01-06T05:01:00+00:00", 1, 0),
        ("2026-01-05T04:59:00+00:00", 0, 0),
    ],
)
def test_overdue_and_due_today_follow_the_laboratory_day(
    cs, order_at, chem, monkeypatch, instant, overdue, due_today
):
    order_at("2026-01-03T04:59:00+00:00", chem)  # Friday 23:59 local
    Target.objects.create(test=chem, business_days=1)
    moment = datetime.fromisoformat(instant)
    monkeypatch.setattr(timezone, "now", lambda: moment)
    with timezone.override("Pacific/Kiritimati"):
        assert scheduled_orders(cs, deadline="overdue").count() == overdue
        assert scheduled_orders(cs, deadline="today").count() == due_today
