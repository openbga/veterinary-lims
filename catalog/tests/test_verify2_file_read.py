"""The account used by a direct read, with and without a caller-owned transaction."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

import pytest
from django.core.exceptions import PermissionDenied
from django.db import OperationalError, connection, transaction
from django.urls import reverse

from accounts.acting import close_access
from accounts.models import User
from attachments import owners
from attachments import views as file_views
from attachments.services import readable_attachment
from catalog.method_files import LABEL

from . import method_helpers as h
from .test_verify_method_files import file_for

reg = h.reg
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("caller_transaction", [False, True], ids=["direct", "atomic"])
@pytest.mark.parametrize("access_change", [False, True], ids=["exclusive-row", "access-change"])
def test_account_is_held_through_the_direct_file_decision(
    reg, monkeypatch, caller_transaction, access_change
):
    _, file, _ = file_for(reg)
    account = reg.keeper2
    kind = owners.kind_of(LABEL)
    lock_results = []

    def account_lock_available():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                if access_change:
                    # The lock pair User.save takes for is_active. Acquire only the locks.
                    cursor.execute("SET LOCAL lock_timeout = '500ms'")
                    close_access([account.pk])
                User.objects.select_for_update(no_key=access_change, nowait=True).only("pk").get(
                    pk=account.pk
                )
        except OperationalError as exc:
            assert exc.__cause__.sqlstate == "55P03"
            return False
        return True

    def observe(current):
        with ThreadPoolExecutor(max_workers=1) as pool:
            lock_results.append(h.other_thread(pool, account_lock_available).result(timeout=60))
        return kind.readable(current)

    monkeypatch.setitem(
        owners.OWNERS, LABEL, owners.OwnerKind(LABEL, observe, kind.attachable, kind.page_url)
    )
    assert connection.get_autocommit()
    with transaction.atomic() if caller_transaction else nullcontext():
        assert readable_attachment(account, file.pk) == file
    assert lock_results == [False], (
        "Another connection obtained the competing account lock during the decision."
    )


@pytest.mark.parametrize("change", ["deactivate", "remove-roles"])
@pytest.mark.parametrize("caller_transaction", [False, True], ids=["direct", "atomic"])
def test_direct_file_read_honors_preceding_committed_account_change(
    reg, change, caller_transaction
):
    _, file, _ = file_for(reg)
    stale = User.objects.prefetch_related("groups").get(pk=reg.keeper2.pk)
    assert stale.is_active and list(stale.groups.all())

    def update_account():
        user = User.objects.get(pk=stale.pk)
        if change == "deactivate":
            user.is_active = False
            user.save(update_fields=["is_active"])
        else:
            user.groups.clear()

    with transaction.atomic() if caller_transaction else nullcontext():
        with ThreadPoolExecutor(max_workers=1) as pool:
            h.other_thread(pool, update_account).result(timeout=60)
        with pytest.raises(PermissionDenied):
            readable_attachment(stale, file.pk)


@pytest.mark.parametrize("change", ["deactivate", "remove-roles"])
def test_a_download_discloses_nothing_if_access_changes_before_the_account_lock(
    reg, client, monkeypatch, change
):
    _, attachment, _ = file_for(reg)
    client.force_login(reg.keeper2)
    read_account = file_views.reading_account

    def revoke():
        user = User.objects.get(pk=reg.keeper2.pk)
        if change == "deactivate":
            user.is_active = False
            user.save(update_fields=["is_active"])
        else:
            user.groups.clear()

    def read_then_change(request):
        account = read_account(request)
        with ThreadPoolExecutor(max_workers=1) as pool:
            h.other_thread(pool, revoke).result(timeout=60)
        return account

    def refuse_read(attachment):
        pytest.fail("No file bytes may be read after a concurrent account change.")

    monkeypatch.setattr(file_views, "reading_account", read_then_change)
    monkeypatch.setattr(file_views, "file_bytes", refuse_read)
    response = client.get(reverse("attachments:download", args=[attachment.pk]))
    assert response.status_code == 404
    assert "Content-Disposition" not in response
