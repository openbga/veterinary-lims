from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accessions.days import day_start
from core.models import AuditEvent
from retention import services
from retention.models import AppliedClass, Event, Kind, RetentionClass, Schedule
from retention.tests.conftest import confirm, event, facts, policy


def test_dated_references_and_reasoned_corrections_keep_prior_entries(
    sup, tech, specimen, scheduled, monkeypatch
):
    first = timezone.now()
    now = first + timedelta(hours=4)
    monkeypatch.setattr(timezone, "now", lambda: now)
    old = facts(specimen).claim(Kind.LOCATION)
    initial = event(tech, specimen, Kind.LOCATION, location="A-7", occurred_at=first)
    with pytest.raises(ValidationError, match="changed"):
        event(tech, specimen, Kind.LOCATION, claim=old, location="A-8", occurred_at=first)
    latest = event(tech, specimen, Kind.LOCATION, location="B-8", occurred_at=now)
    with pytest.raises(PermissionDenied):
        event(tech, specimen, Kind.CORRECTION, reason="Correction", location="A-9", occurred_at=now)
    with pytest.raises(ValidationError):
        event(sup, specimen, Kind.CORRECTION, reason="  ", location="A-9", occurred_at=now)
    with pytest.raises(ValidationError):
        event(
            sup,
            specimen,
            Kind.CORRECTION,
            reason="Correction",
            location="A-9",
            occurred_at=first - timedelta(minutes=1),
        )
    corrected = event(
        sup,
        specimen,
        Kind.CORRECTION,
        reason="Transposed reference",
        location="B-9",
        occurred_at=now,
    )
    assert corrected.corrects == latest
    assert corrected.recorded_by == sup
    assert facts(specimen).specimen.location_ref == "B-9"
    assert Event.objects.get(pk=initial.pk).location == "A-7"
    assert Event.objects.get(pk=latest.pk).location == "B-8"
    assert not AuditEvent.objects.filter(
        action__startswith="retention.", after__icontains="B-9"
    ).exists()


def test_disposal_dates_and_withdrawal_are_independent_of_entry_time(
    scheduled, tech, sup, specimen, monkeypatch
):
    due = day_start(scheduled.due_on)
    with pytest.raises(ValidationError, match="first due day"):
        event(tech, specimen, Kind.DISPOSAL, occurred_at=timezone.now())
    now = due + timedelta(days=2)
    monkeypatch.setattr(timezone, "now", lambda: now)
    for instant in (
        due - timedelta(seconds=1),
        now + timedelta(seconds=1),
        None,
        due.replace(tzinfo=None),
    ):
        with pytest.raises(ValidationError):
            event(tech, specimen, Kind.DISPOSAL, occurred_at=instant)
    saved = event(tech, specimen, Kind.DISPOSAL, occurred_at=due)
    assert saved.occurred_at == due
    assert saved.schedule == scheduled
    assert saved.recorded_at == now and saved.recorded_by == tech
    assert facts(specimen).specimen.due_day is None
    for kind in (Kind.DISPOSAL, Kind.LOCATION):
        with pytest.raises(ValidationError, match="already been recorded"):
            event(tech, specimen, kind, occurred_at=now)
    with pytest.raises(PermissionDenied):
        event(tech, specimen, Kind.WITHDRAWAL, reason="Incorrect row")
    with pytest.raises(ValidationError):
        event(sup, specimen, Kind.WITHDRAWAL)
    withdrawal = event(sup, specimen, Kind.WITHDRAWAL, reason="Incorrect row")
    assert withdrawal.corrects == saved
    assert facts(specimen).specimen.due_day == scheduled.due_on
    event(tech, specimen, Kind.LOCATION, location="Q-7", occurred_at=now)
    with pytest.raises(ValidationError, match="predates"):
        event(tech, specimen, Kind.DISPOSAL, occurred_at=due)
    replacement = event(tech, specimen, Kind.DISPOSAL, occurred_at=now)
    assert replacement.pk != saved.pk
    assert Event.objects.filter(kind=Kind.DISPOSAL).count() == 2
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_no_entry_on_cancelled_accession(sup, specimen, accession):
    from accessions.services import cancel_accession

    cancel_accession(
        actor=sup,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Duplicate",
    )
    with pytest.raises(ValidationError, match="cancelled"):
        event(sup, specimen, Kind.LOCATION, location="Reference", occurred_at=timezone.now())


