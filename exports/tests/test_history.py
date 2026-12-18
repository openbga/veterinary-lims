"""PostgreSQL rules hold outside the service, including upgrade and rollback."""

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from core.models import AuditEvent
from exports import outbox
from exports.models import Dispatch, Export, Handoff, State, Target
from reports.models import ReportVersion
from reports.tests.conftest import release


def rejected(sql, args, match):
    with (
        pytest.raises(DatabaseError, match=match),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(sql, args)
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_history_cannot_be_rewritten_or_removed(queued):
    assert outbox.attempt(queued.pk) == "handed_off"
    for table, pk in [
        ("exports_target", queued.export.target_id),
        ("exports_export", queued.export_id),
        ("exports_handoff", Handoff.objects.get().pk),
        ("exports_dispatch", queued.pk),
    ]:
        rejected(f"DELETE FROM {table} WHERE id=%s", [pk], "Historical records")
        message = "Only a waiting export" if table == "exports_dispatch" else "Historical records"
        rejected(f"UPDATE {table} SET id=id WHERE id=%s", [pk], message)
    assert Dispatch.objects.get().status == State.HANDED_OFF
    assert Handoff.objects.count() == 1


def test_waiting_dispatch_must_advance_to_a_real_outcome(queued, administrator):
    for changes in (
        "requested_by_id=NULL",
        "reason='Changed'",
        "attempts=8",
        "last_error='Error'",
        "status='failed', next_attempt_at=NULL",
        "next_attempt_at=next_attempt_at",
        "attempts=attempts+1, last_error='Error'",
    ):
        rejected(
            f"UPDATE exports_dispatch SET {changes} WHERE id=%s",
            [queued.pk],
            "Only a waiting export",
        )
    rejected(
        "UPDATE exports_dispatch SET attempts=1, status='handed_off', "
        "last_attempt_at=next_attempt_at, next_attempt_at=NULL WHERE id=%s",
        [queued.pk],
        "receipt are recorded together",
    )
    rejected(
        "INSERT INTO exports_handoff (dispatch_id, handed_off_by_id, handed_off_at) "
        "VALUES (%s, %s, now())",
        [queued.pk, administrator.pk],
        "receipt are recorded together",
    )
    assert outbox.attempt(queued.pk) == "handed_off"
    with pytest.raises(IntegrityError), transaction.atomic():
        Dispatch.objects.create(
            previous=queued,
            reason=" \u2003 ",
            export=queued.export,
            requested_by=administrator,
            next_attempt_at=queued.next_attempt_at,
        )
    assert Dispatch.objects.count() == Handoff.objects.count() == 1


def test_target_revision_must_be_consecutive(administrator, enabled):
    with pytest.raises(IntegrityError, match="next export target revision"), transaction.atomic():
        Target.objects.create(
            code=enabled.code,
            revision=3,
            system=enabled.system,
            created_by=administrator,
        )


def migrate(name):
    MigrationExecutor(connection).migrate([("exports", name)])


@pytest.mark.django_db(transaction=True)
def test_existing_release_remains_untouched_after_installing_export_tables(
    reviewed_order, releaser, accession
):
    version = release(releaser, accession).version
    migrate(None)
    assert "exports_export" not in connection.introspection.table_names()
    migrate("0001_initial")
    assert ReportVersion.objects.get().content == version.content
    assert not Target.objects.exists() and not Export.objects.exists()
    assert not AuditEvent.objects.filter(object_type__startswith="exports.").exists()


@pytest.mark.django_db(transaction=True)
def test_cannot_reverse_a_nonempty_outbox(queued):
    outbox.attempt(queued.pk)
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate(None)
    assert Handoff.objects.get().dispatch_id == queued.pk
    assert Export.objects.get().payload == queued.export.payload
    assert AuditEvent.objects.filter(action="export.handed_off").exists()


@pytest.mark.django_db(transaction=True)
def test_cannot_reverse_an_empty_outbox_with_audit_history(administrator):
    AuditEvent.objects.create(
        actor=administrator,
        action="export.queued",
        object_type="exports.dispatch",
        object_id="10001",
    )
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate(None)
    assert not Dispatch.objects.exists()
