"""Independent method register regressions on synthetic PostgreSQL records."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from attachments.services import attach, file_bytes, withdraw_attachment
from catalog import methods
from catalog.method_models import Method, MethodCorrection, MethodEvidence
from catalog.models import TestRevision
from core.blank_text import WHITESPACE
from core.models import AuditEvent

from . import method_helpers as fixtures

reg = fixtures.reg
pytestmark = pytest.mark.django_db


def test_a_correction_keeps_the_values_it_actually_changed(reg):
    method = fixtures.approved(reg)
    initial_ref = method.procedure_ref
    reg.test.refresh_from_db()
    revision_id = reg.test.current_revision_id
    changes = {"procedure_ref": "SYN-P-2", "summary": "Synthetic scope clarification."}
    args = dict(actor=reg.keeper2, method_id=method.pk, expected_revision=method.revision)
    for reason in ("", WHITESPACE):
        with pytest.raises(ValidationError):
            methods.correct_method(**args, reason=reason, **changes)
    with pytest.raises(ValidationError):
        methods.update_method(**args, reason="Clarify the record.", **changes)
    assert not method.corrections.exists()

    updated = methods.correct_method(**args, reason="Clarify the record.", **changes)
    correction = updated.corrections.get()
    assert correction.before == {"procedure_ref": initial_ref, "summary": ""}
    assert correction.after == changes
    assert correction.revision == updated.revision == method.revision + 1
    assert correction.corrected_by_id == reg.keeper2.pk
    assert updated.approved_by_id == method.approved_by_id
    assert updated.approved_on == method.approved_on
    assert updated.approved_at == method.approved_at
    reg.test.refresh_from_db()
    assert reg.test.current_revision_id == revision_id
    assert reg.test.current_revision.method_id == updated.pk
    event = AuditEvent.objects.get(action="method.corrected", object_id=str(updated.pk))
    assert event.actor_id == reg.keeper2.pk
    assert event.reason == correction.reason
    assert event.after["correction"] == correction.pk


@pytest.mark.parametrize("state", ["approved", "retired"])
@pytest.mark.parametrize("path", ["queryset", "upsert", "merge", "delete"])
def test_method_text_is_kept_on_bulk_writes(reg, state, path):
    method = getattr(fixtures, state)(reg)
    old_name = method.name
    with pytest.raises(IntegrityError), transaction.atomic():
        if path == "queryset":
            Method.objects.filter(pk=method.pk).update(name="Synthetic replacement")
        elif path == "upsert":
            Method.objects.bulk_create(
                [
                    Method(
                        pk=method.pk,
                        test=reg.test,
                        version=method.version,
                        name="Synthetic replacement",
                        procedure_ref="SYN-1",
                        created_by=reg.keeper,
                    )
                ],
                update_conflicts=True,
                update_fields=["name"],
                unique_fields=["pk"],
            )
        elif path == "merge":
            fixtures.raw(
                """
                MERGE INTO catalog_method AS saved
                USING (SELECT id FROM catalog_method WHERE id = %s) AS input
                ON saved.id = input.id
                WHEN MATCHED THEN UPDATE SET name = 'Synthetic replacement'
                """,
                [method.pk],
            )
        else:
            fixtures.raw("DELETE FROM catalog_method WHERE id = %s", [method.pk])
    method.refresh_from_db()
    assert (method.name, method.status) == (old_name, state)


@pytest.mark.parametrize("original", ["with method", "without method"])
def test_frozen_revision_refuses_method_reassignment(reg, original):
    reg.test.refresh_from_db()
    before_approval = reg.test.current_revision_id
    first = fixtures.approved(reg)
    reg.test.refresh_from_db()
    after_approval = reg.test.current_revision_id
    replacement = fixtures.approved(reg)
    frozen_id = before_approval if original == "without method" else after_approval
    with pytest.raises(IntegrityError), transaction.atomic():
        TestRevision.objects.filter(pk=frozen_id).update(method_id=replacement.pk)
    frozen = TestRevision.objects.get(pk=frozen_id)
    assert frozen.method_id == (None if original == "without method" else first.pk)


@pytest.mark.parametrize("wrong", ["before", "after", "omitted field"])
def test_approved_change_agrees_with_its_correction_record(reg, wrong):
    """Joined records must describe the same change once all constraints have fired."""
    method = fixtures.approved(reg)
    before = {"name": method.name}
    after = {"name": "Synthetic method B"}
    if wrong == "before":
        before["name"] = "Synthetic method that was never recorded"
    elif wrong == "after":
        after["name"] = "Synthetic method C"
    with pytest.raises(IntegrityError), transaction.atomic():
        MethodCorrection.objects.create(
            method=method,
            revision=method.revision + 1,
            before=before,
            after=after,
            corrected_by=reg.keeper2,
            reason="Correct the synthetic label.",
        )
        values = {"name": "Synthetic method B", "revision": F("revision") + 1}
        if wrong == "omitted field":
            values["procedure_ref"] = "SYN-P-CHANGED"
        Method.objects.filter(pk=method.pk).update(**values)
        fixtures.raw("SET CONSTRAINTS ALL IMMEDIATE")


def test_retired_method_cannot_acquire_more_correction_history(reg):
    method = fixtures.retired(reg)
    with pytest.raises(IntegrityError), transaction.atomic():
        MethodCorrection.objects.create(
            method=method,
            revision=method.revision + 1,
            before={"name": method.name},
            after={"name": "Synthetic post-retirement correction"},
            corrected_by=reg.keeper2,
            reason="Correct the synthetic label.",
        )
        fixtures.raw("SET CONSTRAINTS ALL IMMEDIATE")


def test_an_approved_method_must_have_one_of_the_three_register_states(reg):
    method = fixtures.approved(reg)
    with pytest.raises(IntegrityError), transaction.atomic():
        Method.objects.filter(pk=method.pk).update(status="archived")
        fixtures.raw("SET CONSTRAINTS ALL IMMEDIATE")


def test_retiring_an_unapproved_method_cannot_record_a_past_approval(reg):
    method = fixtures.developing(reg)
    now = timezone.now()
    today = fixtures.db_today()
    with pytest.raises(IntegrityError), transaction.atomic():
        Method.objects.filter(pk=method.pk).update(
            status="retired",
            retired_at=now,
            retired_on=today,
            retired_by=reg.keeper2,
            retired_reason="Withdraw the synthetic procedure before introduction.",
            approved_at=now - timedelta(days=30),
            approved_on=today - timedelta(days=30),
            approved_by=reg.approver,
            revision=F("revision") + 1,
        )
        fixtures.raw("SET CONSTRAINTS ALL IMMEDIATE")


def test_withdrawn_records_and_file_bytes_stay_attributable(reg):
    method = fixtures.record(reg.keeper, reg.test)
    payload = b"Synthetic evidence report.\n"
    evidence = fixtures.add_evidence(
        reg.keeper, method, files=[inspect_bytes("synthetic-report.txt", payload)]
    )
    method.refresh_from_db()
    attachment = Attachment.objects.get(
        owner_type="catalog.methodevidence", owner_id=str(evidence.pk)
    )
    withdrawn = methods.withdraw_evidence(
        actor=reg.keeper2,
        evidence_id=evidence.pk,
        expected_revision=method.revision,
        reason="Superseded report.",
    )
    assert withdrawn.withdrawn_by_id == reg.keeper2.pk
    assert withdrawn.withdrawal_reason == "Superseded report."
    assert withdrawn.withdrawn_at is not None
    attachment.refresh_from_db()
    assert not attachment.is_withdrawn
    withdrawn_file = withdraw_attachment(
        actor=reg.keeper2, attachment_id=attachment.pk, reason="Superseded file."
    )
    assert withdrawn_file.withdrawn_by_id == reg.keeper2.pk
    assert bytes(file_bytes(withdrawn_file)) == payload
    with pytest.raises(IntegrityError, match="none is deleted"):
        fixtures.raw("DELETE FROM catalog_methodevidence WHERE id = %s", [evidence.pk])
    with pytest.raises(DatabaseError, match="Attachments cannot be deleted"):
        fixtures.raw("DELETE FROM attachments_attachment WHERE id = %s", [attachment.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        MethodEvidence.objects.filter(pk=evidence.pk).update(withdrawal_reason="Other reason")
    assert bytes(file_bytes(Attachment.objects.get(pk=attachment.pk))) == payload


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("state", ["existing", "withdrawn", "retired"])
def test_files_are_added_with_the_evidence_record(reg, state):
    method = fixtures.developing(reg)
    evidence = method.evidence.select_related("method").get()
    if state == "withdrawn":
        methods.withdraw_evidence(
            actor=reg.keeper,
            evidence_id=evidence.pk,
            expected_revision=method.revision,
            reason="Withdraw the synthetic record.",
        )
    elif state == "retired":
        fixtures.retire(reg.keeper, method)

    # The evidence save already committed. This is a second batch for the same record.
    with pytest.raises((PermissionDenied, ValidationError)), transaction.atomic():
        attach(
            actor=reg.keeper2,
            owner=evidence,
            files=[inspect_bytes("later.txt", b"Synthetic second batch.")],
        )
    assert not Attachment.objects.filter(
        owner_type="catalog.methodevidence", owner_id=str(evidence.pk)
    ).exists()
