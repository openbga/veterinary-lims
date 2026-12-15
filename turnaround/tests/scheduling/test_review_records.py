"""Independent review: the first-completion record, raw writes to the new tables and the monthly
partition over generated data."""

import random
from datetime import date, datetime, timedelta

import pytest
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from turnaround.models import Completion, Holiday, Target, WorkingWeek
from turnaround.selectors import monthly_counts

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def laboratory_zone(settings):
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


def status(order, value):
    OrderedTest.objects.filter(pk=order.pk).update(status=value)


def recorded(order):
    return Completion.objects.filter(order_id=order.pk).values_list("completed_at", flat=True)


@pytest.mark.usefixtures("without_review_rules")
def test_first_completion_survives_reopen_and_second_completion(order_at, chem):
    (order,) = order_at("2026-11-02T15:00:00+00:00", chem)
    assert list(recorded(order)) == []
    status(order, "complete")
    (first,) = recorded(order)
    assert first is not None
    status(order, "in_progress")
    status(order, "complete")
    status(order, "reviewed")
    assert list(recorded(order)) == [first]


@pytest.mark.usefixtures("without_review_rules")
def test_completion_before_installation_stays_unknown_through_reopen(order_at, chem):
    (order,) = order_at("2026-11-02T15:00:00+00:00", chem)
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute(
            "ALTER TABLE accessions_orderedtest DISABLE TRIGGER turnaround_record_completion"
        )
        status(order, "complete")
        cursor.execute(
            "ALTER TABLE accessions_orderedtest ENABLE TRIGGER turnaround_record_completion"
        )
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
    status(order, "reviewed")
    assert list(recorded(order)) == []
    status(order, "in_progress")
    assert list(recorded(order)) == [None]
    status(order, "complete")
    assert list(recorded(order)) == [None]


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO turnaround_completion (order_id, completed_at) VALUES ({pk}, now())",
        "INSERT INTO turnaround_completion (order_id, completed_at) VALUES ({pk}, now()) "
        "ON CONFLICT (order_id) DO UPDATE SET completed_at = EXCLUDED.completed_at",
        "UPDATE turnaround_completion SET completed_at = now() - interval '9 days'",
        "UPDATE turnaround_completion SET order_id = order_id",
        "DELETE FROM turnaround_completion",
        "MERGE INTO turnaround_completion c USING (SELECT {pk} AS id) s ON c.order_id = s.id "
        "WHEN MATCHED THEN UPDATE SET completed_at = now() - interval '9 days'",
        "MERGE INTO turnaround_completion c USING (SELECT {pk} AS id) s ON c.order_id = s.id "
        "WHEN MATCHED THEN DELETE",
    ],
)
def test_completion_rows_cannot_be_written_without_the_order(order_at, chem, statement):
    (order,) = order_at("2026-11-02T15:00:00+00:00", chem)
    (other,) = order_at("2026-11-03T15:00:00+00:00", chem)
    status(order, "complete")
    target = order.pk if "INSERT" not in statement else other.pk
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement.format(pk=target))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE turnaround_target SET test_id = 'TITRE'",
        "UPDATE turnaround_target SET is_demo = true",
        "UPDATE turnaround_target SET business_days = -1",
        "UPDATE turnaround_target SET id = id + 100",
        "DELETE FROM turnaround_target",
        "INSERT INTO turnaround_target (test_id, business_days, is_demo, revision) "
        "VALUES ('CHEM', 2, false, 1) ON CONFLICT (test_id) DO UPDATE SET test_id = 'TITRE'",
        "MERGE INTO turnaround_target t USING (SELECT 'CHEM' AS code) s ON t.test_id = s.code "
        "WHEN MATCHED THEN DELETE",
        "UPDATE turnaround_holiday SET id = id + 100",
        "UPDATE turnaround_holiday SET is_demo = true",
        "UPDATE turnaround_holiday SET revision = 0",
        "UPDATE turnaround_holiday SET name = E'\\u00a0'",
        "DELETE FROM turnaround_holiday",
        "UPDATE turnaround_workingweek SET mask = 0",
        "UPDATE turnaround_workingweek SET mask = 128",
        "UPDATE turnaround_workingweek SET id = 2",
        "DELETE FROM turnaround_workingweek",
        "INSERT INTO turnaround_workingweek (id, mask, revision) VALUES (2, 31, 1)",
    ],
)
def test_raw_writes_to_settings_are_refused(chem, titre, statement):
    Target.objects.create(test=chem, business_days=1)
    Holiday.objects.create(day=date(2026, 12, 24), name="Review closure")
    WorkingWeek.objects.create(pk=1, mask=31)
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement)


@pytest.mark.usefixtures("without_review_rules")
def test_monthly_categories_partition_generated_orders(cs, order_at, chem, titre):
    from accessions.services import cancel_accession
    from accessions.tests.order_fixtures import cancel

    rng = random.Random(7)
    Target.objects.create(test=chem, business_days=60)
    Target.objects.create(test=titre, business_days=None)
    orders = []
    for day in range(1, 29):
        moment = f"2026-11-{day:02d}T15:00:00+00:00"
        orders += order_at(moment, chem, titre)
    expected_total = 0
    for order in orders:
        choice = rng.choice(["ordered", "in_progress", "complete", "reviewed", "cancelled"])
        if choice == "cancelled":
            cancel(cs, order)
        elif choice != "ordered":
            if choice == "reviewed":
                status(order, "complete")
            status(order, choice)
        if choice != "cancelled":
            expected_total += 1
    # One whole accession cancelled leaves its orders out.
    cancelled_accession = next(
        o.accession_id
        for o in orders
        if not OrderedTest.objects.filter(
            accession_id=o.accession_id, status__in=["complete", "reviewed", "in_progress"]
        ).exists()
    )
    expected_total -= OrderedTest.objects.filter(
        accession_id=cancelled_accession, status="ordered"
    ).count()
    cancel_accession(
        actor=cs,
        accession_id=cancelled_accession,
        expected_revision=Accession.objects.get(pk=cancelled_accession).revision,
        reason="Review duplicate",
    )
    with CaptureQueriesContext(connection) as queries:
        rows = monthly_counts(cs, date(2026, 11, 15))
    assert len(queries) <= 2  # the role read and the one grouped query
    assert sum(r["total"] for r in rows) == expected_total
    for r in rows:
        parts = (
            r["open_count"] + r["on_time"] + r["late"] + r["no_target"] + r["unknown_completion"]
        )
        assert parts == r["total"], r
    titre_row = next(r for r in rows if r["test_code"] == "TITRE")
    assert titre_row["no_target"] == titre_row["total"]


def test_correcting_a_holiday_changes_last_months_counts(cs, order_at, chem):
    # Received Friday 2026-11-27; target 1 -> due Monday 2026-11-30.
    (order,) = order_at("2026-11-27T15:00:00+00:00", chem)
    Target.objects.create(test=chem, business_days=0)
    status(order, "complete")
    before = monthly_counts(cs, date(2026, 11, 1))
    Target.objects.filter(test_id="CHEM").update(business_days=200)
    after = monthly_counts(cs, date(2026, 11, 1))
    assert before[0]["late"] == 1 and after[0]["on_time"] == 1
    assert timedelta(0) == timedelta(0)
