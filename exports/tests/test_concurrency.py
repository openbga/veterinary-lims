"""Competing configuration, account changes, handoffs and resends."""

from datetime import timedelta
from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accessions.tests.test_order_concurrency import race
from core.models import AuditEvent
from exports import outbox
from exports.models import Dispatch, Export, Handoff, Target
from exports.services import create_target
from jobs.actor import system_account_id
from reports.tests.conftest import release

from .test_dispatch import _edit, _resend

pytestmark = pytest.mark.django_db(transaction=True)


def test_administrator_role_removal_while_resending(queued, administrator):
    assert outbox.attempt(queued.pk) == "handed_off"
    _, denied = race(administrator.groups.clear, partial(_resend, queued, administrator))
    assert isinstance(denied, PermissionDenied)
    assert Dispatch.objects.count() == 1


def test_concurrent_resends_create_only_one_successor(queued, administrator):
    assert outbox.attempt(queued.pk) == "handed_off"
    work = partial(_resend, queued, administrator)
    first, denied = race(work, work)
    assert first.previous_id == queued.pk and isinstance(denied, ValidationError)
    assert Dispatch.objects.count() == 2


def test_release_waits_for_first_target_and_locks_its_revision(
    administrator, reviewed_order, releaser, accession
):
    target, done = race(
        partial(create_target, actor=administrator, code="NEW", system="Synthetic", enabled=True),
        partial(release, releaser, accession),
    )
    assert Export.objects.get(version=done.version).target == target
    assert Handoff.objects.count() == 0


def test_concurrent_revisions_keep_only_the_first(enabled, administrator):
    change = partial(_edit, enabled, administrator)
    first, denied = race(change, change)
    assert first.revision == 2 and isinstance(denied, ValidationError)
    assert Target.objects.count() == 2


def test_worker_skips_locked_dispatch_and_defers_busy_source(queued, accession):
    other = connections.create_connection("default")
    other.set_autocommit(False)
    try:
        with other.cursor() as cursor:
            cursor.execute("SELECT id FROM exports_dispatch WHERE id = %s FOR UPDATE", [queued.pk])
            assert outbox.attempt(queued.pk) == "skipped"
            other.rollback()
            cursor.execute(
                "SELECT id FROM accessions_accession WHERE id = %s FOR UPDATE", [accession.pk]
            )
            now = timezone.now() + timedelta(minutes=1)
            assert outbox.attempt(queued.pk, now=now) == "busy"
    finally:
        other.close()
    queued.refresh_from_db()
    assert queued.next_attempt_at == now + timedelta(minutes=1)
    assert not queued.attempts and not queued.last_attempt_at
    assert outbox.attempt(queued.pk, now=queued.next_attempt_at) == "handed_off"
    assert Handoff.objects.count() == 1


def test_release_observes_map_after_in_progress_correction(
    administrator, enabled, reviewed_order, releaser, accession
):
    from accessions.days import laboratory_today
    from terminology.services import create_map, update_map

    mapping = create_map(
        actor=administrator,
        local_kind="test",
        local_code="BIOPANEL",
        system=enabled.system,
        code="OLD-9",
        valid_from=laboratory_today(),
    )
    edit = partial(
        update_map,
        actor=administrator,
        map_id=mapping.pk,
        expected_revision=1,
        code="NEW-7",
        reason="Correct synthetic code",
    )
    _, done = race(edit, partial(release, releaser, accession))
    captured = Export.objects.get(version=done.version)
    assert b"NEW-7" in captured.maps and b"OLD-9" not in captured.maps


def test_busy_target_defers_retry_preserving_the_previous_failure(queued, monkeypatch):
    with monkeypatch.context() as temporary:
        temporary.setattr(outbox, "_handoff", lambda *_: 1 / 0)
        assert outbox.attempt(queued.pk) == "retrying"
    queued.refresh_from_db()
    previous = queued.last_attempt_at
    due = queued.next_attempt_at
    writer = connections.create_connection("default")
    writer.set_autocommit(False)
    try:
        with writer.cursor() as cursor:
            cursor.execute("LOCK TABLE exports_target IN SHARE ROW EXCLUSIVE MODE")
            counts = outbox.deliver_due(now=due)
            assert counts["busy"] == 1 and not counts["exports_failed"]
    finally:
        writer.close()
    queued.refresh_from_db()
    assert queued.last_attempt_at == previous and queued.attempts == 1
    assert queued.last_error == "ZeroDivisionError"
    assert queued.next_attempt_at == due + timedelta(minutes=1)
    event = AuditEvent.objects.get(action="export.busy")
    assert event.after["last_error"] == event.before["last_error"]
    assert not Handoff.objects.exists()
    assert outbox.attempt(queued.pk, now=queued.next_attempt_at) == "handed_off"


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_worker_refuses_snapshot_isolation_before_reserving_work(queued, isolation):
    before = Dispatch.objects.values().get(), list(AuditEvent.objects.order_by("pk").values())
    assert system_account_id() is None
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        with (
            CaptureQueriesContext(connection) as queries,
            pytest.raises(ValidationError, match="READ COMMITTED"),
        ):
            outbox.attempt(queued.pk)
        assert not any("exports_dispatch" in query["sql"] for query in queries)
    assert system_account_id() is None and not Handoff.objects.exists()
    assert (
        Dispatch.objects.values().get(),
        list(AuditEvent.objects.order_by("pk").values()),
    ) == before
    assert outbox.attempt(queued.pk) == "handed_off"
