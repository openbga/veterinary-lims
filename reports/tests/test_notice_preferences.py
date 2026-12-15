"""A portal account's email choice is an audited, stale-safe domain change."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.urls import reverse

from accounts import security_notices
from accounts.models import User
from core.concurrency import record_token
from core.models import AuditEvent, UserPreference
from jobs.models import Notice, NoticeStatus
from reports import notice_preferences
from reports.models import ReportNoticePreference

URL = "portal_reports:preferences"


@pytest.fixture
def portal(make_user, clinic):
    return make_user("preference-owner", client=clinic)


def current(client):
    page = client.get(reverse(URL))
    assert page.status_code == 200
    return page.context["form"]


def test_can_turn_off_then_on_even_without_a_grant_and_cannot_change_another_account(
    client,
    portal,
    make_user,
    other,
):
    client.force_login(portal)
    form = current(client)
    assert form["enabled"].value() is True and not ReportNoticePreference.objects.exists()
    original = form["original_state"].value()
    elsewhere = make_user("elsewhere", client=other)
    other_token = record_token(notice_preferences.preference(elsewhere))
    for data in ({}, {"original_state": other_token}, {"original_state": "forged"}):
        refused = client.post(reverse(URL), data)
        assert refused.status_code == 200 and refused.context["form"].errors
    assert not ReportNoticePreference.objects.exists()
    unchanged = client.post(reverse(URL), {"enabled": "on", "original_state": original})
    assert "Change your email preference before saving" in str(unchanged.context["form"].errors)
    assert not ReportNoticePreference.objects.exists()

    saved = client.post(reverse(URL), {"original_state": original, "user": elsewhere.pk})
    assert saved.status_code == 302 and saved.url == reverse("portal:home")
    choice = ReportNoticePreference.objects.get()
    assert choice.user_id == portal.pk and choice.enabled is False
    event = AuditEvent.objects.get(action="reportnoticepreference.changed")
    assert event.object_id == str(portal.pk) and event.actor_id == portal.pk
    assert event.before == {"enabled": True, "revision": 0}
    assert event.after == {"enabled": False, "revision": 1}
    assert not UserPreference.objects.filter(user=portal).exists()
    assert notice_preferences.preference(elsewhere).enabled

    stale = client.post(reverse(URL), {"original_state": original, "enabled": "on"})
    assert "changed after you opened it" in str(stale.context["form"].errors)
    assert stale.context["form"]["enabled"].value() is True
    updated = current(client)
    assert updated["enabled"].value() is False
    saved = client.post(
        reverse(URL), {"original_state": updated["original_state"].value(), "enabled": "on"}
    )
    assert saved.status_code == 302 and current(client)["enabled"].value() is True
    assert AuditEvent.objects.filter(action=event.action).count() == 2
    # The checkbox has come full circle. An old page is still stale.
    stale = client.post(reverse(URL), {"original_state": original})
    assert "changed after you opened it" in str(stale.context["form"].errors)
    assert ReportNoticePreference.objects.get().revision == 2


def test_refuses_staff_inactive_and_missing_actor(client, portal, releaser):
    assert client.get(reverse(URL)).status_code == 302
    client.force_login(releaser)
    assert client.get(reverse(URL)).status_code == 403
    assert client.post(reverse(URL), {}).status_code == 403
    User.objects.filter(pk=portal.pk).update(is_active=False)
    for actor in (None, releaser, portal):
        with pytest.raises(PermissionDenied):
            notice_preferences.save(actor=actor, enabled=False, expected_state="stale")
    assert not ReportNoticePreference.objects.exists()


def test_audit_failure_rolls_back_choice_and_security_notices_do_not_consult_it(
    portal,
    settings,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    expected = record_token(notice_preferences.preference(portal))
    with patch.object(notice_preferences, "record_event", side_effect=RuntimeError("stop")):
        with pytest.raises(RuntimeError, match="stop"):
            notice_preferences.save(actor=portal, enabled=False, expected_state=expected)
    assert not ReportNoticePreference.objects.exists()
    notice_preferences.save(actor=portal, enabled=False, expected_state=expected)
    # Neither account opt-out nor a report-specific demo check applies to security mail.
    with (
        patch("reports.notices.demonstration", side_effect=AssertionError("report check")),
        django_capture_on_commit_callbacks(execute=True),
    ):
        security_notices.record(portal, [security_notices.CODES_REPLACED], by="self")
    assert Notice.objects.get().status == NoticeStatus.SENT
    assert [m.to for m in mailoutbox] == [[portal.email]]


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_changes_only_commit_once(portal):
    expected = record_token(notice_preferences.preference(portal))

    def choose():
        try:
            notice_preferences.save(actor=portal, enabled=False, expected_state=expected)
            return "saved"
        except ValidationError as exc:
            assert "changed after you opened it" in str(exc)
            return "stale"
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(choose) for _ in range(2)]
        assert sorted(f.result(timeout=15) for f in futures) == ["saved", "stale"]
    assert ReportNoticePreference.objects.get().revision == 1
    assert AuditEvent.objects.filter(action="reportnoticepreference.changed").count() == 1
