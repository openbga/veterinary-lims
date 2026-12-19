"""Authorization changes, notice settings, dashboard links and the supervisor register."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.urls import reverse

from accessions.tests.order_fixtures import place
from accounts.models import User
from authorizations.models import Authorization, Notice, Withdrawal
from authorizations.services import grant, notice_period, set_notice, withdraw
from authorizations.tests.helpers import authorize
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def route(name, *args):
    return reverse(f"authorizations:{name}", args=args)


def data(user, section, day):
    return {
        "user": user.pk,
        "section": section.pk,
        "action": "entry",
        "starts_on": day.isoformat(),
        "reference": "Synthetic file 8",
    }


def test_register_and_lookups_are_restricted_to_current_managers(client, sup, tech, clinpath, day):
    saved = authorize(sup, tech, clinpath)
    client.force_login(tech)
    for lookup in ("authorization-staff", "authorization-tests"):
        assert client.get(reverse("lookup", args=[lookup])).status_code == 403
    for name, args in (
        ("register", []),
        ("detail", [saved.pk]),
        ("grant", []),
        ("withdraw", [saved.pk]),
        ("notice", []),
    ):
        url = route(name, *args)
        assert client.get(url).status_code == 403
        if name not in ("register", "detail"):
            assert client.post(url, data(tech, clinpath, day)).status_code == 403
    with pytest.raises(PermissionDenied):
        withdraw(actor=tech, authorization=saved, reason="No")
    with pytest.raises(PermissionDenied):
        authorize(tech, tech, clinpath)
    with pytest.raises(PermissionDenied):
        set_notice(actor=tech, days=0, expected_revision=0)
    assert not Withdrawal.objects.exists()
    assert notice_period() == (30, 0)


def test_empty_register_preserves_refused_input_and_keeps_grant_and_withdrawal(
    client, sup, tech, clinpath, day
):
    client.force_login(sup)
    assert b"No authorizations yet" in client.get(route("register")).content
    payload = data(tech, clinpath, day)
    response = client.post(route("grant"), {**payload, "section": ""})
    assert b"Choose one section or one test" in response.content
    assert payload["reference"].encode() in response.content
    assert not Authorization.objects.exists()
    response = client.post(route("grant"), payload)
    saved = Authorization.objects.get()
    assert response.url == route("detail", saved.pk)
    detail = client.get(response.url)
    assert payload["reference"].encode() in detail.content
    assert saved.recorded_by == sup and saved.user == tech
    assert AuditEvent.objects.filter(action="authorization.granted", actor=sup).count() == 1
    for key in ("tech", "Synthetic file", "CLINPATH"):
        listed = client.get(route("register"), {"q": key, "status": "current"})
        assert [g.pk for g in listed.context["page_obj"]] == [saved.pk]
    assert b"overlap" in client.post(route("grant"), payload).content
    assert client.post(route("withdraw", saved.pk), {"reason": " "}).status_code == 200
    assert not Withdrawal.objects.exists()
    reason = "Assigned in error"
    assert client.post(route("withdraw", saved.pk), {"reason": reason}).url == response.url
    assert Withdrawal.objects.get().recorded_by == sup
    assert AuditEvent.objects.filter(action="authorization.withdrawn", reason=reason).exists()
    assert b"Assigned in error" in client.get(response.url).content
    assert (
        b"already been withdrawn"
        in client.post(route("withdraw", saved.pk), {"reason": "duplicate"}).content
    )
    assert Withdrawal.objects.count() == 1
    assert client.post(route("grant"), payload).status_code == 302
    assert Authorization.objects.count() == 2


def test_scope_role_certification_and_overlap_are_checked_in_service(
    sup, tech, cs, reviewer, clinpath, chem, day
):
    initial = dict(
        actor=sup, user=tech, section=clinpath, action="entry", starts_on=day, reference="File"
    )
    for invalid in (
        {"action": "edit"},
        {"user": cs},
        {"user": tech, "action": "both"},
        {"action": "review"},
        {"section": None},
        {"test": chem},
        {"section": None, "test": chem, "action": "certification", "ends_on": day},
        {"action": "certification"},
        {"action": "certification", "ends_on": day},
        {"reference": " \u2003"},
        {"reference": "x" * 201},
        {"reference": "\ud800"},
        {"reference": "Example\0"},
        {"ends_on": day - timedelta(days=1)},
        {"ends_on": "2027-01-01"},
        {"starts_on": None},
        {"user": True},
    ):
        with pytest.raises(ValidationError):
            grant(**{**initial, **invalid})
    assert not Authorization.objects.exists()
    authorize(sup, reviewer, clinpath, action="both", ends_on=day)
    for action in ("entry", "review", "both"):
        with pytest.raises(ValidationError, match="overlap"):
            authorize(sup, reviewer, clinpath, action=action)
    User.objects.filter(pk=tech.pk).update(is_active=False)
    with pytest.raises(ValidationError):
        grant(**initial)
    User.objects.filter(pk=sup.pk).update(is_active=False)
    with pytest.raises(PermissionDenied):
        set_notice(actor=sup, days=1, expected_revision=0)


def test_history_is_append_only_and_audit_failure_rolls_back(monkeypatch, sup, tech, clinpath):
    row = authorize(sup, tech, clinpath)
    setting = set_notice(actor=sup, days=14, expected_revision=0)

    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr("authorizations.services.record_event", fail)
        with pytest.raises(RuntimeError):
            withdraw(actor=sup, authorization=row, reason="Example")
        with pytest.raises(RuntimeError):
            set_notice(actor=sup, days=21, expected_revision=1)
        with pytest.raises(RuntimeError):
            authorize(sup, sup, clinpath)
    assert not Withdrawal.objects.exists()
    assert Authorization.objects.count() == 1
    assert notice_period() == (14, 1)
    ended = withdraw(actor=sup, authorization=row, reason="New assignment")
    for obj, changes in (
        (row, {"reference": "Edited"}),
        (ended, {"reason": "Edited"}),
        (setting, {"days": 0}),
    ):
        rows = type(obj).objects.filter(pk=obj.pk)
        with pytest.raises(DatabaseError, match="Historical records"), transaction.atomic():
            rows.update(**changes)
        with pytest.raises(DatabaseError, match="Historical records"), transaction.atomic():
            rows._raw_delete(rows.db)
        assert rows.exists()


def test_ending_filter_matches_figure_and_earliest_date_inclusive(
    client, sup, tech, reviewer, clinpath, serology, official, day
):
    client.force_login(sup)
    today = authorize(sup, tech, clinpath, ends_on=day)
    until = day + timedelta(days=30)
    upcoming = grant(
        actor=sup,
        user=reviewer,
        section=clinpath,
        action="both",
        starts_on=until,
        ends_on=until,
        reference="Future example",
    )
    certificate = authorize(sup, tech, test=official, action="certification", ends_on=until)
    authorize(sup, reviewer, serology, ends_on=until + timedelta(days=1))
    grant(
        actor=sup,
        user=tech,
        test=official,
        action="entry",
        starts_on=day - timedelta(days=3),
        ends_on=day - timedelta(days=1),
        reference="Past example",
    )
    authorize(sup, sup, clinpath)
    cancelled = authorize(sup, tech, serology, ends_on=day)
    withdraw(actor=sup, authorization=cancelled, reason="Wrong section")

    def matches(*expected):
        page = client.get(reverse("dashboard"))
        figure = next(f for f in page.context["figures"] if f["key"] == "authorizations.ending")
        assert not figure["failed"] and figure["count"] == len(expected)
        earliest = min((item.ends_on for item in expected), default=None)
        assert figure["oldest_at"] == earliest
        if earliest:
            assert f'Soonest end <time datetime="{earliest}"'.encode() in page.content
        listed = client.get(figure["url"])
        assert {item.pk for item in listed.context["page_obj"]} == {item.pk for item in expected}

    matches(today, upcoming, certificate)
    for action, expected in (
        ("entry", {today.pk, upcoming.pk}),
        ("review", {upcoming.pk}),
        ("both", {upcoming.pk}),
        ("certification", {certificate.pk}),
    ):
        listed = client.get(route("register"), {"status": "ending", "action": action})
        assert {row.pk for row in listed.context["page_obj"]} == expected
    response = client.post(route("notice"), {"days": 0, "expected_revision": 0})
    assert response.url == route("register")
    assert notice_period() == (0, 1)
    stale = client.post(route("notice"), {"days": 20, "expected_revision": 0})
    assert b"notice period changed" in stale.content
    assert Notice.objects.count() == 1
    matches(today)
    withdraw(actor=sup, authorization=today, reason="Assignment over")
    matches()


def test_bench_prioritizes_authorized_open_orders_without_hiding_other_sections(
    client, sup, tech, specimen, chem, make_test, serology, serum
):
    alternate = make_test("OTHER", "Other", serology, [], [serum])
    place(tech, specimen, chem, priority="stat")
    place(tech, specimen, alternate)
    row = authorize(sup, tech, test=alternate)
    client.force_login(tech)

    def sections():
        figures = client.get(reverse("dashboard")).context["figures"]
        rows = next(f for f in figures if f["key"] == "accessions.sections")["rows"]
        return [item["code"] for item in rows]

    assert sections() == ["SEROLOGY", "CLINPATH"]
    withdraw(actor=sup, authorization=row, reason="Assignment complete")
    assert sections() == ["CLINPATH", "SEROLOGY"]


@pytest.mark.confirmation
def test_access_changes_require_identity_confirmation(client, sup, tech, clinpath, day):
    from accessions.tests.conftest import PASSWORD

    client.force_login(sup)
    payload = data(tech, clinpath, day)
    refused = client.post(route("grant"), payload)
    assert b"Your password" in refused.content and not Authorization.objects.exists()
    response = client.post(route("grant"), {**payload, "confirm_password": PASSWORD})
    grant_id = Authorization.objects.get().pk
    assert response.url == route("detail", grant_id)
    client.logout()
    client.force_login(sup)
    refused = client.post(route("withdraw", grant_id), {"reason": "Example"})
    assert b"Your password" in refused.content and not Withdrawal.objects.exists()
