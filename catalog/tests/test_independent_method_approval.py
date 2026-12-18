"""Independent QA of the approval decision and the history it commits. Synthetic records only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from itertools import chain, repeat
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from catalog import methods
from catalog.method_models import Method
from catalog.models import TestRevision
from core.models import AuditEvent

from . import method_helpers as h

reg = h.reg
pytestmark = pytest.mark.django_db


def approval_events(method):
    return AuditEvent.objects.filter(
        object_type="catalog.method", object_id=str(method.pk), action="method.approved"
    )


@pytest.mark.parametrize(
    "contribution", ["record", "edit", "current report", "withdrawn report", "withdrawal"]
)
def test_authorship_survives_losing_and_regaining_an_approval_role(reg, contribution):
    author, other = reg.keeper2, reg.keeper
    method = h.record(author if contribution == "record" else other, reg.test)
    if contribution == "edit":
        methods.update_method(
            actor=author,
            method_id=method.pk,
            expected_revision=method.revision,
            name="Synthetic revised procedure",
            reason="Correct the working name",
        )
    h.add_evidence(author if contribution == "current report" else other, method)
    if contribution in ("withdrawn report", "withdrawal"):
        extra = h.add_evidence(
            author if contribution == "withdrawn report" else other, method, title="Earlier report"
        )
        method.refresh_from_db()
        methods.withdraw_evidence(
            actor=author if contribution == "withdrawal" else other,
            evidence_id=extra.pk,
            expected_revision=method.revision,
            reason="Superseded report",
        )

    author.groups.clear()
    with pytest.raises(PermissionDenied):
        h.approve(author, method)
    author.groups.add(Group.objects.get(name="pathologist"))
    with pytest.raises(PermissionDenied, match="another supervisor or pathologist"):
        h.approve(author, method)
    assert not approval_events(method).exists()
    assert h.approve(reg.approver, method).approved_by_id == reg.approver.pk


def test_a_new_approver_may_approve_then_a_correction_preserves_the_original_approval(
    reg, make_user
):
    candidate = h.developing(reg)
    signer = make_user("independent-review-signer", "technologist")
    with pytest.raises(PermissionDenied):
        h.approve(signer, candidate)
    signer.groups.add(Group.objects.get(name="pathologist"))
    original = h.approve(signer, candidate)
    corrected = methods.correct_method(
        actor=reg.keeper2,
        method_id=candidate.pk,
        expected_revision=original.revision,
        summary="Synthetic spelling correction",
        reason="Match the filed procedure",
    )
    assert corrected.corrections.get().corrected_by_id == reg.keeper2.pk
    for actor in (reg.keeper2, signer):
        with pytest.raises(ValidationError, match="approved already"):
            h.approve(actor, corrected)
    h.retire(reg.keeper, corrected)
    with pytest.raises(ValidationError, match="retired"):
        h.approve(reg.keeper2, corrected)
    corrected.refresh_from_db()
    assert (corrected.approved_by_id, corrected.approved_on, corrected.approved_at) == (
        signer.pk,
        original.approved_on,
        original.approved_at,
    )
    assert approval_events(candidate).count() == 1


@pytest.mark.parametrize(
    ("hour", "lab_zone", "thread_zone"),
    [(1, "America/New_York", "Pacific/Auckland"), (23, "Asia/Tokyo", "America/Los_Angeles")],
)
def test_approval_uses_the_laboratory_day_on_either_side_of_utc_midnight(
    reg, settings, monkeypatch, hour, lab_zone, thread_zone
):
    candidate = h.developing(reg)
    stamp = datetime.combine(h.db_today(), time(hour, 30), UTC)
    settings.TIME_ZONE = lab_zone
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    assert (
        stamp.astimezone(ZoneInfo(lab_zone)).date()
        != stamp.astimezone(ZoneInfo(thread_zone)).date()
    )
    with timezone.override(thread_zone):
        h.approve(reg.approver, candidate)
    candidate.refresh_from_db()
    assert candidate.approved_at == stamp
    assert candidate.approved_on == stamp.astimezone(ZoneInfo(lab_zone)).date()


@pytest.mark.parametrize("action", ["approve replacement", "retire"])
def test_register_day_and_instant_agree_when_the_laboratory_clock_passes_midnight(
    reg, settings, monkeypatch, action
):
    previous = h.approved(reg)
    candidate = h.developing(reg) if action == "approve replacement" else None
    settings.TIME_ZONE = "America/New_York"
    lab = ZoneInfo(settings.TIME_ZONE)
    midnight = datetime.combine(h.db_today(), time.min, lab).astimezone(UTC)
    ticks = chain([midnight - timedelta(microseconds=1)], repeat(midnight))
    monkeypatch.setattr(timezone, "now", lambda: next(ticks))
    if candidate is None:
        h.retire(reg.keeper, previous)
    else:
        h.approve(reg.approver, candidate, replaces=previous.pk)
        candidate.refresh_from_db()
        assert candidate.approved_on == candidate.approved_at.astimezone(lab).date()
    previous.refresh_from_db()
    assert previous.retired_on == previous.retired_at.astimezone(lab).date()


def test_failed_final_audit_rolls_back_replacement_retirement_and_revision(reg, monkeypatch):
    previous = h.approved(reg)
    candidate = h.developing(reg)
    reg.test.refresh_from_db()
    revision_before = reg.test.current_revision_id
    history_before = list(reg.test.revisions.order_by("pk").values_list("pk", flat=True))
    events_before = list(AuditEvent.objects.order_by("pk").values_list("pk", flat=True))

    record_event = methods.record_event

    class SyntheticAuditFailure(Exception):
        pass

    def fail_approval_audit(**values):
        if values["action"] == "method.approved":
            raise SyntheticAuditFailure
        return record_event(**values)

    monkeypatch.setattr(methods, "record_event", fail_approval_audit)
    with pytest.raises(SyntheticAuditFailure):
        h.approve(reg.approver2, candidate, replaces=previous.pk)
    reg.test.refresh_from_db()
    previous.refresh_from_db()
    candidate.refresh_from_db()
    assert previous.is_approved and previous.retired_at is None
    assert candidate.is_development and candidate.approved_at is None
    assert reg.test.current_revision_id == revision_before
    assert list(reg.test.revisions.order_by("pk").values_list("pk", flat=True)) == history_before
    assert list(AuditEvent.objects.order_by("pk").values_list("pk", flat=True)) == events_before


@pytest.mark.django_db(transaction=True)
def test_two_approvers_of_one_candidate_make_one_decision_and_one_revision(reg):
    candidate = h.developing(reg)
    start = Barrier(2)
    revision_count = TestRevision.objects.filter(test=reg.test).count()

    def attempt(actor):
        start.wait(timeout=60)
        try:
            decision = methods.approve_method(
                actor=actor,
                method_id=candidate.pk,
                expected_revision=candidate.revision,
                replaces_shown=None,
            )
        except ValidationError:
            return None
        return decision.approved_by_id

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [
            h.other_thread(pool, lambda actor=actor: attempt(actor))
            for actor in (reg.approver, reg.approver2)
        ]
        results = [outcome.result(timeout=90) for outcome in outcomes]
    winner = Method.objects.get(pk=candidate.pk)
    assert results.count(None) == 1 and winner.approved_by_id in results
    assert winner.is_approved
    assert approval_events(candidate).get().actor_id == winner.approved_by_id
    assert TestRevision.objects.filter(test=reg.test).count() == revision_count + 1
    reg.test.refresh_from_db()
    assert reg.test.current_revision.method_id == candidate.pk


def test_an_approval_with_a_non_text_note_is_refused_without_a_decision(reg):
    candidate = h.developing(reg)
    with pytest.raises((TypeError, ValidationError)):
        methods.approve_method(
            actor=reg.approver,
            method_id=candidate.pk,
            expected_revision=candidate.revision,
            replaces_shown=None,
            note=False,
        )
    candidate.refresh_from_db()
    assert candidate.is_development
    assert not approval_events(candidate).exists()


def test_register_identifies_the_author_of_a_post_approval_correction(reg):
    method = h.approved(reg)
    assert reg.keeper2.pk not in methods.authors(method)
    corrected = methods.correct_method(
        actor=reg.keeper2,
        method_id=method.pk,
        expected_revision=method.revision,
        procedure_ref="SYN-004 revision B",
        reason="Correct the recorded document identifier.",
    )
    assert corrected.corrections.get().corrected_by_id == reg.keeper2.pk
    assert reg.keeper2.pk in methods.authors(corrected)


def test_staff_can_distinguish_two_evidence_recordings_during_the_repeated_hour(
    reg, client, settings
):
    import re
    from html import unescape

    from django.urls import reverse

    from catalog.method_models import MethodEvidence

    settings.TIME_ZONE = "America/New_York"
    zone = ZoneInfo(settings.TIME_ZONE)
    method = Method.objects.create(
        test=reg.test,
        version=1,
        name="Synthetic repeat-hour comparison",
        procedure_ref="SYN-DST",
        created_by=reg.keeper,
        created_at=datetime(2025, 11, 1, tzinfo=UTC),
    )
    instants = [datetime(2025, 11, 2, hour, 30, 15, tzinfo=UTC) for hour in (5, 6)]
    local = [instant.astimezone(zone) for instant in instants]
    assert local[0].strftime("%Y-%m-%d %H:%M") == local[1].strftime("%Y-%m-%d %H:%M")
    for i, instant in enumerate(instants):
        MethodEvidence.objects.create(
            method=method,
            kind="other",
            title=f"Synthetic report {i}",
            report_ref=f"SYN-{i}",
            completed_on=instant.date(),
            statement="Synthetic observations.",
            recorded_by=reg.keeper,
            recorded_at=instant,
        )
    client.force_login(reg.keeper)
    with timezone.override(zone):
        response = client.get(reverse("catalog:method-detail", args=[method.pk]))
    assert response.status_code == 200
    # The definition list holds the recorded instant for each piece of evidence.
    html = response.content.decode().split("<template data-vr-documentation-source>")[0]
    html = html.split('id="evidence-heading"', 1)[1].split('id="corrections-heading"', 1)[0]
    fields = re.findall(r"<dt[^>]*>\s*Recorded\s*</dt>\s*<dd[^>]*>(.*?)</dd>", html, re.S)
    displayed = [unescape(re.sub(r"<[^>]+>", "", field)).strip() for field in fields]
    assert len(displayed) == 2
    assert len(set(displayed)) == 2, displayed