def test_audit_error_rolls_back_every_change(sup, tech, first, specimen, final, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("Audit unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(services, "record_event", fail)
        with pytest.raises(RuntimeError):
            policy(sup, first.test)
    assert not RetentionClass.objects.exists()
    policy(sup, first.test)
    with monkeypatch.context() as patch:
        patch.setattr(services, "record_event", fail)
        with pytest.raises(RuntimeError):
            confirm(sup, specimen)
        with pytest.raises(RuntimeError):
            event(tech, specimen, Kind.LOCATION, location="A-7", occurred_at=timezone.now())
    assert not Schedule.objects.exists()
    assert not AppliedClass.objects.exists()
    assert not Event.objects.exists()


def test_database_keeps_history_and_the_complete_copy(scheduled, tech, specimen):
    event(tech, specimen, Kind.LOCATION, location="A-7", occurred_at=timezone.now())
    for model in (Schedule, AppliedClass, RetentionClass, Event):
        item = model.objects.get()
        with pytest.raises(IntegrityError, match="append-only"), transaction.atomic():
            model.objects.filter(pk=item.pk).update(id=item.pk)
        with pytest.raises(IntegrityError, match="append-only"), transaction.atomic():
            model.objects.filter(pk=item.pk)._raw_delete("default")
    with pytest.raises(IntegrityError, match="every reported order"), transaction.atomic():
        scheduled.pk = None
        scheduled.save(force_insert=True)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert Schedule.objects.count() == 1


def test_stale_or_revoked_role_cannot_save(sup, first, specimen, final):
    policy(sup, first.test)
    claim = facts(specimen).claim("review")
    type(sup).objects.get(pk=sup.pk).groups.clear()
    with pytest.raises(PermissionDenied):
        confirm(sup, specimen, claim=claim)
    assert not Schedule.objects.exists()


def test_event_time_requires_a_local_clock_and_preserves_unedited_seconds(settings):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from retention.forms import EventForm

    settings.TIME_ZONE = "America/New_York"
    key = "occurred_at"
    data = {"location": "Q-9", "claim": "example", "reason": "Revised reference"}
    stored = datetime(2025, 4, 2, 2, 33, 23, 291, tzinfo=ZoneInfo(settings.TIME_ZONE))
    with timezone.override("Asia/Tokyo"):
        for value in (
            "2025-04-02",
            "2025-04-02T02:33Z",
            "2025-04-02T02:33+03:00",
            "2025-03-09T02:33",
            "2025-11-02T01:30",
        ):
            form = EventForm({**data, key: value}, kind=Kind.CORRECTION)
            assert not form.is_valid() and key in form.errors
        initial = {key: stored}
        form = EventForm({**data, key: "2025-04-02T02:33"}, initial=initial, kind=Kind.CORRECTION)
        assert form.is_valid()
        assert form.cleaned_data[key] == stored
        form = EventForm({**data, key: "2025-04-02T02:34"}, initial=initial, kind=Kind.CORRECTION)
        assert form.is_valid()
        assert form.cleaned_data[key] == stored.replace(minute=34, second=0, microsecond=0)


def test_service_rejects_invalid_clock_times(tech, specimen):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    clock = datetime(2026, 3, 8, 2, 35, tzinfo=ZoneInfo("America/New_York"))
    for invalid in (
        clock,
        clock.replace(tzinfo=None),
        clock.date(),
        "2026-03-08T02:35",
    ):
        with pytest.raises(ValidationError, match="local"):
            event(tech, specimen, Kind.LOCATION, location="Example", occurred_at=invalid)
    assert not Event.objects.exists()


def test_direct_event_cannot_use_a_superseded_class_or_review(first, final, specimen, sup, tech):
    policy(sup, first.test, days=2, positive_days=6)
    original = confirm(sup, specimen, {first.pk: False})

    def rejected(review):
        actual = day_start(review.due_on)
        with pytest.raises(IntegrityError, match="history"), transaction.atomic():
            Event.objects.create(
                specimen=specimen,
                kind=Kind.DISPOSAL,
                schedule=review,
                occurred_at=actual,
                recorded_at=actual,
                recorded_by=tech,
            )

    corrected = confirm(sup, specimen, {first.pk: True})
    rejected(original)
    policy(sup, first.test, days=7)
    rejected(corrected)
    assert not Event.objects.exists()


def test_later_release_flags_recorded_outcome_and_requires_fresh_review(
    scheduled, tech, sup, specimen, accession, example_test, releaser, monkeypatch
):
    from accessions.tests.order_fixtures import place
    from reports.tests.conftest import finish, release
    from retention.selectors import filter_state, specimens

    second = example_test("SECOND")  # Approve before moving the clock to the disposal day.
    due = day_start(scheduled.due_on)
    now = due + timedelta(hours=3)
    monkeypatch.setattr(timezone, "now", lambda: now)
    saved = event(tech, specimen, Kind.DISPOSAL, occurred_at=due)

    def listed(state):
        return filter_state(specimens(), state, scheduled.due_on).filter(pk=specimen.pk).exists()

    def flagged():
        # Review disposal entry: the outcome stays under Disposal recorded, not Needs review,
        # because no review is possible until the entry is withdrawn.
        row = specimens().get(pk=specimen.pk)
        return row.same_facts is False and row.refusal == "recorded"

    assert listed("recorded") and not listed("review") and not flagged()
    new = place(tech, specimen, second)[0]
    assert listed("recorded") and not listed("review") and not listed("due") and flagged()
    finish(new, tech, releaser, {"RESULT": "Example"})
    latest = release(releaser, accession).version
    assert listed("recorded") and not listed("review") and not listed("due") and flagged()
    policy(sup, new.test, days=6)
    with pytest.raises(ValidationError, match="already been recorded"):
        confirm(sup, specimen)
    assert event(sup, specimen, Kind.WITHDRAWAL, reason="Wrong record").corrects == saved
    assert not listed("recorded") and listed("review") and not listed("due")
    replacement = confirm(sup, specimen)
    assert replacement.report == latest
    assert listed("scheduled") and not listed("review")
    assert Event.objects.get(pk=saved.pk).schedule == scheduled
