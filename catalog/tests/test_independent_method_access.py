"""Independent method-register review. All files, people and method records here are synthetic."""

from dataclasses import replace

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.urls import reverse

from accounts.models import User
from attachments.inspection import inspect_bytes
from attachments.models import Attachment, AttachmentBlob
from attachments.services import readable_attachment, withdraw_attachment
from catalog import methods
from catalog.intervals import today
from catalog.method_models import Method, MethodCorrection, MethodEvidence
from core.models import AuditEvent

from . import method_helpers
from .method_helpers import add_evidence, approve, record

reg = method_helpers.reg

pytestmark = pytest.mark.django_db
STAFF = ("admin", "supervisor", "pathologist", "technologist", "client_services", "billing")
KEEPERS = ("admin", "supervisor")
APPROVERS = (*KEEPERS, "pathologist")
AUDIENCES = (*STAFF, "no-role", "superuser", "portal", "inactive", "anonymous")
REPORT = b"Synthetic verification report, batch Q.\n"


def actor_for(audience, make_user, clinic):
    if audience == "anonymous":
        return AnonymousUser()
    if audience == "portal":
        return make_user("review-portal", client=clinic)
    if audience == "inactive":
        return make_user("review-inactive", "supervisor", is_active=False)
    if audience in ("no-role", "superuser"):
        return make_user("review-console", is_staff=True, is_superuser=audience == "superuser")
    return make_user(f"review-{audience}", audience)


def record_file(reg, method):
    evidence = add_evidence(reg.keeper, method, files=[inspect_bytes("review.txt", REPORT)])
    return evidence, Attachment.objects.get(
        owner_type="catalog.methodevidence", owner_id=evidence.pk
    )


def register_state():
    return (
        list(Method.objects.order_by("pk").values()),
        list(MethodEvidence.objects.order_by("pk").values()),
        list(MethodCorrection.objects.order_by("pk").values()),
        list(Attachment.objects.order_by("pk").values()),
        list(AttachmentBlob.objects.order_by("pk").values_list("pk", flat=True)),
        AuditEvent.objects.filter(
            object_type__in=(
                "catalog.method",
                "catalog.methodevidence",
                "attachments.attachment",
            )
        ).count(),
    )


@pytest.mark.parametrize("audience", AUDIENCES)
def test_every_mutating_service_requires_its_own_role(reg, make_user, clinic, audience):
    actor = actor_for(audience, make_user, clinic)
    earlier = record(reg.keeper, reg.test)
    add_evidence(reg.keeper, earlier)
    approve(reg.approver, earlier)
    earlier.refresh_from_db()
    current = record(reg.keeper, reg.test)
    evidence, file = record_file(reg, current)
    current.refresh_from_db()
    current_args = {"actor": actor, "method_id": current.pk, "expected_revision": current.revision}
    reason = "Synthetic register review"
    cases = (
        ("record", KEEPERS, lambda: record(actor, reg.test2)),
        (
            "edit",
            KEEPERS,
            lambda: methods.update_method(**current_args, summary=reason, reason=reason),
        ),
        (
            "correct",
            KEEPERS,
            lambda: methods.correct_method(
                actor=actor,
                method_id=earlier.pk,
                expected_revision=earlier.revision,
                summary=reason,
                reason=reason,
            ),
        ),
        (
            "record evidence with inspected file",
            KEEPERS,
            lambda: methods.record_evidence(
                **current_args,
                kind="verification",
                title=reason,
                report_ref="REF-Q",
                completed_on=today(),
                statement=reason,
                files=[inspect_bytes("report.txt", REPORT)],
            ),
        ),
        (
            "withdraw evidence",
            KEEPERS,
            lambda: methods.withdraw_evidence(
                actor=actor,
                evidence_id=evidence.pk,
                expected_revision=current.revision,
                reason=reason,
            ),
        ),
        (
            "approve",
            APPROVERS,
            lambda: methods.approve_method(**current_args, replaces_shown=earlier.pk),
        ),
        ("retire", KEEPERS, lambda: methods.retire_method(**current_args, reason=reason)),
        (
            "withdraw file",
            KEEPERS,
            lambda: withdraw_attachment(actor=actor, attachment_id=file.pk, reason=reason),
        ),
    )
    # Each call starts with exactly the same unmodified, otherwise eligible records.
    before = register_state()
    for label, roles, call in cases:
        with transaction.atomic():
            if audience in roles:
                call()
                assert register_state() != before, (label, audience)
            else:
                with pytest.raises(PermissionDenied):
                    call()
                assert register_state() == before, (label, audience)
            transaction.set_rollback(True)


