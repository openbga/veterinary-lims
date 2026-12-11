from datetime import UTC, date, datetime, timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date, laboratory_zone
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import cancel, place
from catalog.lab_tests import update_test
from turnaround.models import Holiday, Target, WorkingWeek
from turnaround.selectors import monthly_counts, order_deadline, scheduled_orders, section_deadlines

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def laboratory_clock_zone(settings):
    # The local dates in the synthetic receipts are specified for this laboratory.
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


def test_due_days_skip_the_receipt_day_and_holidays_across_new_year(
    cs, order_at, chem, monkeypatch
):
    # Two instants either side of the lab's midnight, on Monday/Tuesday.
    (a,) = order_at("2024-12-31T04:59:59+00:00", chem)
    (b,) = order_at("2024-12-31T05:00:01+00:00", chem, priority="stat")
    Target.objects.create(test=chem, business_days=1, is_demo=True)
    Holiday.objects.create(day=date(2024, 12, 31), name="Calendar closure", is_demo=True)
    Holiday.objects.create(day=date(2025, 1, 1), name="Annual closure")

    # Midnight falls just before the second receipt. The 31st is a holiday both as a
    # candidate due date for a and as the actual receipt date for b.
    assert order_deadline(cs, a).due_day == order_deadline(cs, b).due_day == date(2025, 1, 2)
    assert order_deadline(cs, a).is_demo_target and order_deadline(cs, a).uses_demo_calendar
    with timezone.override("Pacific/Kiritimati"):
        for instant, deadline in (
            ("2025-01-03T01:30:00+00:00", "today"),
            ("2025-01-03T23:30:00+00:00", "overdue"),
        ):
            instant = datetime.fromisoformat(instant)
            monkeypatch.setattr(timezone, "now", lambda moment=instant: moment)
            assert [row.pk for row in scheduled_orders(cs, deadline=deadline)] == [b.pk, a.pk]
            opposite = "overdue" if deadline == "today" else "today"
            assert not scheduled_orders(cs, deadline=opposite).exists()


def test_midnight_changes_due_date_and_receipt_month(cs, order_at, chem):
    (a,) = order_at("2025-01-01T04:59:59+00:00", chem)
    (b,) = order_at("2025-01-01T05:00:00+00:00", chem)
    Target.objects.create(test=chem, business_days=1)
    with timezone.override("Asia/Tokyo"):
        assert order_deadline(cs, a).due_day == date(2025, 1, 1)
        assert order_deadline(cs, b).due_day == date(2025, 1, 2)
        assert monthly_counts(cs, date(2024, 12, 1))[0]["open_count"] == 1
        assert monthly_counts(cs, date(2025, 1, 31))[0]["open_count"] == 1


def test_zero_day_target_rolls_a_closed_receipt_to_the_first_open_day(cs, order_at, chem):
    (one,) = order_at("2024-12-28T18:00:00+00:00", chem)  # Saturday
    Target.objects.create(test=chem, business_days=0)
    assert order_deadline(cs, one).due_day == date(2024, 12, 30)
    WorkingWeek.objects.create(mask=1 << 5)  # Saturdays only, including the receipt day
    assert order_deadline(cs, one).due_day == date(2024, 12, 28)
    Holiday.objects.create(day=date(2024, 12, 28), name="Closure")
    assert order_deadline(cs, one).due_day == date(2025, 1, 4)


def test_long_target_with_a_one_day_week_and_holidays_in_different_weeks(cs, order_at, chem):
    receipt = date(2024, 1, 1)  # Monday
    (one,) = order_at("2024-01-01T18:00:00+00:00", chem)
    WorkingWeek.objects.create(mask=1)
    Target.objects.create(test=chem, business_days=32767)
    expected = receipt + timedelta(weeks=32767)
    Holiday.objects.create(day=receipt + timedelta(weeks=3), name="Early closure")
    Holiday.objects.create(day=expected + timedelta(weeks=1), name="Later closure")
    Holiday.objects.create(day=receipt + timedelta(days=1), name="Closed weekday")
    assert order_deadline(cs, one).due_day == expected + timedelta(weeks=2)


def test_no_target_sections_and_cancelled_work(cs, order_at, chem, titre, clinpath, serology):
    a, b = order_at("2024-12-23T18:00:00+00:00", chem, titre)
    c, d = order_at("2024-12-24T18:00:00+00:00", chem, titre)
    cancel(cs, a)
    cancel_accession(actor=cs, accession_id=c.accession_id, expected_revision=1, reason="Duplicate")
    assert [row.pk for row in scheduled_orders(cs, deadline="unscheduled")] == [b.pk]
    assert not scheduled_orders(cs, section=clinpath).exists()
    assert not scheduled_orders(cs, deadline="overdue").exists()
    assert not scheduled_orders(cs, deadline="today").exists()
    assert order_deadline(cs, b).due_day is None
    assert all(order_deadline(cs, row) is None for row in (a, c, d))
    serology.is_active = False
    serology.save(update_fields=["is_active"])
    assert {section.pk for section in section_deadlines(cs)["sections"]} == {
        clinpath.pk,
        serology.pk,
    }
    counts = monthly_counts(cs, date(2024, 12, 1))
    assert [(row["test_code"], row["no_target"], row["total"]) for row in counts] == [
        (titre.code, 1, 1)
    ]


