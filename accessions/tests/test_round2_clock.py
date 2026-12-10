"""Accession clock review around New Year, repeated local times, and demo reset."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connections
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, Subject
from accessions.services import (
    COLLECTED_AFTER_RECEIPT,
    NO_CHANGE,
    RECEIVED_IN_FUTURE,
    correct_accession,
)
from core import demo
from core.models import AuditEvent, Lab

from .test_views import correct_data, receive_data, receive_url

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")


def utc(year, month, day, hour, minute=0, second=0, microsecond=0):
    return dt.datetime(year, month, day, hour, minute, second, microsecond, dt.UTC)


@pytest.mark.django_db(transaction=True)
def test_worker_uses_laboratory_calendar_at_new_year(settings, monkeypatch, receive, rex):
    settings.TIME_ZONE = "America/Los_Angeles"
    boundary = utc(2025, 1, 1, 8)
    previous = boundary - dt.timedelta(microseconds=1)
    monkeypatch.setattr(timezone, "now", lambda: boundary)

    def worker():
        try:
            with timezone.override("Pacific/Kiritimati"):
                old = receive(
                    animals=[rex.pk], received_at=previous, collected_on=dt.date(2024, 12, 31)
                )
                with pytest.raises(ValidationError) as after_receipt:
                    receive(
                        animals=[rex.pk], received_at=previous, collected_on=dt.date(2025, 1, 1)
                    )
                assert after_receipt.value.message_dict == {
                    "collected_on": [COLLECTED_AFTER_RECEIPT]
                }
                new = receive(
                    animals=[rex.pk], received_at=boundary, collected_on=dt.date(2025, 1, 1)
                )
                with pytest.raises(ValidationError) as after_now:
                    receive(
                        animals=[rex.pk],
                        received_at=boundary + dt.timedelta(microseconds=1),
                        collected_on=dt.date(2025, 1, 1),
                    )
                assert after_now.value.message_dict == {"received_at": [RECEIVED_IN_FUTURE]}
                return old.number, new.number
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(worker).result(timeout=10) == ("24-000001", "25-000001")
    assert Accession.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_list_filters_on_laboratory_receipt_day_in_a_worker(client, cs, receive, rex, settings):
    settings.TIME_ZONE = "America/Los_Angeles"
    boundary = utc(2025, 1, 1, 8)
    old = receive(
        animals=[rex.pk],
        received_at=boundary - dt.timedelta(microseconds=1),
        collected_on=dt.date(2024, 12, 31),
    )
    receive(animals=[rex.pk], received_at=boundary, collected_on=dt.date(2025, 1, 1))
    client.force_login(cs)
    url = reverse("accessions:list")
    filters = {"received_from": "2024-12-31", "received_to": "2024-12-31"}

    def filtered_keys():
        response = client.get(url, filters)
        assert response.status_code == 200
        return [record.pk for record in response.context["page_obj"]]

    def worker():
        try:
            with timezone.override("UTC"):
                return filtered_keys()
        finally:
            connections.close_all()

    assert filtered_keys() == [old.pk]
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(worker).result(timeout=10) == [old.pk]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("zone", "moment"),
    [
        ("Pacific/Kiritimati", utc(2026, 12, 31, 10, 1)),
        ("Pacific/Pago_Pago", utc(2027, 1, 1, 10, 59)),
    ],
    ids=["utc-plus-14-at-0001", "utc-minus-11-at-2359"],
)
@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_demo_seed_and_reset_at_extreme_laboratory_hours(settings, monkeypatch, zone, moment):
    settings.TIME_ZONE = zone
    monkeypatch.setattr(timezone, "now", lambda: moment)
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    call_command("seed_demo", verbosity=0)

    def records():
        return list(
            Accession.objects.order_by("number").values_list(
                "number", "year", "received_at", "collected_on", "status"
            )
        )

    before = records()
    assert len(before) == 6 and Subject.objects.count() == 7
    assert demo.is_sealed(Lab.objects.get())
    lab_zone = ZoneInfo(zone)
    assert all(
        collected <= received.astimezone(lab_zone).date()
        and received <= moment
        and year == received.astimezone(lab_zone).year
        for _, year, received, collected, _ in before
    )
    call_command("reset_demo", interactive=False, verbosity=0)
    assert records() == before and Subject.objects.count() == 7
    assert demo.is_sealed(Lab.objects.get())


@pytest.mark.django_db
@pytest.mark.parametrize("hour", [5, 6], ids=["first-0130", "second-0130"])
def test_receipt_accepts_its_preselected_time_in_the_repeated_hour(
    client, cs, clinic, rex, settings, monkeypatch, hour
):
    settings.TIME_ZONE = "America/New_York"
    client.force_login(cs)
    moment = utc(2026, 11, 1, hour, 30, 42)
    monkeypatch.setattr(timezone, "now", lambda: moment)
    url = receive_url(clinic)
    form = client.get(url)
    assert b'value="2026-11-01T01:30"' in form.content
    response = client.post(url, receive_data(cs, clinic, moment, animals=[rex.pk]))
    assert response.status_code == 302, response.context["form"].errors.as_data()
    assert Accession.objects.get().received_at == moment.replace(second=0)


@pytest.mark.django_db
def test_unchanged_repeated_hour_preserves_exact_receipt_in_correction(
    client, cs, rex, receive, settings
):
    settings.TIME_ZONE = "Australia/Lord_Howe"
    moment = utc(2025, 4, 5, 15, 15, 47, 987654)
    record = receive(animals=[rex.pk], collected_on=dt.date(2025, 4, 6), received_at=moment)
    client.force_login(cs)
    url = reverse("accessions:correct", args=[record.pk])
    assert b'value="2025-04-06T01:45"' in client.get(url).content
    response = client.post(url, correct_data(record, client_reference="Checked the paper form"))
    assert response.status_code == 302, response.context["form"].errors.as_data()
    record.refresh_from_db()
    assert record.received_at == moment
    assert record.client_reference == "Checked the paper form"
    with pytest.raises(ValidationError, match=NO_CHANGE):
        correct_accession(
            actor=cs,
            accession_id=record.pk,
            expected_revision=2,
            reason="Same instant",
            received_at=moment.astimezone(ZoneInfo("Australia/Lord_Howe")),
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("zone", "first", "second"),
    [
        ("America/New_York", utc(2025, 11, 2, 5, 30), utc(2025, 11, 2, 6, 30)),
        (
            "America/New_York",
            utc(2025, 6, 15, 13, 5, 1, 987654),
            utc(2025, 6, 15, 13, 5, 2, 987655),
        ),
        ("Europe/Moscow", utc(2014, 10, 25, 21, 30), utc(2014, 10, 25, 22, 30)),
    ],
    ids=[
        "same-clock-minute-on-each-side-of-fall-back",
        "seconds-differ-in-the-same-minute",
        "different-offsets-with-the-same-abbreviation",
    ],
)
def test_history_distinguishes_corrected_instants_and_keeps_exact_audit_values(
    client, cs, cow, farm, receive, settings, zone, first, second
):
    settings.TIME_ZONE = zone
    record = receive(
        submitter=farm,
        animals=[cow.pk],
        collected_on=first.astimezone(ZoneInfo(zone)).date(),
        received_at=first,
    )
    correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=1,
        received_at=second,
        reason="Checked the receiving desk clock",
    )
    received = AuditEvent.objects.get(action="accession.received")
    corrected = AuditEvent.objects.get(action="accession.corrected")
    assert dt.datetime.fromisoformat(received.after["received_at"]) == first
    assert dt.datetime.fromisoformat(corrected.before["received_at"]) == first
    assert dt.datetime.fromisoformat(corrected.after["received_at"]) == second

    client.force_login(cs)
    detail = client.get(reverse("accessions:detail", args=[record.pk]))
    ((label, before, after),) = detail.context["history"][-1]["changes"]
    assert label == "Received"
    assert before != after


@pytest.mark.django_db
def test_candidate_future_day_check_during_first_hour_of_summer_day(
    settings, monkeypatch, receive, rex
):
    from . import test_review_fixes

    now = utc(2026, 7, 4, 7, 30)
    monkeypatch.setattr(timezone, "now", lambda: now)
    test_review_fixes.test_a_collection_day_not_yet_come_in_the_laboratory_is_refused_in_a_far_ahead_worker(
        settings, receive, rex
    )
