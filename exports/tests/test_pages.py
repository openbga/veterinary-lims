"""Request-level access, audit, stale confirmation, list and form regressions."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.concurrency import record_token
from core.models import AccessRecord, AuditEvent
from exports import outbox, services
from exports.models import Dispatch, Handoff, Target
from jobs.tests.test_pages import main
from reports.tests.conftest import finish, release

from .test_dispatch import _edit


def route(name, obj=None):
    return reverse("exports:" + name, args=[obj.pk] if obj else [])


@pytest.fixture
def signed_in(client, administrator):
    client.force_login(administrator)
    return client


def test_every_read_and_submission_requires_active_administrator(
    client, queued, enabled, administrator, make_user, clinic
):
    assert outbox.attempt(queued.pk) == "handed_off"
    urls = [
        route("outbox"),
        route("targets"),
        route("target", enabled),
        route("detail", queued),
        route("maps", queued),
        route("download", queued),
    ]
    forms = [route("target-create"), route("target-edit", enabled), route("resend", queued)]
    for url in urls + forms:
        assert "/accounts/login/" in client.get(url)["Location"]
    accounts = [
        make_user("supervisor", "supervisor"),
        make_user("owner", is_superuser=True, is_staff=True),
        make_user("portal-exports", client=clinic),
    ]
    for account in accounts:
        client.force_login(account)
        for url in urls + forms:
            assert client.get(url).status_code == 403
        for url in forms:
            assert client.post(url, {}).status_code == 403
    assert not AccessRecord.objects.filter(object_type__startswith="exports.").exists()
    client.force_login(administrator)
    for url in urls:
        assert client.post(url, {}).status_code == 405
    shown = client.get(route("resend", queued)).context["form"].initial["shown"]
    administrator.groups.clear()
    assert (
        client.post(route("resend", queued), {"shown": shown, "reason": "Review"}).status_code
        == 403
    )
    assert client.get(route("maps", queued)).status_code == 403
    assert client.get(route("download", queued)).status_code == 403
    assert Dispatch.objects.count() == 1


def test_private_files_and_read_history_after_disabling(
    signed_in, administrator, queued, enabled, monkeypatch
):
    detail = route("detail", queued)
    report = route("download", queued)
    maps = route("maps", queued)
    assert "Wait for this dispatch" in main(signed_in.get(detail))
    assert signed_in.get(report).status_code == signed_in.get(maps).status_code == 404
    assert outbox.attempt(queued.pk) == "handed_off"
    _edit(enabled, administrator)
    page = main(signed_in.get(detail))
    assert "Target disabled" in page and "Local receipt" in page
    assert "Earlier revision" in main(signed_in.get(route("target", enabled)))
    for path, data, part in [
        (report, queued.export.payload, "report"),
        (maps, queued.export.maps, "maps"),
    ]:
        response = signed_in.get(path)
        assert response.status_code == 200 and response.content == data
        assert response["Content-Type"] == "application/json"
        assert (
            response["Content-Disposition"]
            == f'attachment; filename="dispatch-{queued.pk}-{part}.json"'
        )
        assert {"private", "no-store"} <= set(response["Cache-Control"].split(", "))
        assert response["X-Content-Type-Options"] == "nosniff"
        assert "sandbox" in response["Content-Security-Policy"]
        assert signed_in.head(path).status_code == 405
    receipt = Handoff.objects.get()
    records = AccessRecord.objects.filter(account=administrator, capacity="laboratory")
    assert records.filter(
        kind="history", object_type="exports.target", object_id=enabled.pk
    ).exists()
    assert (
        records.filter(kind="history", object_type="exports.dispatch", object_id=queued.pk).count()
        == 2
    )
    assert (
        records.filter(kind="file", object_type="exports.handoff", object_id=receipt.pk).count()
        == 2
    )
    monkeypatch.setattr(services, "digest", lambda data: "0" * 64)
    assert signed_in.get(report).status_code == signed_in.get(maps).status_code == 404
    assert "Download JSON" not in main(signed_in.get(detail))
    assert records.filter(kind="file").count() == 2


def test_forms_require_a_change_reason_preserve_errors_and_refuse_stale_revision(
    signed_in, administrator
):
    create = route("target-create")
    assert "No targets yet" in main(signed_in.get(route("targets")))
    assert signed_in.post(reverse("exports:target-edit", args=[0]), {}).status_code == 404
    assert "No dispatches yet" in main(signed_in.get(route("outbox")))
    data = {"code": "west", "system": "Example codes"}
    assert signed_in.post(create, data).status_code == 302
    original = Target.objects.get()
    assert not original.enabled and original.code == "WEST"
    repeated = signed_in.post(create, data)
    assert "code" in repeated.context["form"].errors
    assert repeated.context["form"]["system"].value() == data["system"]
    edit = route("target-edit", original)
    data.update(code="CHANGED", enabled="on", reason="  ", original_state=record_token(original))
    assert "reason" in signed_in.post(edit, data).context["form"].errors
    data["reason"] = "Enable future handoffs"
    assert signed_in.post(edit, data).status_code == 302
    current = Target.objects.get(revision=2)
    assert current.enabled and current.code == original.code
    event = AuditEvent.objects.get(action="export.target_revised")
    assert event.actor == administrator and event.reason == data["reason"]
    assert not event.before["enabled"] and event.after["enabled"]
    stale = signed_in.post(edit, data)
    assert stale.status_code == 200 and stale.context["stale"]
    assert not signed_in.get(route("target", original)).context["object"].enabled
    assert list(signed_in.get(route("targets")).context["page_obj"]) == [current]
    assert Target.objects.count() == 2


def test_resend_confirmation_requires_reopening_after_new_release(
    signed_in, queued, second, tech, releaser, accession
):
    outbox.attempt(queued.pk)
    url = route("resend", queued)
    data = {"shown": signed_in.get(url).context["form"].initial["shown"], "reason": "Local copy"}
    finish(second, tech, releaser)
    current = release(releaser, accession).version
    stale = signed_in.post(url, data)
    assert "record changed" in main(stale) and current.code in main(stale)
    assert stale.context["form"]["reason"].value() == "Local copy"
    fresh = signed_in.get(url)
    assert "A resend uses the earlier version" in main(fresh)
    data["shown"] = fresh.context["form"].initial["shown"]
    assert signed_in.post(url, data).status_code == 302
    assert "already follows" in main(signed_in.post(url, data))
    assert Dispatch.objects.filter(previous=queued).count() == 1
    assert AuditEvent.objects.get(action="export.resent").reason == data["reason"]


def test_list_budget_filter_sort_and_paging(
    administrator, signed_in, reviewed_order, releaser, accession
):
    for n in range(26):
        services.create_target(
            actor=administrator, code=f"T{n:03}", system="Example codes", enabled=True
        )
    version = release(releaser, accession).version
    url = route("outbox")
    with CaptureQueriesContext(connection) as queries:
        response = signed_in.get(url, {"sort": "target", "status": "waiting"})
    # One count and one page, including current version labels. Account and
    # navigation queries are shared with every application page.
    assert len([q for q in queries if 'FROM "exports_' in q["sql"]]) == 2
    assert not any(
        field in q["sql"]
        for q in queries
        for field in ('."payload"', '."maps"', '."pdf"', '"reports_reportversion"."content"')
    )
    assert len(response.context["page_obj"]) == 25
    second = signed_in.get(url, {"sort": "target", "page": 2}).context["page_obj"]
    assert [row.export.target.code for row in second] == ["T025"]
    assert signed_in.get(url, {"q": version.code}).context["page_obj"].paginator.count == 26
    assert signed_in.get(url, {"q": "t015"}).context["page_obj"].paginator.count == 1
    for status in ("failed", "invalid"):
        assert not signed_in.get(url, {"status": status}).context["page_obj"]


def test_the_history_order_is_offered_saved_and_honoured_on_a_target_page(
    client, enabled, administrator
):
    """exports/_history.html is included with `only`: it passes the request and CSRF token, so
    the Order form posts with its token and the saved order applies to the page."""
    import re

    from django.test import Client

    from core import history
    from core.models import UserPreference

    _edit(enabled, administrator)
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(administrator)
    page = browser.get(route("target", enabled)).content.decode()
    form = re.search(r"<form[^>]*data-vr-history-order[^>]*>.*?</form>", page, re.S).group(0)
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', form).group(1)
    assert f'name="next" value="{route("target", enabled)}#history-heading"' in form
    assert 'data-vr-history="newest"' in page
    saved = browser.post(
        reverse("history-order"),
        {"csrfmiddlewaretoken": token, "order": "oldest"},
        headers={"X-Requested-With": "fetch"},
    )
    assert saved.status_code == 204
    assert (
        UserPreference.objects.get(user=administrator, key=history.ORDER_KEY).value
        == history.OLDEST
    )
    page = browser.get(route("target", enabled)).content.decode()
    assert 'data-vr-history="oldest"' in page
    assert re.search(r'<option value="oldest" selected\s*>Oldest first</option>', page)