@pytest.mark.usefixtures("without_review_rules")
def test_report_groups_revisions_by_code_and_compares_local_completion_day(
    cs, sup, order_at, chem, settings, monkeypatch
):
    settings.TIME_ZONE = "America/Los_Angeles"
    with connection.cursor() as cursor:
        cursor.execute("select statement_timestamp()")
        db_now = cursor.fetchone()[0]
    # Keep the fixture away from midnight even if the database clock crosses a UTC day.
    if db_now.astimezone(laboratory_zone()).hour in (0, 23):
        settings.TIME_ZONE = "Asia/Tokyo"
    monkeypatch.setattr(timezone, "now", lambda: db_now)
    local_day = laboratory_date(db_now)

    receipt = datetime.combine(local_day, datetime.min.time(), tzinfo=laboratory_zone())
    (first,) = order_at(receipt.isoformat(), chem)
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="New label",
        name="New chemistry label",
        turnaround="Same day",
    )
    (second,) = order_at(receipt.isoformat(), chem)
    # The catalog's text target does not schedule work or make a deadline.
    assert order_deadline(cs, first).target_days is None
    Target.objects.create(test=chem, business_days=0, is_demo=True)
    WorkingWeek.objects.create(mask=127)
    OrderedTest.objects.filter(pk=first.pk).update(status=OrderStatus.COMPLETE)
    OrderedTest.objects.filter(pk=second.pk).update(status=OrderStatus.REVIEWED)
    (row,) = monthly_counts(cs, local_day)
    assert row == dict(
        test_code=chem.code,
        is_demo_target=True,
        uses_demo_calendar=False,
        total=2,
        open_count=0,
        on_time=2,
        late=0,
        no_target=0,
        unknown_completion=0,
    )
    assert not scheduled_orders(cs).exists()
    assert order_deadline(cs, first).test_name != order_deadline(cs, second).test_name


def test_completed_after_due_day_is_late_and_counts_follow_current_target(cs, order_at, chem):
    (first,) = order_at("2024-12-23T18:00:00+00:00", chem)
    target = Target.objects.create(test=chem, business_days=1)
    OrderedTest.objects.filter(pk=first.pk).update(status=OrderStatus.COMPLETE)
    month = date(2024, 12, 1)
    assert monthly_counts(cs, month)[0]["late"] == 1
    target.business_days = 32767
    target.save(update_fields=["business_days"])
    assert monthly_counts(cs, month)[0]["on_time"] == 1


def test_reader_roles_and_direct_denials(make_user, clinic):
    for role in (
        "admin",
        "supervisor",
        "technologist",
        "pathologist",
        "client_services",
        "billing",
    ):
        actor = make_user("reader-" + role, role)
        assert list(scheduled_orders(actor)) == monthly_counts(actor, date(2024, 1, 1)) == []
    for refused in (
        make_user("portal", "admin", client=clinic),
        make_user("no-role"),
        AnonymousUser(),
    ):
        for read, args in (
            (scheduled_orders, ()),
            (order_deadline, (1,)),
            (monthly_counts, (date(2024, 1, 1),)),
            (section_deadlines, ()),
        ):
            with pytest.raises(PermissionDenied):
                read(refused, *args)


def test_dashboard_totals_and_section_links_match_worklists(
    client, cs, order_at, chem, titre, clinpath, monkeypatch
):
    a, b = order_at("2024-12-23T18:00:00+00:00", chem, titre)
    Target.objects.create(test=chem, business_days=1, is_demo=True)
    Target.objects.create(test=titre, business_days=2)
    monkeypatch.setattr(timezone, "now", lambda: datetime(2024, 12, 25, 16, tzinfo=UTC))
    client.force_login(cs)
    response = client.get(reverse("dashboard"))
    summary = response.context["turnaround"]
    assert (summary["overdue"], summary["due_today"]) == (1, 1)
    assert b"Some open orders use demonstration targets" in response.content
    # Ruled (Q1): the panel stays on every staff role's dashboard, with its own counts, until a
    # role's own item moves it; a figure group of zeros says so beside it.
    assert b"Turnaround by section" in response.content
    for query, expected in (
        (f"section={clinpath.pk}&deadline=overdue", [a.pk]),
        ("deadline=today", [b.pk]),
    ):
        url = reverse("turnaround:worklist") + "?" + query
        assert url.replace("&", "&amp;").encode() in response.content
        page = client.get(url)
        assert [row.pk for row in page.context["page_obj"]] == expected


def test_worklist_month_and_dashboard_keep_a_fixed_query_budget(cs, add, chem):
    def read():
        with CaptureQueriesContext(connection) as captured:
            rows = list(scheduled_orders(cs))
            for row in rows:
                assert row.due_day and row.test_name and row.specimen.code and row.test.section.name
            assert monthly_counts(cs, laboratory_date(rows[0].accession.received_at))[0][
                "total"
            ] == len(rows)
            assert section_deadlines(cs)["sections"]
        return len(captured)

    Target.objects.create(test=chem, business_days=1)
    place(cs, add(decision="accepted"), chem)
    few = read()
    for _ in range(26):
        place(cs, add(decision="accepted"), chem)
    assert read() == few <= 7
