"""Independent upgrade and reverse-guard checks, using synthetic records."""

import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
from importlib import import_module
from queue import Queue

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from catalog.interval_models import ReferenceInterval
from catalog.intervals import UnitShown, create_interval, today
from catalog.method_models import Method
from catalog.models import TestRevision
from core.models import AuditEvent

from . import method_helpers as helpers
from .test_unapply_race import waiting_on_a_lock

pytestmark = pytest.mark.django_db(transaction=True)
reg = helpers.reg
BASE = ("catalog", "0020_susceptibility")
TABLES = ("catalog", "0021_method_register")
LATEST = ("catalog", "0022_method_register_rules")
WAIT = 30


def schema_at_0020():
    return MigrationExecutor(connection).loader.project_state([BASE]).apps


def previous_worker_changes_note(apps, test_id, actor_id):
    """Write the catalog columns a previous worker uses to update a test and freeze its revision.
    Historical ORM models omit columns the old worker does not know."""
    LabTest = apps.get_model("catalog", "Test")
    Revision = apps.get_model("catalog", "TestRevision")
    note = "Contact the synthetic service office."
    reason = "Updated the synthetic contact note."
    with transaction.atomic():
        test = LabTest.objects.select_for_update().get(pk=test_id)
        previous = Revision.objects.get(pk=test.current_revision_id)
        previous_note = test.submitter_note
        test.submitter_note = note
        test.revision += 1
        test.save(update_fields=["submitter_note", "revision"])
        content = deepcopy(previous.content)
        content["test"]["submitter_note"] = note
        revision = Revision.objects.create(
            test=test,
            number=previous.number + 1,
            content=content,
            reason=reason,
            created_by_id=actor_id,
        )
        test.current_revision = revision
        test.save(update_fields=["current_revision"])
        AuditEvent.objects.create(
            actor_id=actor_id,
            action="test.updated",
            object_type="catalog.test",
            object_id=str(test.pk),
            before={"submitter_note": previous_note},
            after={"submitter_note": note, "test_revision": revision.number},
            reason=reason,
        )
    return revision.pk


def test_revision_written_by_overlapping_previous_worker_names_approved_method(reg):
    method = helpers.approved(reg)
    reg.test.refresh_from_db()
    assert reg.test.current_revision.method_id == method.pk
    assert helpers.ask(reg.test).allowed
    written = previous_worker_changes_note(schema_at_0020(), reg.test.pk, reg.keeper.pk)
    reg.test.refresh_from_db()
    assert reg.test.current_revision_id == written
    assert TestRevision.objects.get(pk=written).method_id == method.pk
    assert helpers.ask(reg.test).allowed


def test_writes_at_0020_keep_their_exact_values_after_both_migrations(
    antibody_test,
    keeper,
    dog,
    mmol,
):
    try:
        MigrationExecutor(connection).migrate([BASE])
        historical = schema_at_0020()
        revision_pk = previous_worker_changes_note(historical, antibody_test.pk, keeper.pk)
        interval = create_interval(
            actor=keeper,
            component=antibody_test.components.get(code="TITRE-IDX"),
            species=dog,
            source="Synthetic interval documented before the upgrade",
            valid_from=today(),
            low=Decimal("2.003"),
            high=Decimal("8.070"),
            unit_shown=UnitShown(mmol.pk, mmol.revision),
        )
        snapshot = historical.get_model("catalog", "TestRevision").objects.get(pk=revision_pk)
        interval_values = ReferenceInterval.objects.values().get(pk=interval.pk)
        history = list(AuditEvent.objects.order_by("pk").values())
        MigrationExecutor(connection).migrate([TABLES])
        assert TestRevision.objects.get(pk=revision_pk).method_id is None
        assert not Method.objects.exists()
    finally:
        MigrationExecutor(connection).migrate([LATEST])
    revision = TestRevision.objects.get(pk=revision_pk)
    assert revision.method_id is None and revision.content == snapshot.content
    assert (revision.number, revision.created_by_id, revision.created_at, revision.reason) == (
        snapshot.number,
        snapshot.created_by_id,
        snapshot.created_at,
        snapshot.reason,
    )
    assert ReferenceInterval.objects.values().get(pk=interval.pk) == interval_values
    assert list(AuditEvent.objects.order_by("pk").values()) == history
    assert not Method.objects.exists()
    assert not helpers.ask(antibody_test).allowed


