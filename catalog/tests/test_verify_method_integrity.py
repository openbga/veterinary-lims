"""Verification of the register's database contracts at a real transaction boundary."""

import pytest
from django.db import IntegrityError, connection, transaction

from catalog import methods
from catalog.method_models import MethodCorrection

from . import method_helpers as fixtures

reg = fixtures.reg
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(
    ("claimed_name", "evidence_count"),
    [(None, 1), ("Unapplied synthetic name", 2)],
    ids=["no-field-changed", "later-revision-without-the-claimed-change"],
)
def test_correction_requires_its_own_text_change(reg, claimed_name, evidence_count):
    method = fixtures.approved(reg)
    original_name = method.name
    original_revision = method.revision
    original_evidence = method.evidence.count()
    try:
        with transaction.atomic():
            MethodCorrection.objects.create(
                method=method,
                revision=original_revision + 1,
                before={"name": original_name},
                after={"name": claimed_name or original_name},
                reason="Synthetic review of the procedure name.",
                corrected_by=reg.keeper2,
            )
            for index in range(evidence_count):
                fixtures.add_evidence(reg.keeper, method, title=f"Synthetic report {index + 1}")
    except IntegrityError:
        pass
    method.refresh_from_db()
    assert list(method.corrections.values("before", "after", "revision")) == [], (
        "PostgreSQL committed a correction for a revision that only added evidence."
    )
    assert method.name == original_name
    assert method.revision == original_revision
    assert method.evidence.count() == original_evidence


def test_two_genuine_corrections_and_evidence_can_commit_together(reg):
    method = fixtures.approved(reg)
    revision = method.revision
    original = method.name
    with transaction.atomic():
        for name in ("Synthetic name B", "Synthetic name C"):
            method = methods.correct_method(
                actor=reg.keeper2,
                method_id=method.pk,
                expected_revision=method.revision,
                name=name,
                reason="Clarify synthetic procedure name.",
            )
        fixtures.add_evidence(reg.keeper, method)
    method.refresh_from_db()
    assert (method.name, method.revision) == ("Synthetic name C", revision + 3)
    assert list(
        method.corrections.order_by("revision").values_list("revision", "before", "after")
    ) == [
        (revision + 1, {"name": original}, {"name": "Synthetic name B"}),
        (revision + 2, {"name": "Synthetic name B"}, {"name": "Synthetic name C"}),
    ]


def test_merge_cannot_add_approval_when_retiring_a_draft(reg):
    method = fixtures.developing(reg)
    with (
        pytest.raises(IntegrityError, match="recorded only by its approval"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            """
            MERGE INTO catalog_method AS m
            USING (SELECT %s::bigint AS id) AS incoming ON incoming.id = m.id
            WHEN MATCHED THEN UPDATE SET
                status = 'retired', retired_on = %s, retired_at = now(),
                retired_by_id = %s, retired_reason = 'Synthetic retirement',
                approved_on = %s, approved_at = now(), approved_by_id = %s
            """,
            [method.pk, fixtures.db_today(), reg.keeper.pk, fixtures.db_today(), reg.approver.pk],
        )
    method.refresh_from_db()
    assert method.status == "development"
    assert (method.approved_on, method.approved_at, method.approved_by_id) == (None, None, None)
    assert method.retired_on is None


def test_upsert_cannot_set_a_fourth_method_status(reg):
    method = fixtures.approved(reg)
    with (
        pytest.raises(IntegrityError, match="method_status_known"),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute(
            """
            INSERT INTO catalog_method (
                test_id, version, name, procedure_ref, summary, status, is_demo,
                created_at, created_by_id, retired_reason, revision
            ) VALUES (%s, %s, 'Synthetic draft', 'REF-SYN', '', 'development', false,
                      now(), %s, '', 1)
            ON CONFLICT (test_id, version) DO UPDATE SET status = 'under_review'
            """,
            [reg.test.pk, method.version, reg.keeper.pk],
        )
    method.refresh_from_db()
    assert (method.status, method.approved_by_id) == ("approved", reg.approver.pk)
