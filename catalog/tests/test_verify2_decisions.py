"""Ordering, approval notes and visible times on synthetic method-register records."""

import re
from datetime import UTC, datetime

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from catalog import methods
from catalog.method_models import MethodEvidence
from catalog.models import Test, TestRevision
from core.audit import record_event
from core.models import AuditEvent

from . import method_helpers as h
from .test_method_upgrade import migrate

reg = h.reg
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("surface", ["service", "test-detail"])
def test_imported_revision_with_zero_primary_key_names_the_approved_method(reg, client, surface):
    method = h.approved(reg)
    reg.test.refresh_from_db()
    previous = reg.test.current_revision
    # An import supplies a PostgreSQL bigint key. The revision NUMBER still moves
    # forward, and both foreign keys must pass their checks at commit.
    with transaction.atomic():
        revision = TestRevision.objects.create(
            id=0,
            test=reg.test,
            number=previous.number + 1,
            method=method,
            content=previous.content,
            created_by=reg.keeper,
            reason="Imported synthetic revision",
        )
        Test.objects.filter(pk=reg.test.pk).update(current_revision=revision)
    reg.test.refresh_from_db()
    assert reg.test.current_revision_id == 0
    assert reg.test.current_revision.method_id == method.pk
    if surface == "service":
        decision = h.ask(reg.test)
        assert decision.allowed, decision.reason
        assert decision.method.pk == method.pk and decision.revision_id == 0
    else:
        client.force_login(reg.keeper)
        response = client.get(reverse("catalog:test-detail", args=[reg.test.pk]))
        assert response.status_code == 200
        assert response.context["ordering_note"] == ""


def test_orderable_refuses_an_imported_historical_retirement_after_upgrade(reg):
    """The register's days and times cannot hold an infinite value (a CHECK in
    migration 0015), so the import this case made at 0015 is refused, and the state it then asked
    orderable() about cannot exist."""
    migrate("0015")
    try:
        with pytest.raises(IntegrityError, match="method_times_finite"):
            h.raw_method(
                reg,
                status="retired",
                retired_on="-infinity",
                retired_at=timezone.now(),
                retired_by_id=reg.keeper.pk,
                retired_reason="Retired before the synthetic catalog was imported.",
            )
    finally:
        migrate("0016")
    assert not h.raw("SELECT 1 FROM catalog_method WHERE retired_on = '-infinity'::date")
    decision = h.ask(reg.test)
    assert not decision.allowed and decision.reason.strip()
    assert decision.method is None and decision.revision_id == reg.test.current_revision_id


def test_orderable_returns_a_reason_for_an_unassigned_integer_test_id(reg):
    # The caller has supplied an integer, in a READ COMMITTED transaction,
    # but there is no catalog entry against which an order could be made.
    missing = max(Test.objects.values_list("pk", flat=True)) + 1
    decision = h.ask(missing)
    assert not decision.allowed and decision.reason.strip()
    assert decision.revision_id is None and decision.method is None


@pytest.mark.parametrize("note", [{}, {"note": ""}], ids=["omitted", "empty-text"])
def test_optional_approval_note_allows_omission_and_empty_text(reg, note):
    candidate = h.developing(reg)
    approved = methods.approve_method(
        actor=reg.approver,
        method_id=candidate.pk,
        expected_revision=candidate.revision,
        replaces_shown=None,
        **note,
    )
    event = AuditEvent.objects.get(
        action="method.approved", object_type="catalog.method", object_id=str(candidate.pk)
    )
    assert event.reason == "" and approved.is_approved
    reg.test.refresh_from_db()
    assert reg.test.current_revision.method_id == candidate.pk


def test_history_and_evidence_show_the_exact_laboratory_second_and_offset(
    reg, client, monkeypatch, settings
):
    settings.TIME_ZONE = "Asia/Kathmandu"
    instant = datetime(2025, 7, 19, 18, 20, 42, tzinfo=UTC)
    method = h.record(reg.keeper, reg.test)
    title = "Synthetic offset comparison"
    with monkeypatch.context() as patch, transaction.atomic():
        patch.setattr(timezone, "now", lambda: instant)
        evidence = MethodEvidence.objects.create(
            method=method,
            kind="other",
            title=title,
            report_ref="SYN-OFFSET",
            recorded_by=reg.keeper,
            recorded_at=instant,
            completed_on=instant.date(),
            statement="Synthetic observation.",
        )
        record_event(
            actor=reg.keeper,
            action="methodevidence.recorded",
            obj=evidence,
            after={"title": title},
        )
    client.force_login(reg.keeper)
    page = client.get(reverse("catalog:method-detail", args=[method.pk]))
    assert page.status_code == 200
    visible = page.content.decode().partition("<template data-vr-documentation-source>")[0]
    recorded = visible.split('id="evidence-heading"', 1)[1].split('id="corrections-heading"', 1)[0]
    expected = "2025-07-20 00:05:42 +05:45"
    assert expected in recorded
    entries = re.findall(r'<li class="vr-history-item">(.*?)</li>', visible, re.S)
    (entry,) = [entry for entry in entries if f"Evidence recorded: {title}" in entry]
    assert re.search(r"<time\b[^>]*>\s*(.*?)\s*</time>", entry, re.S)[1] == expected
