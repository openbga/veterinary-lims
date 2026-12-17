"""History and revocation are available even when a person can no longer connect."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assistants.base import record
from assistants.models import Activity, Connection
from clients.models import Client as Organization
from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db


@pytest.fixture
def rows(request):
    def make(username, name):
        user = User.objects.create_user(username, f"{username}@example.invalid", PASSWORD)
        return Connection.objects.create(
            client_name=name,
            client_id=username,
            user=user,
            tools=["whoami"],
            redirect_uri="https://reader.example/finish",
            resource="https://lab.example/mcp",
            approved_at=timezone.now() - timedelta(days=getattr(request, "param", 0)),
            expires_at=timezone.now() + timedelta(days=30),
        )

    return make("first", "Alpha reader"), make("second", "Beta reader")


def path(view, row):
    return reverse("assistants:" + view, args=(row.pk,))


def test_only_own_connections_and_ends_are_idempotent(client, rows):
    own, other = rows
    client.force_login(own.user)
    response = client.get(reverse("assistants:connections"))
    assert own.client_name in response.text and other.client_name not in response.text
    assert client.get(reverse("assistants:all-connections")).status_code == 403
    assert client.get(path("end", other)).status_code == 403
    assert client.post(path("end", other), {"reason": "Example"}).status_code == 403
    assert client.post(path("disconnect", other)).status_code == 404
    assert client.get(path("disconnect", own)).status_code == 405
    for _ in range(2):
        assert client.post(path("disconnect", own)).url == reverse("assistants:connections")
    own.refresh_from_db()
    assert own.ended_at and own.ended_by == own.user
    event = Activity.objects.get()
    assert event.action == Activity.Action.ENDED and event.actor == event.account == own.user


@pytest.mark.confirmation
def test_admin_needs_both_confirmation_and_reason(client, rows):
    admin, other = rows
    admin.user.groups.add(Group.objects.get_or_create(name="admin")[0])
    client.force_login(admin.user)
    page = client.get(reverse("assistants:all-connections"), {"q": "second"})
    assert other.client_name in page.text and admin.client_name not in page.text
    url = path("end", other)
    confirmation = client.get(url)
    assert other.user.username in confirmation.text
    assert "Enter your password" in client.post(url, {"reason": "Review"}).text
    assert "This field is required" in client.post(url, {"confirm_password": PASSWORD}).text
    assert not Activity.objects.exists()
    assert client.post(url, {"reason": "Retiring this assistant"}).url == reverse(
        "assistants:all-connections"
    )
    other.refresh_from_db()
    assert other.ended_by == admin.user and other.end_reason == "Retiring this assistant"
    event = Activity.objects.get()
    assert event.actor == admin.user and event.account == other.user


@pytest.mark.parametrize("rows", [8], indirect=True)
def test_history_includes_early_idle_expiry(client, rows):
    own, _ = rows
    client.force_login(own.user)
    page = client.get(reverse("assistants:connections"))
    assert "Expired" in page.text and path("disconnect", own) not in page.text
    assert page.context["page_obj"][0].until == own.approved_at + timedelta(days=7)


def test_activity_lists_and_exports_by_person_assistant_and_date(client, rows):
    own, other = rows
    admin = User.objects.create_user("lead", "lead@example.invalid", PASSWORD)
    admin.groups.add(Group.objects.get_or_create(name="admin")[0])
    client.force_login(own.user)
    client.post(path("disconnect", own))
    with transaction.atomic():
        record(Activity.Action.CALL, connection=other, operation="whoami")
        record(Activity.Action.CALL, connection=other, operation="=cmd", outcome="denied")
    url = reverse("assistants:activity")
    assert client.get(url).status_code == 403
    client.force_login(admin)
    page = client.get(url, {"person": "second"})
    assert page.status_code == 200
    assert "Beta reader" in page.text and "Alpha reader" not in page.text
    assert len(page.context["page_obj"]) == 2
    assert len(client.get(url, {"assistant": "alpha"}).context["page_obj"]) == 1
    today = timezone.localdate()
    assert not client.get(url, {"date_to": today - timedelta(days=1)}).context["page_obj"]
    assert len(client.get(url, {"date_from": today, "date_to": today}).context["page_obj"]) == 3
    assert (
        client.get(url, {"date_from": today, "date_to": today - timedelta(days=1)})
        .context["filter_form"]
        .errors
    )
    export = client.get(url, {"person": "second", "format": "csv"})
    assert export["Content-Type"] == "text/csv; charset=utf-8"
    assert export["Content-Disposition"].startswith('attachment; filename="assistant-activity-')
    lines = export.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Time,Account,Account kind,Assistant,Connection,Event")
    assert len(lines) == 3 and all(",second,Staff,Beta reader," in line for line in lines[1:])
    assert ",'=cmd,,,,Refused," in export.content.decode("utf-8-sig")
    ended = client.get(url, {"action": "ended", "format": "csv"}).content.decode("utf-8-sig")
    assert ",first,Staff,Alpha reader," in ended and ",first," in ended.splitlines()[1]


def test_portal_account_sees_and_ends_its_own_connection(client):
    organization = Organization.objects.create(name="Example clinic")
    portal = User.objects.create_user("portal", "portal@example.invalid", client=organization)
    row = Connection.objects.create(
        client_name="Clinic reader",
        client_id="clinic",
        user=portal,
        tools=["whoami"],
        redirect_uri="https://reader.example/finish",
        resource="https://lab.example/mcp",
        expires_at=timezone.now() + timedelta(days=30),
    )
    client.force_login(portal)
    page = client.get(reverse("assistants:connections"))
    assert page.status_code == 200 and "Clinic reader" in page.text
    assert client.post(path("disconnect", row)).status_code == 302
    row.refresh_from_db()
    assert row.ended_at and row.ended_by == portal