@pytest.mark.parametrize("migration", [TABLES, LATEST], ids=["0021", "0022"])
def test_reverse_guard_locks_shared_audit_and_attachment_tables_until_transaction_ends(migration):
    guard = import_module(f"catalog.migrations.{migration[1]}").REFUSE_WHILE_KEPT
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(guard)
        cursor.execute(
            "SELECT c.relname, l.mode FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
            "WHERE l.pid = pg_backend_pid() AND l.granted AND l.mode = 'AccessExclusiveLock'"
        )
        locked = dict(cursor.fetchall())
        assert all(
            locked.get(relation) == "AccessExclusiveLock"
            for relation in (
                "catalog_method",
                "catalog_methodevidence",
                "catalog_methodcorrection",
                "attachments_attachment",
                "core_auditevent",
            )
        ), locked


@pytest.mark.parametrize("writer_deadline", [False, True], ids=["deadlock", "writer-timeout"])
def test_file_withdrawal_keeps_its_reason_if_the_reverse_guard_intervenes(
    reg, client, writer_deadline
):
    """Exercise both PostgreSQL's normal deadlock handling and a short writer lock timeout.
    When the writer loses the race, the form must keep the typed reason."""
    method = helpers.record(reg.keeper, reg.test)
    helpers.add_evidence(
        reg.keeper,
        method,
        files=[inspect_bytes("synthetic.txt", b"Synthetic exercise.\n")],
    )
    attachment = Attachment.objects.get()
    writer_at_owner_lookup = threading.Event()
    continue_writer = threading.Event()
    guard_pid = Queue()
    reason = "Synthetic report attached in error."
    client.force_login(reg.keeper)
    url = reverse("catalog:method-file-withdraw", args=[attachment.pk])

    def submit():
        locked = False

        def after_attachment_lock(execute, sql, params, many, context):
            nonlocal locked
            if 'FROM "attachments_attachment"' in sql and "FOR UPDATE" in sql:
                locked = True
            # Only pause the read in the write service; the view also checks the owner before it.
            if 'FROM "catalog_methodevidence"' in sql and locked:
                if writer_deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '100ms'")
                writer_at_owner_lookup.set()
                assert continue_writer.wait(WAIT)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(after_attachment_lock):
            return client.post(url, {"reason": reason})

    def reverse_guard():
        guard = import_module(f"catalog.migrations.{LATEST[1]}").REFUSE_WHILE_KEPT
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                guard_pid.put(cursor.fetchone()[0])
                cursor.execute(guard)
        except DatabaseError as error:
            return error.__cause__.sqlstate
        pytest.fail("A reverse must refuse while the method and file exist.")

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = helpers.other_thread(pool, submit)
        try:
            assert writer_at_owner_lookup.wait(WAIT)
            guard = helpers.other_thread(pool, reverse_guard)
            assert waiting_on_a_lock(guard_pid.get(timeout=WAIT), seconds=WAIT)
        finally:
            continue_writer.set()
        assert guard.result(WAIT) in {"40P01", "55006"}
        response = writer.result(WAIT)

    attachment.refresh_from_db()
    if writer_deadline:
        assert not attachment.withdrawn_at
    if attachment.withdrawn_at:
        assert attachment.withdrawal_reason == reason and response.status_code == 302
    else:
        assert response.status_code == 200
        assert response.context["form"].errors
        assert response.context["form"]["reason"].value() == reason


@pytest.mark.parametrize(
    ("applied", "reverse_to"), [(LATEST, TABLES), (TABLES, BASE)], ids=["0022", "0021"]
)
def test_reverse_sees_method_committed_after_its_repeatable_read_snapshot(reg, applied, reverse_to):
    """A deployment may choose stricter isolation. Refusing that isolation or refusing the
    newly committed record both protect history. Exercise the migration inside a rollback-only
    outer transaction so a wrongly permitted drop cannot discard even this synthetic record."""
    try:
        MigrationExecutor(connection).migrate([applied])
        with transaction.atomic():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    cursor.execute("SELECT count(*) FROM catalog_method")
                    assert cursor.fetchone() == (0,)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    writing = helpers.other_thread(
                        pool, lambda: helpers.record(reg.keeper, reg.test)
                    )
                    method_id = writing.result(WAIT).pk
                try:
                    with transaction.atomic():
                        MigrationExecutor(connection).migrate([reverse_to])
                except DatabaseError:
                    pass
                else:
                    still_applied = (
                        applied in MigrationExecutor(connection).loader.applied_migrations
                    )
                    table_exists = "catalog_method" in connection.introspection.table_names()
                    pytest.fail(
                        f"Reversal returned after method {method_id} committed; "
                        f"{applied[1]} still applied={still_applied}, "
                        f"method table exists={table_exists}."
                    )
            finally:
                transaction.set_rollback(True)
        assert Method.objects.get(pk=method_id).test_id == reg.test.pk
    finally:
        MigrationExecutor(connection).migrate([LATEST])
