"""A recovered draft never attests to a new file or refreshes a stale order."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.tests.test_premises_kept_typing import kept_token
from accessions.tests.test_views import drawn_value
from accounts.models import KeptDraft
from attachments.models import Attachment
from core.models import AuditEvent
from referrals.models import Referral
from results.tests.conftest import complete, enter
from results.tests.test_review_kept_typing import end_session_and_keep

from .conftest import DATA, NUMBER, receive_file, ship, shown_now
from .test_referrals import VALUE, edit, withdraw

pytestmark = pytest.mark.django_db


def receipt(order):
    return {
        "received_on": laboratory_today().isoformat(),
        "outside_accession": NUMBER,
        "shown": shown_now(order),
        "confirmed": "on",
    }


def report():
    return SimpleUploadedFile("outside.txt", DATA)


def test_file_confirmation_is_one_deliberate_check_and_never_reused(client, cs, second, shipped):
    client.force_login(cs)
    url = reverse("referrals:receive", args=[second.pk])
    for raw in ("no", "off", "yes", "1", "0", "true", ["on", "on"], ["off", "on"]):
        response = client.post(url, dict(receipt(second), files=report(), confirmed=raw))
        assert "confirmed" in response.context["form"].errors
        assert not response.context["form"]["confirmed"].value()
    response = client.post(url, dict(receipt(second), files=report(), outside_accession=""))
    assert "outside_accession" in response.context["form"].errors
    assert not response.context["form"]["confirmed"].value()
    assert not Attachment.objects.exists()
    assert client.post(url, dict(receipt(second), files=report())).status_code == 302


def test_kept_receipt_recovers_its_claim_never_its_file_or_confirmation(
    client, cs, second, shipped, sup
):
    client.force_login(cs)
    url = reverse("referrals:receive", args=[second.pk])
    page = client.get(url)
    values = receipt(second)
    assert drawn_value(page, "shown") == values["shown"]
    end_session_and_keep(client, cs, kept_token(page), dict(values, files="private.txt"))
    kept = KeptDraft.objects.get(user=cs).values
    assert "files" not in kept and "confirmed" not in kept
    ship(sup, second, tracking_number="Changed", reason="Transcription corrected")
    client.force_login(cs)
    page = client.get(url)
    assert NUMBER in page.content.decode()
    assert not page.context["form"]["confirmed"].value()
    assert drawn_value(page, "shown") == values["shown"] != shown_now(second)
    response = client.post(url, dict(values, files=report()))
    assert "changed" in str(response.context["form"].non_field_errors())
    assert not Attachment.objects.exists()


def test_kept_register_edit_uses_the_original_revision(client, sup, outside):
    client.force_login(sup)
    url = reverse("referrals:laboratory-edit", args=[outside.pk])
    page = client.get(url)
    values = {"name": "Edited name", "reason": "Change suggested", "is_active": "on"}
    end_session_and_keep(client, sup, kept_token(page), values)
    current = edit(sup, outside, name="Different laboratory name")
    client.force_login(sup)
    restored = client.get(url)
    revision = drawn_value(restored, "expected_revision")
    assert int(revision) == outside.revision != current.revision
    response = client.post(url, dict(values, expected_revision=revision))
    assert "changed" in str(response.context["form"].non_field_errors())
    current.refresh_from_db()
    assert current.name == "Different laboratory name"


def test_a_kept_selection_cannot_choose_a_renamed_laboratory(
    client, cs, second, sup, outside, assigned
):
    client.force_login(cs)
    url = reverse("referrals:refer", args=[second.pk])
    page = client.get(url)
    values = {"shown": shown_now(second), "laboratory": f"{outside.pk}.1", "reason": "Correct name"}
    end_session_and_keep(client, cs, kept_token(page), values)
    edit(sup, outside, name="Different laboratory name")
    client.force_login(cs)
    restored = client.get(url)
    assert not restored.context["form"]["laboratory"].value()
    assert not drawn_value(restored, "shown")
    response = client.post(
        url,
        {
            "shown": drawn_value(restored, "shown"),
            "laboratory": f"{outside.pk}.2",
            "reason": "Correct name",
        },
    )
    assert response.context["form"].errors
    assert Referral.objects.get() == assigned


@pytest.mark.parametrize("withdrawn", [False, True])
def test_reopen_for_a_changed_source_records_the_move_in_both_histories(
    client, cs, sup, tech, second, received, withdrawn
):
    enter(tech, second, VALUE)
    before = complete(tech, second).revision
    if withdrawn:
        withdraw(sup, second, received)
    else:
        receive_file(sup, second, b"Replacement", reason="Corrected source")
    event = AuditEvent.objects.get(
        object_type="accessions.orderedtest",
        object_id=str(second.pk),
        action="orderedtest.source_changed",
        actor=sup,
    )
    assert event.before == {"status": "complete", "revision": before}
    assert event.after["status"] == "in_progress" and event.after["revision"] == before + 1
    assert event.reason == ("Wrong file" if withdrawn else "Corrected source")
    client.force_login(tech)
    for route in ("accessions:order-detail", "results:order"):
        html = client.get(reverse(route, args=[second.pk])).content.decode()
        assert "Reopened to check a changed report" in html and event.reason in html
