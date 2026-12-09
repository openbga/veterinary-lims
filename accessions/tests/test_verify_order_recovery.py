"""Orders and cancellation drafts returned after an actual middleware inactivity sign-out."""

import re
from datetime import timedelta
from html import unescape

import pytest
from django.db.models.functions import Now
from django.urls import reverse

from accessions.order_forms import SHOWN_STALE
from accessions.order_models import OrderedTest
from accessions.orders import ALREADY_CANCELLED, ORDER_CHANGED, cancel_order
from accessions.specimens import correct_specimen
from accessions.tests.conftest import PASSWORD
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_views import hidden, inputs, order_url, selected_options
from accounts import kept
from accounts.models import AccountSession, KeptDraft
from catalog.lab_tests import update_test
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db(transaction=True)


def drawn_fields(page, *, cancel=False):
    """Submit only what the returned HTML actually selects and displays."""
    fields = {name: hidden(page, name) for name in ("expected_revision", kept.FIELD)}
    reason = "reason" if cancel else "outside_reason"
    content = re.search(rf'<textarea\b[^>]*name="{reason}"[^>]*>(.*?)</textarea>', page, re.S)
    fields[reason] = unescape(content[1].removeprefix("\n"))
    if cancel:
        return fields
    fields["shown"] = hidden(page, "shown")
    fields["other_tests"] = sorted(str(pk) for pk in selected_options(page))
    for name in ("tests", "priority", "requested_by"):
        selected = [
            re.search(r'value="([^"]+)"', tag)[1] for tag in inputs(page, name) if " checked" in tag
        ]
        fields[name] = selected if name == "tests" else selected[0]
    return fields


def submit_after_inactivity(client, user, url, fields):
    row = AccountSession.objects.get(user=user, ended_at__isnull=True)
    AccountSession.objects.filter(pk=row.pk).update(last_active_at=Now() - timedelta(hours=1))
    response = client.post(url, fields, HTTP_REFERER=f"http://testserver{url}")
    assert response.status_code == 302
    assert response["Location"] == reverse("account_login") + "?next=" + url
    row.refresh_from_db()
    assert row.ending == AccountSession.Ending.INACTIVITY and row.ended_at is not None
    assert KeptDraft.objects.filter(session=row, taken_at__isnull=True).exists()
    return response["Location"]


def sign_back_in(client, user, login_url, url):
    response = client.post(login_url, {"login": user.username, "password": PASSWORD})
    assert response.status_code == 302 and response["Location"] == url
    return client.get(response["Location"])


@pytest.mark.parametrize("change", ["specimen", "offered test", "outside test", "unchanged"])
def test_order_recovery_checks_the_original_choices(
    client, cs, sup, specimen, chem, cow_pcr, cbc, change
):
    url = order_url(specimen)
    client.force_login(cs)
    original = drawn_fields(client.get(url).content.decode())
    answers = {
        "tests": [str(chem.pk)],
        "other_tests": sorted([str(cow_pcr.pk), str(cbc.pk)]),
        "outside_reason": "Please run both referral assays on this sample.",
        "priority": "stat",
        "requested_by": "laboratory",
    }
    login_url = submit_after_inactivity(client, cs, url, {**original, **answers})
    assert not OrderedTest.objects.exists()
    if change == "specimen":
        correct_specimen(
            actor=sup,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            containers=2,
            reason="Counted the tubes again.",
        )
    elif change != "unchanged":
        chosen = chem if change == "offered test" else cbc
        update_test(
            actor=sup,
            test_id=chosen.pk,
            expected_revision=chosen.revision,
            name=f"Revised {chosen.name}",
            reason="Updated the assay name.",
        )
    restored = sign_back_in(client, cs, login_url, url)
    assert restored.status_code == 200
    page = restored.content.decode()
    assert "is back in the form" in page
    returned = drawn_fields(page)
    assert {name: returned[name] for name in answers} == answers
    assert returned["expected_revision"] == original["expected_revision"]

    submitted = client.post(url, returned)
    if change == "unchanged":
        assert submitted.status_code == 302
        assert set(
            OrderedTest.objects.values_list(
                "test_id", "outside_reason", "priority", "requested_by", "ordered_by_id"
            )
        ) == {
            (test_id, reason, "stat", "laboratory", cs.pk)
            for test_id, reason in (
                (chem.pk, ""),
                (cow_pcr.pk, answers["outside_reason"]),
                (cbc.pk, answers["outside_reason"]),
            )
        }
    else:
        assert submitted.status_code == 200
        refused = submitted.content.decode()
        assert SHOWN_STALE in refused
        after = drawn_fields(refused)
        assert {name: after[name] for name in answers} == answers
        assert not OrderedTest.objects.exists()
        assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@pytest.mark.parametrize("change", ["open revision", "already cancelled", "unchanged"])
def test_cancel_order_recovery_checks_the_original_order(client, cs, sup, specimen, chem, change):
    (order,) = place(cs, specimen, chem)
    url = reverse("accessions:order-cancel", args=[order.pk])
    client.force_login(cs)
    original = drawn_fields(client.get(url).content.decode(), cancel=True)
    note = "Withdraw the duplicate request for this sample."
    login_url = submit_after_inactivity(client, cs, url, {**original, "reason": note})
    if change == "already cancelled":
        # The only public edit to an order in this round is terminal.
        cancel_order(
            actor=sup,
            order_id=order.pk,
            expected_revision=order.revision,
            reason="Second operator withdrew the request.",
        )
        restored = sign_back_in(client, cs, login_url, url)
        assert restored.status_code == 302
        assert restored["Location"] == reverse("accessions:order-detail", args=[order.pk])
        assert ALREADY_CANCELLED in client.get(restored["Location"]).content.decode()
        order.refresh_from_db()
        assert order.cancelled_by_id == sup.pk and order.cancel_reason != note
        assert AuditEvent.objects.filter(action="orderedtest.cancelled").count() == 1
        return
    if change == "open revision":
        # Model a changed but still cancellable order, to isolate the draft's revision check.
        OrderedTest.objects.filter(pk=order.pk).update(priority="stat", revision=order.revision + 1)
    restored = sign_back_in(client, cs, login_url, url)
    assert restored.status_code == 200
    returned = drawn_fields(restored.content.decode(), cancel=True)
    assert returned["reason"] == note
    assert returned["expected_revision"] == original["expected_revision"]
    submitted = client.post(url, returned)
    order.refresh_from_db()
    if change == "open revision":
        assert submitted.status_code == 200
        refused = submitted.content.decode()
        assert ORDER_CHANGED in refused
        assert drawn_fields(refused, cancel=True)["reason"] == note
        assert (order.status, order.priority) == ("ordered", "stat")
        assert not AuditEvent.objects.filter(action="orderedtest.cancelled").exists()
    else:
        assert submitted.status_code == 302
        assert (order.status, order.cancel_reason, order.cancelled_by_id) == (
            "cancelled",
            note,
            cs.pk,
        )
