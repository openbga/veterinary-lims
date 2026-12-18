"""Operator behavior for the method-register review, using synthetic records."""

import re
from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from catalog import methods
from catalog.method_models import MethodEvidence
from core.audit import record_event
from core.models import AuditEvent
from core.page_docs import document_for_route

from . import method_helpers as helpers

reg = helpers.reg
pytestmark = pytest.mark.django_db


def test_explicit_null_approval_note_is_refused_before_approval(reg):
    candidate = helpers.developing(reg)
    reg.test.refresh_from_db()
    original_revision = reg.test.current_revision_id
    refused = False
    try:
        methods.approve_method(
            actor=reg.approver,
            method_id=candidate.pk,
            expected_revision=candidate.revision,
            replaces_shown=None,
            note=None,
        )
    except TypeError, ValidationError:
        refused = True
    reg.test.refresh_from_db()
    candidate.refresh_from_db()
    decisions = AuditEvent.objects.filter(
        object_type="catalog.method", object_id=str(candidate.pk), action="method.approved"
    ).count()
    assert (
        refused,
        candidate.status,
        decisions,
        reg.test.current_revision_id == original_revision,
    ) == (True, "development", 0, True)


def test_approval_page_help_matches_the_recovery_of_the_note():
    help_doc = document_for_route("catalog:method-approve")
    guidance = " ".join(
        item["description"] for section in help_doc["sections"] for item in section.get("items", [])
    )
    assert "nothing typed here is kept after a session limit" not in guidance.casefold()


def test_recording_times_are_distinguishable_in_both_evidence_and_history(
    reg, client, settings, monkeypatch
):
    settings.TIME_ZONE = "America/New_York"
    method = helpers.record(reg.keeper, reg.test)
    for hour in (5, 6):
        moment = datetime(2025, 11, 2, hour, 30, 15, tzinfo=UTC)
        with monkeypatch.context() as patch, transaction.atomic():
            patch.setattr(timezone, "now", lambda at=moment: at)
            evidence = MethodEvidence.objects.create(
                method=method,
                kind="other",
                title=f"Synthetic comparison {hour}",
                report_ref=f"SYN-{hour}",
                recorded_by=reg.keeper,
                recorded_at=moment,
                completed_on=moment.date(),
                statement="Synthetic observation.",
            )
            record_event(
                actor=reg.keeper,
                action="methodevidence.recorded",
                obj=evidence,
                after={"title": evidence.title},
            )

    client.force_login(reg.keeper)
    with timezone.override(settings.TIME_ZONE):
        response = client.get(reverse("catalog:method-detail", args=[method.pk]))
    assert response.status_code == 200
    page = response.content.decode().partition("<template data-vr-documentation-source>")[0]
    evidence_section = page.partition('id="evidence-heading"')[2].partition(
        'id="corrections-heading"'
    )[0]
    assert "01:30:15 -04:00" in evidence_section and "01:30:15 -05:00" in evidence_section
    entries = re.findall(r'<li class="vr-history-item">(.*?)</li>', page, re.S)
    displayed = [
        re.search(r"<time\b[^>]*>(.*?)</time>", entry, re.S)[1].strip()
        for entry in entries
        if "Evidence recorded: Synthetic comparison" in entry
    ]
    assert len(displayed) == 2
    assert len(set(displayed)) == 2, displayed


def test_invalid_status_filter_explains_how_to_restore_the_methods(reg, client):
    method = helpers.record(reg.keeper, reg.test)
    client.force_login(reg.keeper)
    url = reverse("catalog:method-list")
    refused = client.get(url, {"status": "unknown"})
    assert refused.status_code == 200 and refused.context["filter_form"].errors
    assert not list(refused.context["page_obj"])
    page = refused.content.decode().partition("<template data-vr-documentation-source>")[0]
    assert (
        "No methods are listed until the highlighted filter above is corrected or cleared." in page
    )
    assert method.name not in page
    assert method.name in client.get(url).content.decode()
