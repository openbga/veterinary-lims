"""Check committed and explicitly validated method-correction history on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from catalog import methods
from catalog.method_models import Method, MethodCorrection

from . import method_helpers as h
from .test_review_round3_catalog import backend_waiting

reg = h.reg
pytestmark = pytest.mark.django_db(transaction=True)


def correction(method, actor, revision, name):
    return MethodCorrection.objects.create(
        method=method,
        revision=revision,
        before={"name": method.name},
        after={"name": name},
        corrected_by=actor,
        reason="Clarify the name of the synthetic procedure.",
    )


def test_later_transaction_cannot_backfill_an_evidence_revision(reg):
    method = h.approved(reg)
    evidence = h.add_evidence(reg.keeper, method)
    method.refresh_from_db()
    revision = method.revision
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        correction(method, reg.keeper2, revision, "Synthetic later name")
    assert error.value.__cause__.sqlstate == "23514"
    method.refresh_from_db()
    assert method.revision == revision and method.evidence.filter(pk=evidence.pk).exists()
    assert not method.corrections.exists()


def test_evidence_addition_and_withdrawal_make_no_correction(reg):
    method = h.record(reg.keeper, reg.test)
    first_revision = method.revision
    with transaction.atomic():
        evidence = h.add_evidence(reg.keeper, method)
        method.refresh_from_db()
        methods.withdraw_evidence(
            actor=reg.keeper,
            evidence_id=evidence.pk,
            expected_revision=method.revision,
            reason="Duplicate synthetic observation.",
        )
    method.refresh_from_db()
    evidence.refresh_from_db()
    assert evidence.withdrawn_at is not None and method.revision == first_revision + 2
    assert not method.corrections.exists()


def test_immediate_validation_refuses_unapplied_correction(reg):
    method = h.approved(reg)
    original_revision = method.revision
    with (
        pytest.raises(IntegrityError) as error,
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        correction(method, reg.keeper2, original_revision + 1, "Synthetic proposed label")
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert error.value.__cause__.sqlstate == "23514"
    method.refresh_from_db()
    assert method.revision == original_revision and not method.corrections.exists()


@pytest.mark.parametrize("path", ["update", "upsert", "merge"])
@pytest.mark.parametrize("apply_name", [True, False], ids=["real-change", "revision-only"])
def test_imported_revision_agrees_with_its_correction(reg, path, apply_name):
    method = h.approved(reg)
    name, revision = method.name, method.revision
    corrected_name = "Synthetic clarified procedure"
    proposed_name = corrected_name if apply_name else name

    def import_revision():
        with transaction.atomic(), connection.cursor() as cursor:
            correction(method, reg.keeper2, revision + 1, corrected_name)
            if path == "update":
                cursor.execute(
                    "UPDATE catalog_method SET name = %s, revision = %s WHERE id = %s",
                    [proposed_name, revision + 1, method.pk],
                )
            elif path == "upsert":
                Method.objects.bulk_create(
                    [
                        Method(
                            pk=method.pk,
                            test=reg.test,
                            version=method.version,
                            revision=revision + 1,
                            name=proposed_name,
                            procedure_ref=method.procedure_ref,
                            created_by=reg.keeper,
                        )
                    ],
                    update_conflicts=True,
                    update_fields=["revision", "name"],
                    unique_fields=["pk"],
                )
            else:
                cursor.execute(
                    """
                    MERGE INTO catalog_method AS m
                    USING (VALUES (%s::bigint, %s::integer, %s::text)) AS src(id, rev, name)
                    ON m.id = src.id
                    WHEN MATCHED THEN UPDATE SET name = src.name, revision = src.rev
                    """,
                    [method.pk, revision + 1, proposed_name],
                )

    if apply_name:
        import_revision()
        method.refresh_from_db()
        assert (method.revision, method.name) == (revision + 1, corrected_name)
        entry = method.corrections.get()
        assert (entry.revision, entry.before, entry.after) == (
            revision + 1,
            {"name": name},
            {"name": corrected_name},
        )
    else:
        with pytest.raises(IntegrityError) as error:
            import_revision()
        assert error.value.__cause__.sqlstate == "23514"
        method.refresh_from_db()
        assert (method.revision, method.name) == (revision, name)
        assert not method.corrections.exists()


def test_explicit_validation_accepts_one_complete_multi_field_correction(reg):
    method = h.approved(reg)
    name, procedure, revision = method.name, method.procedure_ref, method.revision
    with transaction.atomic(), connection.cursor() as cursor:
        updated = methods.correct_method(
            actor=reg.keeper2,
            method_id=method.pk,
            expected_revision=revision,
            reason="Use the revised synthetic document title.",
            name="Synthetic procedure B",
            procedure_ref="SYN-B rev 2",
            summary=method.summary,
        )
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        h.add_evidence(reg.keeper, updated)
    method.refresh_from_db()
    assert method.revision == revision + 2
    item = method.corrections.get()
    assert item.revision == revision + 1
    assert item.before == {"name": name, "procedure_ref": procedure}
    assert item.after == {"name": method.name, "procedure_ref": method.procedure_ref}
    assert (method.name, method.procedure_ref) == ("Synthetic procedure B", "SYN-B rev 2")


def test_correction_waiting_behind_evidence_does_not_claim_its_revision(reg):
    method = h.approved(reg)
    original_name, revision = method.name, method.revision
    session_ids = Queue()

    def submit_correction():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            session_ids.put(cursor.fetchone()[0])
        with pytest.raises(ValidationError, match="changed"):
            methods.correct_method(
                actor=reg.keeper2,
                method_id=method.pk,
                expected_revision=revision,
                name="Name from a concurrent synthetic review",
                reason="Clarify the synthetic procedure name.",
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            evidence = h.add_evidence(reg.keeper, method)
            writer = h.other_thread(pool, submit_correction)
            assert backend_waiting(session_ids.get(timeout=60), seconds=60)
        writer.result(timeout=60)
    method.refresh_from_db()
    assert method.evidence.filter(pk=evidence.pk).exists()
    assert (method.name, method.revision) == (original_name, revision + 1)
    assert not method.corrections.exists()
