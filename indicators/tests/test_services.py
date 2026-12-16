"""The moment a whole month closes, its immutable evidence and the permitted recount."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.utils import timezone

from accessions.days import day_start
from accounts.models import User
from core.models import AuditEvent
from indicators import services
from indicators.models import Member, MonthlyRevision
from indicators.months import following
from jobs import runner
from jobs.actor import system_account_id
from jobs.models import JobOutcome
from reports.tests.conftest import finish
from turnaround.services import save_target

pytestmark = pytest.mark.django_db

WHY = "Example lab corrected a holiday."


def again(actor, count, reason=WHY):
    return services.recount(
        actor=actor, month=count.month, expected_revision=count.number, reason=reason
    )


@pytest.mark.parametrize("zone", ["Pacific/Pago_Pago", "Pacific/Kiritimati", "America/New_York"])
def test_laboratory_midnight_late_catch_up_idempotence_and_no_lost_month(settings, zone):
    settings.TIME_ZONE = zone
    first = date(2028, 3, 1)
    midnight = day_start(first)
    with timezone.override("Asia/Kathmandu"):
        before = midnight - timedelta(microseconds=1)
        (result,) = runner.run(only=["close_indicators"], now=before)
        assert result.outcome == JobOutcome.SUCCEEDED
        assert result.counts["closed"] == 12
        assert MonthlyRevision.objects.first().month == date(2028, 1, 1)
        assert services.close_months(now=midnight)["closed"] == 1
        feb = MonthlyRevision.objects.first()
        assert feb.month == date(2028, 2, 1) and feb.kind == "Month close"
        assert feb.zone == zone and feb.actor_id == system_account_id()
        assert feb.totals["released"] == 0
        assert services.close_months(now=midnight)["closed"] == 0
        late = day_start(date(2029, 6, 4))
        assert services.close_months(now=late)["closed"] == 15
        assert MonthlyRevision.objects.get(month=first).kind == "Catch-up"
        assert MonthlyRevision.objects.count() == 28
        assert AuditEvent.objects.filter(action="indicators.closed").count() == 28


def test_job_skips_contended_month(monkeypatch, period):
    real = services._lock

    def busy(first, *, wait):
        return False if first == period else real(first, wait=wait)

    now = day_start(following(period))
    with monkeypatch.context() as patch:
        patch.setattr(services, "_lock", busy)
        assert services.close_months(now=now) == {"busy": 1, "closed": 11, "already_closed": 0}
    assert not MonthlyRevision.objects.filter(month=period).exists()
    assert services.close_months(now=now)["closed"] == 1
    assert MonthlyRevision.objects.filter(month=period).count() == 1


def test_reason_staleness_and_immutable_counts(counted, sup, second):
    assert counted.totals["on-time"] == counted.totals["finished"] == 1
    original = list(counted.members.order_by("id").values())
    for reason in (None, "  ", "\u00a0\u2003", "A\x00"):
        with pytest.raises(ValidationError):
            again(sup, counted, reason)
    save_target(
        actor=sup,
        test_code=second.test.code,
        business_days=None,
        expected_revision=1,
        reason="Withdrawn example target",
    )
    assert services.close_months(now=timezone.now())["closed"] == 0
    next_count = again(sup, counted, f"   {WHY} ")
    assert next_count.number == 2 and next_count.reason == WHY and next_count.actor == sup
    assert next_count.totals["finished"] == next_count.totals["on-time"] == 0
    assert not next_count.members.filter(family="turnaround").exists()
    counted.refresh_from_db()
    assert counted.totals["on-time"] == 1
    assert list(counted.members.order_by("id").values()) == original
    event = AuditEvent.objects.get(action="indicators.recounted")
    assert (event.object_id, event.reason, event.actor) == (str(next_count.pk), WHY, sup)
    assert event.before["revision"] == counted.pk
    with pytest.raises(ValidationError, match="latest figures"):
        again(sup, counted)
    assert MonthlyRevision.objects.filter(month=counted.month).count() == 2


def test_close_counts_open_orders_by_due_day_and_a_recount_adds_them_once_finished(
    period, order, second, tech, releaser, sup, monkeypatch
):
    save_target(actor=sup, test_code=order.test.code, business_days=1, expected_revision=0)
    save_target(actor=sup, test_code=second.test.code, business_days=100, expected_revision=0)
    instant = day_start(following(period)) + timedelta(minutes=3)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    assert services.close_months(now=instant)["closed"] == 12
    closed = MonthlyRevision.objects.get(month=period)
    assert closed.counted_on == following(period)
    figures = {key: closed.totals[key] for key in ("counted", "overdue", "not-yet-due")}
    assert figures == {"counted": 1, "overdue": 1, "not-yet-due": 1}
    assert closed.totals["on-time"] == closed.totals["finished"] == 0
    saved = set(closed.members.filter(family="turnaround").values_list("record_id", "outcome"))
    assert saved == {(order.pk, "overdue"), (second.pk, "not-yet-due")}
    finish(second, tech, releaser)
    recounted = again(sup, closed)
    figures = {key: recounted.totals[key] for key in ("counted", "finished", "on-time", "overdue")}
    assert figures == {"counted": 2, "finished": 1, "on-time": 1, "overdue": 1}
    assert recounted.totals["not-yet-due"] == 0
    rows = set(recounted.members.filter(family="turnaround").values_list("record_id", "outcome"))
    assert rows == {(order.pk, "overdue"), (second.pk, "on-time")}
    closed.refresh_from_db()
    assert closed.totals["not-yet-due"] == 1
    assert (
        set(closed.members.filter(family="turnaround").values_list("record_id", "outcome")) == saved
    )


def test_cannot_change_delete_or_add_to_closed_evidence(counted):
    for rows, field in (
        (MonthlyRevision.objects.filter(pk=counted.pk), "totals"),
        (Member.objects.filter(revision=counted), "evidence"),
    ):
        with pytest.raises(IntegrityError, match="cannot be changed"), transaction.atomic():
            rows.update(**{field: {}})
        with pytest.raises(IntegrityError, match="cannot be changed"), transaction.atomic():
            rows._raw_delete(rows.db)
    member = counted.members.first()
    member.pk = None
    member.record_id += 1000
    with pytest.raises(IntegrityError, match="only be added"), transaction.atomic():
        member.save(force_insert=True)
    with pytest.raises(IntegrityError, match="sequence"), transaction.atomic():
        MonthlyRevision.objects.create(
            month=counted.month,
            number=3,
            actor=counted.actor,
            reason=WHY,
            counted_at=timezone.now(),
            zone=counted.zone,
            totals={},
        )


@pytest.mark.django_db(transaction=True)
def test_a_missing_event_aborts_the_whole_count(sup):
    with pytest.raises(IntegrityError, match="requires its audit"), transaction.atomic():
        MonthlyRevision.objects.create(
            month=date(2025, 1, 1),
            number=1,
            actor=sup,
            counted_at=day_start(date(2025, 2, 1)),
            zone="UTC",
            totals={},
        )
    assert not MonthlyRevision.objects.exists()


def test_audit_rollback_on_recount_and_first_close(counted, sup, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("Synthetic event failure")

    before = (MonthlyRevision.objects.count(), Member.objects.count())
    monkeypatch.setattr(services, "record_event", fail)
    with pytest.raises(RuntimeError):
        again(sup, counted)
    with pytest.raises(RuntimeError):
        services.close_months(now=day_start(following(following(counted.month))))
    assert (MonthlyRevision.objects.count(), Member.objects.count()) == before


def test_stale_account_and_authority_checked_after_scan(counted, sup, monkeypatch):
    read = services.capture

    def deactivate(*args):
        captured = read(*args)
        User.objects.filter(pk=sup.pk).update(is_active=False)
        return captured

    monkeypatch.setattr(services, "capture", deactivate)
    with pytest.raises(PermissionDenied):
        again(sup, counted)
    assert MonthlyRevision.objects.filter(month=counted.month).count() == 1
    assert not AuditEvent.objects.filter(action="indicators.recounted").exists()
    sup.groups.clear()
    with pytest.raises(PermissionDenied):
        again(sup, counted)


@pytest.mark.django_db(transaction=True)
def test_concurrent_recounts_accept_exactly_one_form(counted, sup):
    ready = Barrier(2, timeout=15)

    def try_again():
        try:
            ready.wait()
            return again(sup, counted).number
        except ValidationError as exc:
            assert exc.messages == [services.STALE]
            return 0
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        attempts = [workers.submit(try_again) for _ in range(2)]
        assert sorted(f.result(timeout=20) for f in attempts) == [0, 2]
    assert AuditEvent.objects.filter(action="indicators.recounted").count() == 1


@pytest.mark.django_db(transaction=True)
def test_recount_rejects_an_old_transaction_snapshot(sup):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(ValidationError, match="READ COMMITTED"):
            services.recount(actor=sup, month=date(2025, 1, 1), expected_revision=1, reason=WHY)


@pytest.mark.django_db(transaction=True)
def test_scheduler_leaves_a_real_month_lock_for_the_next_run(period):
    instant = day_start(following(period))

    def try_close():
        try:
            return services.close_months(now=instant)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as worker:
        with transaction.atomic():
            assert services._lock(period, wait=True)
            totals = worker.submit(try_close).result(timeout=15)
            assert totals == {"closed": 11, "busy": 1, "already_closed": 0}
            assert not MonthlyRevision.objects.filter(month=period).exists()
        assert worker.submit(try_close).result(timeout=15)["closed"] == 1
    assert MonthlyRevision.objects.filter(month=period).count() == 1
    assert AuditEvent.objects.filter(action="indicators.closed").count() == 12