@pytest.mark.parametrize("audience", AUDIENCES)
def test_method_evidence_upload_and_file_access_through_the_routes(
    client, reg, make_user, clinic, audience
):
    actor = actor_for(audience, make_user, clinic)
    if actor.is_authenticated:
        client.force_login(actor)
    method = record(reg.keeper, reg.test)
    _, file = record_file(reg, method)
    method.refresh_from_db()
    route = reverse("catalog:evidence-create", args=[method.pk])
    upload = {
        "title": "Synthetic report upload",
        "kind": "verification",
        "report_ref": "REF-Q",
        "statement": "Synthetic statement",
        "completed_on": today().isoformat(),
        "files": SimpleUploadedFile("review.txt", REPORT, content_type="application/octet-stream"),
        "expected_revision": method.revision,
    }
    before = register_state()
    response = client.post(route, upload)
    if audience in KEEPERS:
        assert response.status_code == 302
        new = MethodEvidence.objects.get(title=upload["title"])
        saved = Attachment.objects.get(owner_type="catalog.methodevidence", owner_id=new.pk)
        assert saved.content_type == "text/plain"
        assert saved.uploaded_by_id == actor.pk
        assert bytes(saved.blob.data) == REPORT
    else:
        assert response.status_code == (302 if audience in ("inactive", "anonymous") else 403)
        assert register_state() == before

    read = reverse("attachments:download", args=[file.pk])
    for withdrawn in (False, True):
        if withdrawn:
            withdraw_attachment(actor=reg.keeper, attachment_id=file.pk, reason="Superseded")
        should_read = audience in (KEEPERS if withdrawn else STAFF)
        response = client.get(read)
        if should_read:
            assert response.status_code == 200
            assert response.content == REPORT
            assert readable_attachment(actor, file.pk).pk == file.pk
        elif audience in ("inactive", "anonymous"):
            assert response.status_code == 302
            assert reverse("account_login") in response["Location"]
            with pytest.raises(PermissionDenied):
                readable_attachment(actor, file.pk)
        elif audience == "portal":
            assert response.status_code == 404
            with pytest.raises(Attachment.DoesNotExist):
                readable_attachment(actor, file.pk)
        else:
            assert response.status_code == 403
            with pytest.raises(PermissionDenied):
                readable_attachment(actor, file.pk)
        assert client.post(read).status_code == (
            302 if audience in ("inactive", "anonymous") else 405
        )
        assert bytes(AttachmentBlob.objects.get(pk=file.pk).data) == REPORT

    before = register_state()
    for url in (reverse("catalog:method-list"), reverse("catalog:method-detail", args=[method.pk])):
        response = client.post(url, {"name": "Synthetic edit"})
        expected = (
            200 if audience in STAFF else (302 if audience in ("inactive", "anonymous") else 403)
        )
        assert response.status_code == expected
    assert register_state() == before


def test_evidence_service_reinspects_the_whole_batch_before_committing(reg):
    method = record(reg.keeper, reg.test)
    inspected = inspect_bytes("valid.txt", REPORT)
    # Same harmless text in both files. The second one's name describes a different format.
    wrong_format = replace(inspected, name="report.png")
    before = register_state()
    with pytest.raises(ValidationError):
        add_evidence(reg.keeper, method, files=[inspected, wrong_format])
    assert register_state() == before


@pytest.mark.parametrize("action", ["download", "withdraw"])
def test_deactivation_takes_effect_on_direct_evidence_file_services(reg, action):
    method = record(reg.keeper, reg.test)
    _, file = record_file(reg, method)
    actor = reg.keeper2
    edited = User.objects.get(pk=actor.pk)
    edited.is_active = False
    edited.save(update_fields=["is_active"])
    before = register_state()
    with pytest.raises(PermissionDenied):
        if action == "download":
            readable_attachment(actor, file.pk)
        else:
            withdraw_attachment(actor=actor, attachment_id=file.pk, reason="Superseded")
    assert register_state() == before
