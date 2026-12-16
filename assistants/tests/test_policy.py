"""Assistant access is off until an administrator makes an audited choice."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from assistants import base, policy
from assistants.models import Activity, Client, Connection, Policy
from clients.models import Client as Organization
from core.models import AuditEvent

pytestmark = pytest.mark.django_db

HOST = "assistant.example"
ID = f"https://{HOST}/client.json"
CALLBACK = f"https://{HOST}/return"
REASON = "Review of the service for the support team"
REGISTRATION = {
    "name": "Example reader",
    "client_id": ID,
    "redirect_uris": [CALLBACK],
    "is_active": True,
}
POST = {
    "is_enabled": "on",
    "roles": ["technologist"],
    "lifetime_days": "90",
    "idle_days": "30",
    "calls_per_minute": "1",
    "metadata_hosts": "Assistant.example\nassistant.example",
    "expected_revision": 0,
    "reason": REASON,
}


def account(name, role=None, **kwargs):
    user = User.objects.create_user(name, f"{name}@example.invalid", **kwargs)
    if role:
        user.groups.add(Group.objects.get_or_create(name=role)[0])
    return user


@pytest.fixture
def admin():
    return account("owner", "admin")


def update(admin, **changes):
    old = base.current_policy()
    return policy.save_policy(
        actor=admin,
        expected_revision=old.revision,
        reason=REASON,
        new={**policy.values(old, policy.POLICY_FIELDS), **changes},
    )


def register(admin, client=None, **changes):
    before = policy.values(client, policy.CLIENT_FIELDS) if client else REGISTRATION
    policy.save_client(
        actor=admin,
        pk=client.pk if client else None,
        expected_revision=client.revision if client else 0,
        reason=REASON,
        new={**before, **changes},
    )
    return Client.objects.get(client_id=before["client_id"])


def connect(user, registration=None, **kwargs):
    values = {
        "client_id": ID,
        "client_name": REGISTRATION["name"],
        "resource": "https://lab.example/mcp",
        "redirect_uri": CALLBACK,
        "expires_at": timezone.now() + timedelta(days=30),
    }
    return Connection.objects.create(user=user, registration=registration, **values | kwargs)


def test_removing_audience_then_host_then_switch_ends_only_affected_connections(admin):
    update(
        admin,
        is_enabled=True,
        roles=["admin", "technologist"],
        allow_portal=True,
        metadata_hosts=[HOST],
    )
    tech = account("lab", "technologist")
    portal = account("customer", client=Organization.objects.create(name="Sample"))
    for user in (admin, tech, portal):
        connect(user)
    update(admin, roles=["admin"], allow_portal=False)
    assert list(Connection.objects.filter(ended_at=None).values_list("user", flat=True)) == [
        admin.pk
    ]
    update(admin, metadata_hosts=[])
    assert not Connection.objects.filter(ended_at=None).exists()
    registered = register(admin)
    connect(admin, registered)
    update(admin, is_enabled=False)
    update(admin, is_enabled=True)
    assert Connection.objects.filter(ended_by=admin, end_reason=REASON).count() == 4
    assert Activity.objects.filter(actor=admin, action=Activity.Action.ENDED).count() == 4


def test_longer_limits_do_not_revive_inactive_connections(admin):
    update(admin, is_enabled=True, roles=["admin"], metadata_hosts=[HOST])
    stale = connect(admin, approved_at=timezone.now() - timedelta(days=8))
    fresh = connect(admin)
    update(admin, idle_days=14)
    assert Connection.objects.get(pk=stale.pk).ended_at
    assert not Connection.objects.get(pk=fresh.pk).ended_at


def test_registration_ends_connections_it_no_longer_allows(admin):
    update(admin, is_enabled=True, roles=["admin"], metadata_hosts=[HOST])
    old = connect(admin)
    manual = register(admin)
    assert Connection.objects.get(pk=old.pk).ended_at
    actor = account("second", "admin")
    kept = connect(admin, manual)
    manual = register(actor, manual, redirect_uris=[CALLBACK, "https://example.org/new"])
    assert not Connection.objects.get(pk=kept.pk).ended_at
    change = AuditEvent.objects.filter(action=policy.CLIENT_ACTION).last()
    assert change.before["redirect_uris"] == [CALLBACK] and change.actor == actor
    assert change.reason == REASON and base.current_policy().changed_by == admin
    manual = register(actor, manual, redirect_uris=["https://example.org/new"])
    assert Connection.objects.get(pk=kept.pk).ended_by == actor
    renamed = connect(admin, manual, redirect_uri="https://example.org/new")
    manual = register(actor, manual, name="Another name")
    assert Connection.objects.get(pk=renamed.pk).ended_at
    with pytest.raises(ValidationError):
        register(actor, manual, client_id="different")


def test_administrator_and_expected_revision_rechecked_under_lock(admin):
    register(admin)
    with pytest.raises(ValidationError, match="changed while"):
        policy.save_policy(actor=admin, expected_revision=0, new={}, reason=REASON)
    admin.groups.clear()
    with pytest.raises(PermissionDenied):
        update(admin, is_enabled=True)
    with pytest.raises(PermissionDenied):
        register(admin, client_id="another")


def test_failed_audit_rolls_back_every_end(admin, monkeypatch):
    update(admin, is_enabled=True, roles=["admin"], metadata_hosts=[HOST])
    connect(admin)

    def refuse(**kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(policy, "record_event", refuse)
    with pytest.raises(RuntimeError, match="audit unavailable"):
        update(admin, is_enabled=False)
    assert base.current_policy().is_enabled
    assert not Connection.objects.get().ended_at
    assert not Activity.objects.exists()


@pytest.mark.confirmation
def test_settings_defaults_confirmation_bounds_and_stale_edit(admin, client):
    password = "test-confirm-policy"
    admin.set_password(password)
    admin.save(update_fields=["password"])
    client.force_login(admin)
    overview = reverse("assistants:settings")
    edit = reverse("assistants:edit")
    response = client.get(overview)
    assert response.status_code == 200 and not Policy.objects.exists()
    shown = response.context["settings"]
    assert not (shown.is_enabled or shown.allow_portal or shown.roles or shown.metadata_hosts)
    assert (shown.lifetime_days, shown.idle_days, shown.calls_per_minute) == (30, 7, 60)
    assert "confirm_password" in client.post(edit, POST).context["form"].errors
    assert not Policy.objects.exists()
    invalid = {
        **POST,
        "confirm_password": password,
        "roles": ["invalid"],
        "idle_days": 31,
        "lifetime_days": 91,
        "calls_per_minute": 0,
        "reason": " ",
    }
    assert set(client.post(edit, invalid).context["form"].errors) == {
        "roles",
        "idle_days",
        "lifetime_days",
        "calls_per_minute",
        "reason",
    }
    assert (
        "metadata_hosts"
        in client.post(edit, {**POST, "metadata_hosts": "*.example"}).context["form"].errors
    )
    assert not Policy.objects.exists()
    assert client.post(edit, POST).url == overview
    stored = Policy.objects.get()
    assert stored.metadata_hosts == [HOST] and stored.roles == ["technologist"]
    event = AuditEvent.objects.get(action=policy.POLICY_ACTION)
    assert event.actor == admin and event.reason == REASON
    assert event.before["roles"] == [] and event.after["roles"] == ["technologist"]
    assert password not in str(event.after)
    assert not update(admin)
    stale = client.post(edit, {**POST, "idle_days": 28})
    assert "changed while" in stale.context["form"].non_field_errors()[0]
    assert stale.context["form"]["idle_days"].value() == "28"
    assert Policy.objects.get().idle_days == 30
    assert AuditEvent.objects.filter(action=policy.POLICY_ACTION).count() == 1


def test_registration_requires_valid_addresses_and_a_unique_id(client, admin):
    client.force_login(admin)
    add = reverse("assistants:client-add")
    data = {
        **REGISTRATION,
        "is_active": "on",
        "redirect_uris": CALLBACK,
        "reason": REASON,
        "expected_revision": 0,
    }
    bad = {**data, "redirect_uris": "http://app.example/path"}
    assert "redirect_uris" in client.post(add, bad).context["form"].errors
    assert not Client.objects.exists()
    assert client.post(add, data).url == reverse("assistants:settings")
    assert "client_id" in client.post(add, data).context["form"].errors
    manual = Client.objects.get()
    assert manual.is_active and manual.changed_by == admin and manual.redirect_uris == [CALLBACK]
    edit = reverse("assistants:client-edit", args=[manual.pk])
    assert client.get(edit).context["form"].fields["client_id"].disabled
    assert client.post(edit, data).context["form"].non_field_errors()


def test_non_admin_cannot_see_or_submit_assistant_settings(client):
    client.force_login(account("reviewer", "supervisor"))
    assert client.get(reverse("assistants:settings")).status_code == 403
    for route, args in (("edit", []), ("client-add", []), ("client-edit", [44])):
        url = reverse("assistants:" + route, args=args)
        assert client.get(url).status_code == 403
        assert client.post(url, POST).status_code == 403
    assert not Client.objects.exists() and not Policy.objects.exists()


def test_disabling_and_reactivating_never_restores_a_client_connection(admin):
    update(admin, is_enabled=True, roles=["admin"], metadata_hosts=[HOST])
    manual = register(admin)
    row = connect(admin, manual)
    inactive = register(admin, manual, is_active=False)
    register(admin, inactive, is_active=True)
    assert Connection.objects.get(pk=row.pk).ended_by == admin
    assert Activity.objects.get(connection=row).action == Activity.Action.ENDED


def test_no_unlisted_roles_or_unconfirmed_flags_at_the_service(admin):
    for change in ({"roles": ["owner"]}, {"allow_portal": "false"}, {"is_enabled": 1}):
        with pytest.raises(ValidationError):
            update(admin, **change)
    with pytest.raises(ValidationError):
        register(admin, is_active="yes")
    with pytest.raises(ValidationError):
        policy.save_policy(actor=admin, expected_revision=0, new={}, reason="  ")
    assert not Policy.objects.exists() and not Client.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_only_one_concurrent_first_save_and_its_audit_event_commit(admin):
    other = account("administrator", "admin")
    ready = Barrier(2)

    def submit(actor):
        try:
            draft = policy.values(base.current_policy(), policy.POLICY_FIELDS)
            ready.wait(timeout=10)
            policy.save_policy(
                actor=actor,
                expected_revision=0,
                reason=actor.username,
                new={**draft, "is_enabled": True},
            )
            return True
        except ValidationError as exc:
            assert "changed while" in exc.messages[0]
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sorted(workers.map(submit, (admin, other))) == [False, True]
    stored = Policy.objects.get()
    assert stored.revision == 1 and stored.is_enabled
    change = AuditEvent.objects.get(action=policy.POLICY_ACTION)
    assert change.reason == stored.changed_by.username and change.actor == stored.changed_by
