"""Independent review of sections, specimen types and units (candidate b113872): who reaches each
of the 12 addresses, by GET and by POST, and whether the services refuse on their own.

Synthetic data only. Each test states what it tries.
"""

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from accounts.models import User
from catalog.models import Section, SpecimenType, Unit
from catalog.services import update_section, update_unit
from clients.models import Client
from core.models import AuditEvent

from .conftest import KEEPERS, READERS

pytestmark = pytest.mark.django_db
KINDS = ("section", "specimen-type", "unit")


@pytest.fixture
def records(serology, serum, mmol):
    return {"section": serology, "specimen-type": serum, "unit": mmol}


def routes(records):
    out = {}
    for kind, obj in records.items():
        out[kind, "list"] = reverse(f"catalog:{kind}-list")
        out[kind, "create"] = reverse(f"catalog:{kind}-create")
        out[kind, "detail"] = reverse(f"catalog:{kind}-detail", args=[obj.pk])
        out[kind, "edit"] = reverse(f"catalog:{kind}-edit", args=[obj.pk])
    return out


def valid_post(kind, page, obj):
    """A post each change page accepts from a keeper: a new record, or a renamed one."""
    if page == "create":
        return {
            "section": {"code": "NEWSEC", "name": "New section", "lead": ""},
            "specimen-type": {"code": "NEWTYPE", "name": "New type", "coolant": "ambient"},
            "unit": {"code": "NEWUNIT", "symbol": "nu/L"},
        }[kind]
    data = {"expected_revision": obj.revision, "reason": "Review", "is_active": "on"}
    if kind == "section":
        return data | {"name": "Renamed section", "lead": ""}
    if kind == "specimen-type":
        return data | {"name": "Renamed type", "container": "", "coolant": "ambient"}
    return data | {"symbol": "renamed/L", "ucum_code": "", "description": ""}


def state():
    return (
        sorted(Section.objects.values_list("code", "name", "is_active", "revision")),
        sorted(SpecimenType.objects.values_list("code", "name", "is_active", "revision")),
        sorted(Unit.objects.values_list("code", "symbol", "is_active", "revision")),
        AuditEvent.objects.count(),
    )


@pytest.mark.parametrize("role", READERS)
def test_each_staff_role_on_every_address_by_get_and_post(client, make_user, records, role):
    """Every staff role reads the three lists and record pages; only supervisor and admin open
    and submit the forms. A refused POST changes nothing and records nothing."""
    client.force_login(make_user(f"r-{role}", role))
    keeps = role in KEEPERS
    for (kind, page), url in routes(records).items():
        got = client.get(url)
        expected = 200 if page in ("list", "detail") or keeps else 403
        assert got.status_code == expected, (kind, page, "GET")
        if page in ("list", "detail"):
            continue
        before = state()
        posted = client.post(url, valid_post(kind, page, records[kind]))
        if keeps:
            assert posted.status_code == 302, (kind, page, posted.content[:400])
            # Refresh for the next page's expected revision.
            records[kind].refresh_from_db()
        else:
            assert posted.status_code == 403, (kind, page, "POST")
            assert state() == before


@pytest.mark.parametrize("audience", ["no-role", "superuser", "portal-a", "portal-b", "inactive"])
def test_accounts_without_a_laboratory_role_are_refused_on_every_address(
    client, make_user, records, audience
):
    """No role, a superuser without a role, a portal account of either organization and an
    inactive supervisor: never a page, never a change."""
    other = Client.objects.create(name="Other Example Farm", account_number="OTHFARM")
    account = {
        "no-role": lambda: make_user("plain", is_staff=True),
        "superuser": lambda: make_user("root", is_staff=True, is_superuser=True),
        "portal-a": lambda: make_user(
            "portal-a", client=Client.objects.get(account_number="EXCLIN")
        ),
        "portal-b": lambda: make_user("portal-b", client=other),
        "inactive": lambda: make_user("gone", "supervisor", is_active=False),
    }
    Client.objects.get_or_create(name="Example Clinic", account_number="EXCLIN")
    client.force_login(account[audience]())
    before = state()
    for (kind, page), url in routes(records).items():
        got = client.get(url)
        post = client.post(url, valid_post(kind, page, records[kind]))
        if audience == "inactive":
            # Django's ModelBackend gives no user for an inactive account: the sign-in page.
            for response in (got, post):
                assert response.status_code == 302, (kind, page)
                assert reverse("account_login") in response["Location"]
        else:
            assert got.status_code == 403, (kind, page, "GET")
            assert post.status_code == 403, (kind, page, "POST")
    assert state() == before


def test_anonymous_is_sent_to_sign_in_on_every_address(client, records):
    before = state()
    for (kind, page), url in routes(records).items():
        for response in (client.get(url), client.post(url, valid_post(kind, page, records[kind]))):
            assert response.status_code == 302, (kind, page)
            assert reverse("account_login") in response["Location"]
    assert state() == before


def test_a_role_removed_between_the_page_and_the_save_refuses_the_save(client, make_user, records):
    """The form was drawn while the account held the supervisor role; the role is taken away;
    the save is refused, for each kind."""
    actor = make_user("leaving", "supervisor")
    client.force_login(actor)
    pages = routes(records)
    for kind in KINDS:
        assert client.get(pages[kind, "edit"]).status_code == 200
    actor.groups.remove(Group.objects.get(name="supervisor"))
    before = state()
    for kind in KINDS:
        response = client.post(pages[kind, "edit"], valid_post(kind, "edit", records[kind]))
        assert response.status_code == 403
        response = client.post(pages[kind, "create"], valid_post(kind, "create", None))
        assert response.status_code == 403
    assert state() == before


def test_a_stale_actor_instance_is_refused_by_the_service_itself(make_user, serology, mmol):
    """A caller holding an account instance read before the account was deactivated, or whose
    roles were read and cached before the role was removed, is refused by the service on the
    account as it stands now."""
    deactivated = make_user("stale-a", "supervisor")
    User.objects.filter(pk=deactivated.pk).update(is_active=False)  # instance still says active
    with pytest.raises(PermissionDenied):
        update_section(
            actor=deactivated, section_id=serology.pk, expected_revision=1, reason="x", name="N"
        )
    cached = make_user("stale-b", "supervisor")
    cached = User.objects.prefetch_related("groups").get(pk=cached.pk)
    assert [g.name for g in cached.groups.all()] == ["supervisor"]
    cached.groups.through.objects.filter(user_id=cached.pk).delete()
    with pytest.raises(PermissionDenied):
        update_unit(actor=cached, unit_id=mmol.pk, expected_revision=1, reason="x", symbol="M")
    assert not AuditEvent.objects.exists()
