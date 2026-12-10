"""Real session expiry and competing writes while each setting form is open or being drawn."""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from django.db import connections
from django.db.models.functions import Now
from django.urls import reverse

from accounts import kept, sessions
from accounts.models import AccountSession
from accounts.tests.conftest import PASSWORD
from catalog.models import Section, Test
from core.models import AuditEvent
from turnaround import services, views
from turnaround.tests.test_pages import member, url

pytestmark = pytest.mark.django_db(transaction=True)


def sign_in(client, user, address=None):
    response = client.post(
        address or reverse("account_login"), {"login": user.username, "password": PASSWORD}
    )
    assert response.status_code == 302
    return response.url


def setting(kind, actor):
    if kind == "weekdays":
        return (
            url(kind),
            {"weekdays": ["1", "4"], "reason": "Typed week"},
            {"weekdays": ["0", "5"], "reason": "Another schedule"},
        )
    if kind == "target-edit":
        section = Section.objects.create(code="XSEC", name="Example section")
        test = Test.objects.create(code="XTEST", name="Example test", section=section)
        return (
            url(kind, test.pk),
            {"business_days": "7", "reason": "Typed target"},
            {"business_days": "3", "reason": "Another target"},
        )
    first = {"day": "2026-12-21", "name": "Typed closure"}
    if kind == "holiday-create":
        return url(kind), first, {**first, "name": "Another closure"}
    row = services.save_holiday(actor=actor, name="Example closure", day=date(2026, 12, 20))
    return (
        url(kind, row.pk),
        {**first, "reason": "Typed retirement"},
        {"day": "2026-12-22", "name": "Another closure", "active": "on", "reason": "Another date"},
    )


def values(form, names):
    return {key: form[key].value() for key in names}


def hidden(response, name):
    match = re.search(rf'<input[^>]*name="{name}"[^>]*value="([^"]+)"', response.content.decode())
    assert match, name
    return match[1]


@pytest.mark.parametrize("kind", ["weekdays", "target-edit", "holiday-create", "holiday-edit"])
def test_expired_session_restores_typing_and_refuses_intervening_change(client, kind):
    actor = member("first-keeper", "supervisor")
    actor.set_password(PASSWORD)
    actor.save()
    other = member("second-keeper", "supervisor")
    address, typed, changed = setting(kind, actor)
    sign_in(client, actor)
    page = client.get(address)
    original = page.context["form"]
    if "expected_revision" in original.fields:
        typed["expected_revision"] = original["expected_revision"].value()
        changed["expected_revision"] = typed["expected_revision"]
    session = client.session[sessions.SESSION_KEY]
    AccountSession.objects.filter(pk=session).update(
        started_at=Now() - timedelta(hours=2), last_active_at=Now() - timedelta(hours=1)
    )
    expired = client.post(address, {**typed, kept.FIELD: hidden(page, kept.FIELD)})
    assert expired.status_code == 302
    assert AccountSession.objects.get(pk=session).ending == AccountSession.Ending.INACTIVITY

    from django.test import Client

    second_browser = Client()
    second_browser.force_login(other)
    assert second_browser.post(address, changed).status_code == 302
    assert sign_in(client, actor, expired.url) == address
    restored = client.get(address)
    assert "is back in the form" in restored.content.decode()
    form = restored.context["form"]
    posted = values(form, typed)
    if "expected_revision" in typed:
        assert "This record changed after you typed it" in restored.content.decode()
        assert str(posted.pop("expected_revision")) == str(typed["expected_revision"])
    for key, value in posted.items():
        assert value == typed[key]
    if kind == "holiday-edit":
        assert not form["active"].value()  # an unchecked retirement was given back
    count = AuditEvent.objects.filter(action__startswith="turnaround.").count()
    result = client.post(address, values(form, typed))
    error = (
        "An active holiday already uses this date."
        if kind == "holiday-create"
        else services.CHANGED
    )
    assert result.status_code == 200 and error in result.content.decode()
    assert AuditEvent.objects.filter(action__startswith="turnaround.").count() == count
    for key, value in posted.items():
        assert result.context["form"][key].value() == value


@pytest.mark.parametrize("kind", ["weekdays", "target-edit", "holiday-edit"])
def test_revision_and_values_match_despite_commit_while_drawing(client, kind, monkeypatch):
    from django.test import Client

    reader = member("reading-keeper", "supervisor")
    writer = member("writing-keeper", "supervisor")
    address, _, changed = setting(kind, reader)
    client.force_login(reader)
    page = client.get(address)
    initial = values(page.context["form"], changed.keys() | {"expected_revision"})
    changed["expected_revision"] = initial["expected_revision"]
    render = views.render

    def write():
        try:
            peer = Client()
            peer.force_login(writer)
            assert peer.post(address, changed).status_code == 302
        finally:
            connections.close_all()

    def commit_during_render(request, template, context):
        if request.user.pk == reader.pk:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(write).result(timeout=30)
        return render(request, template, context)

    with monkeypatch.context() as patch:
        patch.setattr(views, "render", commit_during_render)
        during = client.get(address)
    assert values(during.context["form"], initial) == initial
    fresh = client.get(address).context["form"]
    assert fresh["expected_revision"].value() == initial["expected_revision"] + 1
    assert values(fresh, initial) != initial
