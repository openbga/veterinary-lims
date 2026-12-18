"""The only destination is a receipt for a local, checksum-verified file pair."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from core.concurrency import record_token
from core.demo import SEAL_ACTION
from core.models import AuditEvent
from exports import outbox, services
from exports.models import Dispatch, Export, Handoff, State, StopReason, Target
from jobs.actor import system_account_id
from jobs.runner import run
from reports.tests.conftest import finish, release


def _resend(row, admin, **overrides):
    row.refresh_from_db()
    fields = {
        "actor": admin,
        "pk": row.pk,
        "reason": "Second copy for the local archive",
        "shown": services.resend_token(admin, row, row.export.version_id),
    }
    return services.resend(**(fields | overrides))


def _edit(target, admin, **overrides):
    fields = {
        "actor": admin,
        "pk": target.pk,
        "original_state": record_token(target),
        "reason": "Archive paused",
        "enabled": False,
        "system": target.system,
    }
    return services.revise_target(**(fields | overrides))


def test_terminal_retry_audit_and_resend_use_stored_bytes(
    administrator, queued, monkeypatch, caplog
):
    original = queued.export
    create = outbox._handoff
    error_text = "sensitive file or diagnostic"

    def broken(*args):
        create(*args)
        raise RuntimeError(error_text)

    with monkeypatch.context() as temporary:
        temporary.setattr(outbox, "_handoff", broken)
        due = timezone.now() + timedelta(minutes=1)
        for attempt, minutes in enumerate([5, 15, 30, 60, 120, 240, 480, None], start=1):
            outcome = outbox.attempt(queued.pk, now=due)
            queued.refresh_from_db()
            assert queued.attempts == attempt and queued.last_attempt_at == due
            assert queued.last_error == "RuntimeError" and not Handoff.objects.exists()
            if minutes:
                assert outcome == "retrying"
                due += timedelta(minutes=minutes)
                assert queued.status == State.WAITING and queued.next_attempt_at == due
                assert outbox.attempt(queued.pk, now=due - timedelta(seconds=1)) == "skipped"
            else:
                assert outcome == "failed"
                assert queued.status == State.FAILED and queued.next_attempt_at is None
                assert outbox.attempt(queued.pk, now=due + timedelta(days=1)) == "skipped"
    events = AuditEvent.objects.filter(object_type="exports.dispatch")
    assert events.filter(action="export.retrying", actor_id=system_account_id()).count() == 7
    assert events.get(action="export.failed").after["attempts"] == 8
    assert error_text not in str(list(events.values())) + caplog.text
    with pytest.raises(ValidationError, match="reason"):
        _resend(queued, administrator, reason=" \u2003 ")
    resend = _resend(queued, administrator)
    assert resend.previous == queued and resend.attempts == 0 and not resend.last_error
    assert resend.reason == "Second copy for the local archive"
    assert resend.export_id == original.pk
    assert outbox.attempt(resend.pk) == "handed_off"
    assert Handoff.objects.get().dispatch.export.payload == original.payload
    assert events.get(action="export.resent").reason == resend.reason
    queued.refresh_from_db()
    assert queued.status == State.FAILED and queued.attempts == 8
    with pytest.raises(ValidationError, match="already follows"):
        _resend(queued, administrator)


def test_worker_skips_not_due_recovers_and_runs_in_scheduler(queued, monkeypatch):
    with pytest.raises(ValidationError, match="Wait for"):
        _resend(queued, queued.export.target.created_by)
    with monkeypatch.context() as temporary:
        temporary.setattr(outbox, "_handoff", lambda *_: 1 / 0)
        (result,) = run(only=["dispatch_exports"])
        assert result.counts["exports_retrying"] == 1
    queued.refresh_from_db()
    assert outbox.deliver_due()["handed_off"] == 0
    (result,) = run(only=["dispatch_exports"], now=queued.next_attempt_at)
    assert result.counts["handed_off"] == 1
    queued.refresh_from_db()
    assert queued.attempts == 2 and not queued.last_error
    assert queued.receipt.handed_off_by_id == system_account_id()


def test_multiple_targets_stop_after_three_consecutive_failures(
    administrator, reviewed_order, releaser, accession, monkeypatch
):
    for code in ("A", "B", "C", "D"):
        services.create_target(actor=administrator, code=code, system="Example", enabled=True)
    release(releaser, accession)
    monkeypatch.setattr(outbox, "_handoff", lambda *_: 1 / 0)
    counts = outbox.deliver_due()
    assert counts["exports_retrying"] == 3 and counts["exports_left"] == 1
    assert Dispatch.objects.filter(attempts=0).count() == 1


def test_changed_revision_never_receives_the_old_files(
    administrator, enabled, queued, second, tech, releaser, accession
):
    # queued depends on the release. An extra order is completed after that release.
    revised = _edit(enabled, administrator, system="Different codes", enabled=True)
    assert revised.revision == 2
    assert outbox.attempt(queued.pk) == "stopped"
    queued.refresh_from_db()
    assert queued.stopped == StopReason.REVISED and queued.attempts == 0
    assert not Handoff.objects.exists()
    with pytest.raises(ValidationError, match="revision changed"):
        _resend(queued, administrator)
    with pytest.raises(ValidationError, match="record changed"):
        _edit(enabled, administrator)
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    assert Export.objects.get(version=latest).target == revised


def test_corrupt_copy_stops_queued_item(queued, administrator, monkeypatch):
    with monkeypatch.context() as temporary:
        temporary.setattr(services, "digest", lambda data: "0" * 64)
        assert outbox.attempt(queued.pk) == "stopped"
    queued.refresh_from_db()
    assert queued.stopped == StopReason.INTEGRITY
    with pytest.raises(ValidationError, match="verification failed"):
        _resend(queued, administrator)
    assert not Handoff.objects.exists()


def test_demo_suppression_is_rechecked_at_dispatch(queued, administrator):
    AuditEvent.objects.create(
        actor=administrator, object_type="core.lab", object_id="1", action=SEAL_ACTION
    )
    assert outbox.attempt(queued.pk) == "stopped"
    queued.refresh_from_db()
    assert queued.stopped == StopReason.DEMONSTRATION and not Handoff.objects.exists()


def test_disabled_or_reenabled_target_never_gets_a_resend(queued, administrator, enabled):
    assert outbox.attempt(queued.pk) == "handed_off"
    duplicate = _resend(queued, administrator)
    off = _edit(enabled, administrator)
    assert outbox.attempt(duplicate.pk) == "stopped"
    duplicate.refresh_from_db()
    assert duplicate.stopped == StopReason.DISABLED
    _edit(off, administrator, enabled=True, reason="Resume for new releases")
    with pytest.raises(ValidationError):
        _resend(duplicate, administrator)
    assert Handoff.objects.get().dispatch_id == queued.pk


def test_resend_checks_actor_version_and_checksum(
    queued, administrator, second, tech, releaser, accession, make_user, monkeypatch
):
    outbox.attempt(queued.pk)
    queued.refresh_from_db()
    other = make_user("other-admin", "admin")
    with pytest.raises(ValidationError, match="record changed"):
        _resend(queued, administrator, actor=other)
    with pytest.raises(ValidationError, match="verification failed"), monkeypatch.context() as temp:
        temp.setattr(services, "digest", lambda data: "0" * 64)
        _resend(queued, administrator)
    finish(second, tech, releaser)
    latest = release(releaser, accession).version
    with pytest.raises(ValidationError, match="record changed"):
        _resend(queued, administrator)
    duplicate = _resend(
        queued, administrator, shown=services.resend_token(administrator, queued, latest.pk)
    )
    assert outbox.attempt(duplicate.pk) == "handed_off"
    assert duplicate.export_id == queued.export_id and duplicate.export.version_id != latest.pk


@pytest.mark.parametrize("change", ["inactive", "lost role"])
def test_inactive_or_revoked_admin_cannot_save_with_stale_objects(
    queued, enabled, administrator, change
):
    outbox.attempt(queued.pk)
    stale = type(administrator).objects.prefetch_related("groups").get(pk=administrator.pk)
    if change == "inactive":
        administrator.is_active = False
        administrator.save(update_fields=["is_active"])
    else:
        administrator.groups.clear()
    with pytest.raises(PermissionDenied):
        _resend(queued, stale)
    with pytest.raises(PermissionDenied):
        _edit(enabled, stale)
    with pytest.raises(PermissionDenied):
        services.create_target(actor=stale, code="WITHOUT", system="Other")
    assert Dispatch.objects.count() == Target.objects.count() == 1


def test_audit_failure_rolls_back_receipt_status_target_and_resend(
    administrator, enabled, queued, monkeypatch
):
    def broken(**kwargs):
        raise ValueError("Synthetic audit error")

    with monkeypatch.context() as temp:
        temp.setattr(outbox, "record_event", broken)
        with pytest.raises(ValueError, match="Synthetic audit"):
            outbox.attempt(queued.pk)
    queued.refresh_from_db()
    assert not Handoff.objects.exists() and queued.status == State.WAITING and not queued.attempts
    assert outbox.attempt(queued.pk) == "handed_off"
    monkeypatch.setattr(services, "record_event", broken)
    with pytest.raises(ValueError, match="Synthetic audit"):
        _resend(queued, administrator)
    with pytest.raises(ValueError, match="Synthetic audit"):
        _edit(enabled, administrator)
    assert Target.objects.count() == Export.objects.count() == Dispatch.objects.count() == 1


def test_disabling_before_the_first_attempt_stops_original(queued, enabled, administrator):
    _edit(enabled, administrator)
    assert outbox.attempt(queued.pk) == "stopped"
    queued.refresh_from_db()
    assert queued.stopped == StopReason.DISABLED and queued.attempts == 0
    assert AuditEvent.objects.get(action="export.stopped").after["stopped"] == StopReason.DISABLED
    assert not Handoff.objects.exists()


def test_reactivation_cannot_resend_an_existing_receipt(queued, enabled, administrator):
    assert outbox.attempt(queued.pk) == "handed_off"
    original_files = queued.export.payload, queued.export.maps
    off = _edit(enabled, administrator)
    with pytest.raises(ValidationError, match="disabled"):
        _resend(queued, administrator)
    _edit(off, administrator, enabled=True, reason="Only future releases")
    with pytest.raises(ValidationError, match="revision changed"):
        _resend(queued, administrator)
    receipt = Handoff.objects.get()
    assert (receipt.dispatch.export.payload, receipt.dispatch.export.maps) == original_files
    assert Dispatch.objects.count() == 1
