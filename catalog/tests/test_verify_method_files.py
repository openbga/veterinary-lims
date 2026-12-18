"""The shared file services use the account in force at the owner decision."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction

from accounts.models import User
from attachments import owners
from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from attachments.services import attach, readable_attachment, withdraw_attachment
from attachments.tests import conftest as attachment_fixtures
from catalog.method_files import LABEL

from . import method_helpers as h

reg = h.reg
pytestmark = pytest.mark.django_db(transaction=True)


def file_for(reg):
    method = h.record(reg.keeper, reg.test)
    item = inspect_bytes("record.txt", b"Synthetic observation.\n")
    evidence = h.add_evidence(reg.keeper, method, files=[item])
    return evidence, Attachment.objects.get(owner_type=LABEL, owner_id=evidence.pk), item


@pytest.mark.parametrize("service", ["read", "withdraw"])
def test_account_is_held_while_file_service_decides_owner_scope(reg, monkeypatch, service):
    _, file, _ = file_for(reg)
    actor = reg.keeper2
    kind = owners.kind_of(LABEL)
    observed = []

    def can_lock_account():
        try:
            with transaction.atomic():
                User.objects.select_for_update(nowait=True).only("pk").get(pk=actor.pk)
        except DatabaseError as exc:
            assert exc.__cause__.sqlstate == "55P03"
            return False
        return True

    def check_owner(current):
        # A second database session checks lock compatibility without changing the
        # account, its roles or its access. No timing threshold determines the result.
        with ThreadPoolExecutor(max_workers=1) as pool:
            observed.append(h.other_thread(pool, can_lock_account).result(60))
        return kind.readable(current)

    monkeypatch.setitem(
        owners.OWNERS, LABEL, owners.OwnerKind(LABEL, check_owner, kind.attachable, kind.page_url)
    )
    with transaction.atomic():
        if service == "read":
            assert readable_attachment(actor, file.pk) == file
        else:
            withdraw_attachment(actor=actor, attachment_id=file.pk, reason="Duplicate worksheet.")
    assert observed == [False], "The account was available FOR UPDATE during the owner decision."


def test_losing_all_roles_invalidates_cached_file_reader(reg):
    _, file, _ = file_for(reg)
    stale = User.objects.prefetch_related("groups").get(pk=reg.keeper2.pk)
    assert list(stale.groups.all())
    with ThreadPoolExecutor(max_workers=1) as pool:
        h.other_thread(pool, lambda: User.objects.get(pk=stale.pk).groups.clear()).result(60)
    assert list(stale.groups.all())
    with pytest.raises(PermissionDenied):
        readable_attachment(stale, file.pk)
    with pytest.raises(PermissionDenied):
        withdraw_attachment(actor=stale, attachment_id=file.pk, reason="Duplicate worksheet.")
    file.refresh_from_db()
    assert file.withdrawn_at is None


def test_evidence_file_window_closes_even_inside_enclosing_transaction(reg):
    with transaction.atomic():
        evidence, original, item = file_for(reg)
        with pytest.raises(PermissionDenied):
            attach(actor=reg.keeper, owner=evidence, files=[item])
    assert list(Attachment.objects.filter(owner_type=LABEL, owner_id=evidence.pk)) == [original]


def test_legacy_file_owner_uses_current_uploader_account(reg, clinic, monkeypatch):
    actor = User.objects.prefetch_related("groups").get(pk=reg.keeper2.pk)
    label = owners.label_of(clinic)
    monkeypatch.setitem(
        owners.OWNERS,
        label,
        owners.OwnerKind(
            label,
            attachment_fixtures._clients_readable,
            attachment_fixtures._clients_attachable,
            lambda record, user: "/",
        ),
    )
    item = inspect_bytes("worksheet.txt", b"Synthetic worksheet.\n")
    with transaction.atomic():
        (original,) = attach(actor=actor, owner=clinic, files=[item])

    def deactivate():
        current = User.objects.get(pk=actor.pk)
        current.is_active = False
        current.save(update_fields=["is_active"])

    with ThreadPoolExecutor(max_workers=1) as pool:
        h.other_thread(pool, deactivate).result(60)
    assert actor.is_active
    with pytest.raises(PermissionDenied), transaction.atomic():
        attach(actor=actor, owner=clinic, files=[item])
    assert list(Attachment.objects.filter(owner_type=label, owner_id=clinic.pk)) == [original]
