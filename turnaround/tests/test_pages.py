"""Authorization, form submissions, report filters and visible history through the staff URLs."""

from datetime import date
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import User
from catalog.models import Section, Test
from clients.models import Client
from core.models import AuditEvent
from turnaround import services, views
from turnaround.models import Holiday, Target

pytestmark = pytest.mark.django_db


def member(name, role=None, **extra):
    user = User.objects.create_user(name, email=f"{name}@example.invalid", **extra)
    if role:
        user.groups.add(Group.objects.get_or_create(name=role)[0])
    return user


def url(name, *args):
    return reverse("turnaround:" + name, args=args)


def test_pages_check_every_audience_on_direct_addresses(client):
    supervisor = member("keeper", "supervisor")
    holiday = services.save_holiday(
        actor=supervisor, day=date(2026, 12, 15), name="Example holiday"
    )
    section = Section.objects.create(code="XSEC", name="Example section")
    test = Test.objects.create(code="XTEST", name="Example test", section=section)
    reports = [url("worklist"), url("monthly")]
    settings = [
        url("settings"),
        url("weekdays"),
        url("holiday-create"),
        url("holiday-edit", holiday.pk),
        url("target-edit", test.pk),
    ]
    org = Client.objects.create(name="Example practice")
    for address in reports + settings:
        assert client.get(address).status_code == 302
    for role in (
        "admin",
        "supervisor",
        "technologist",
        "client_services",
        "pathologist",
        "billing",
        None,
        "portal",
    ):
        if role == "portal":
            # An erroneously granted staff group cannot open any of the pages on a client account.
            user = member("reader-portal", "supervisor", client=org)
        else:
            user = member("reader-" + str(role), role)
        client.force_login(user)
        may_read = role not in ("portal", None)
        may_edit = role in ("admin", "supervisor")
        for address in reports:
            page = client.get(address)
            assert page.status_code == (200 if may_read else 403), (role, address)
        for address in settings:
            assert client.get(address).status_code == (200 if may_edit else 403), (role, address)
            if not may_edit:
                assert client.post(address, {}).status_code == 403


@pytest.mark.parametrize("page", ["settings", "weekdays"])
def test_working_week_receives_the_checked_account(client, monkeypatch, page):
    actor = member("calendar-reader", "supervisor")
    client.force_login(actor)
    # Keep the request account separate so object identity tests which reading is used.
    reading_account = Mock(return_value=actor)
    working_week = Mock(wraps=services.working_week)
    monkeypatch.setattr(views, "reading_account", reading_account)
    monkeypatch.setattr(services, "working_week", working_week)
    assert client.get(url(page)).status_code == 200
    reading_account.assert_called_once()
    working_week.assert_called_once()
    assert working_week.call_args.args[0] is actor


def test_settings_show_default_empty_states_and_audited_changes(client):
    actor = member("example-scheduler", "supervisor")
    client.force_login(actor)
    section = Section.objects.create(code="XSEC", name="Example section")
    test = Test.objects.create(code="XTEST", name="Example test", section=section)
    html = client.get(url("settings")).content.decode()
    for phrase in (
        "Monday, Tuesday, Wednesday, Thursday, Friday",
        "No holidays recorded",
        "No target",
        "No recorded changes yet",
    ):
        assert phrase in html
    week = client.get(url("weekdays")).context["form"]
    assert (
        client.post(
            url("weekdays"),
            {
                "weekdays": [1, 2],
                "reason": "Weekend coverage",
                "expected_revision": week["expected_revision"].value(),
            },
        ).status_code
        == 302
    )
    date_text = "2026-12-15"
    assert (
        client.post(
            url("holiday-create"), {"name": "Example closure", "day": date_text}
        ).status_code
        == 302
    )
    holiday = Holiday.objects.get(name="Example closure")
    address = url("holiday-edit", holiday.pk)
    initial = client.get(address).context["form"]["expected_revision"].value()
    assert (
        client.post(
            address,
            {
                "day": date_text,
                "name": "Example closure",
                "reason": "Office reopened",
                "expected_revision": initial,
            },
        ).status_code
        == 302
    )
    holiday.refresh_from_db()
    assert not holiday.active
    address = url("target-edit", test.pk)
    initial = client.get(address).context["form"]["expected_revision"].value()
    assert (
        client.post(address, {"business_days": "0", "expected_revision": initial}).status_code
        == 302
    )
    current = Target.objects.get(test=test)
    assert current.business_days == 0
    response = client.post(
        address, {"business_days": "3", "reason": "Stale update", "expected_revision": initial}
    )
    assert response.status_code == 200 and services.CHANGED in response.content.decode()
    assert response.context["form"]["business_days"].value() == "3"
    html = client.get(url("settings")).content.decode()
    for phrase in (
        "Tuesday, Wednesday",
        "Office reopened",
        "Retired",
        "0 business days",
        test.code,
    ):
        assert phrase in html
    assert AuditEvent.objects.filter(action__startswith="turnaround.").count() == 4


@pytest.mark.parametrize(
    "name,query",
    [
        ("worklist", {"section": "invalid"}),
        ("worklist", {"deadline": "anything"}),
        ("monthly", {"month": "2026-13"}),
        ("monthly", {"month": "0000-01"}),
    ],
)
def test_reports_refuse_invalid_filters_without_widening_results(client, name, query):
    client.force_login(member("example-reader", "billing"))
    response = client.get(url(name), query)
    assert response.status_code == 200
    if name == "monthly":
        assert response.context["form"].errors and response.context["rows"] == []
    else:
        assert response.context["filter_form"].errors and not response.context["page_obj"]


def test_demo_controls_and_history_name_demonstration_values(client):
    actor = member("example-supervisor", "supervisor")
    client.force_login(actor)
    section = Section.objects.create(code="XSEC", name="Example section")
    test = Test.objects.create(code="XTEST", name="Example test", section=section)
    holiday = services.save_holiday(
        actor=actor, day=date(2026, 12, 15), name="Example closure", is_demo=True
    )
    services.save_target(
        actor=actor, test_code=test.code, business_days=2, expected_revision=0, is_demo=True
    )
    for route, pk in [("holiday-edit", holiday.pk), ("target-edit", test.pk)]:
        assert " · Demonstration value" in client.get(url(route, pk)).content.decode()
    html = client.get(url("settings")).content.decode()
    assert html.count(" · Demonstration value") >= 4
