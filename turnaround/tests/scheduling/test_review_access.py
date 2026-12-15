"""Independent review: every address, the dashboard panel, the order page and the selectors for
every audience (six staff roles, no role, a superuser without a role, a client portal account,
an inactive supervisor and anonymous), GET and a valid POST."""

from datetime import date

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from accessions.tests.order_fixtures import place
from accounts.models import User
from clients.models import Client
from core.models import AuditEvent
from turnaround import selectors, services
from turnaround.models import Holiday, Target, WorkingWeek

pytestmark = pytest.mark.django_db

STAFF = ("admin", "supervisor", "technologist", "pathologist", "client_services", "billing")
EDITORS = ("admin", "supervisor")
OTHERS = ("none", "superuser", "portal", "portal_with_group", "inactive")


def person(kind):
    name = "review-" + kind
    if kind in STAFF:
        user = User.objects.create_user(name, f"{name}@example.invalid")
        user.groups.add(Group.objects.get_or_create(name=kind)[0])
    elif kind == "none":
        user = User.objects.create_user(name, f"{name}@example.invalid")
    elif kind == "superuser":
        user = User.objects.create_superuser(name, f"{name}@example.invalid")
    elif kind in ("portal", "portal_with_group"):
        org = Client.objects.create(name="Review practice " + kind, account_number=kind.upper())
        user = User.objects.create_user(name, f"{name}@example.invalid", client=org)
        if kind == "portal_with_group":
            user.groups.add(Group.objects.get_or_create(name="supervisor")[0])
    elif kind == "inactive":
        user = User.objects.create_user(name, f"{name}@example.invalid", is_active=False)
        user.groups.add(Group.objects.get_or_create(name="supervisor")[0])
    return user


@pytest.fixture
def setup(sup, chem, cs, add):
    holiday = services.save_holiday(actor=sup, day=date(2026, 12, 24), name="Review closure")
    specimen = add(decision="accepted")
    (order,) = place(cs, specimen, chem)
    return {"holiday": holiday, "test": chem, "order": order}


def posts(setup):
    holiday = Holiday.objects.get(pk=setup["holiday"].pk)
    target = Target.objects.filter(test_id=setup["test"].code).first()
    week = WorkingWeek.objects.filter(pk=1).first()
    return {
        reverse("turnaround:weekdays"): {
            "weekdays": ["0", "1", "2", "3", "4", "5"],
            "expected_revision": str((week.revision if week else 0) + 1),
            "reason": "Review: Saturday opening.",
        },
        reverse("turnaround:holiday-create"): {"day": "2026-12-31", "name": "Review eve"},
        reverse("turnaround:holiday-edit", args=[holiday.pk]): {
            "day": "2026-12-24",
            "name": "Review closure renamed",
            "active": "on",
            "expected_revision": str(holiday.revision + 1),
            "reason": "Review: rename.",
        },
        reverse("turnaround:target-edit", args=[setup["test"].pk]): {
            "business_days": "3",
            "expected_revision": str((target.revision if target else 0) + 1),
            "reason": "Review: first target.",
        },
    }


@pytest.mark.parametrize("kind", STAFF + OTHERS + ("anonymous",))
def test_every_address_for_every_audience(client, setup, kind):
    if kind != "anonymous":
        client.force_login(person(kind))
    reads = [reverse("turnaround:worklist"), reverse("turnaround:monthly")]
    edits = posts(setup)
    settings = [reverse("turnaround:settings"), *edits]
    events = AuditEvent.objects.count()
    for address in reads:
        expected = 200 if kind in STAFF else (302 if kind in ("anonymous", "inactive") else 403)
        assert client.get(address).status_code == expected, (kind, address)
    for address in settings:
        expected = 200 if kind in EDITORS else (302 if kind in ("anonymous", "inactive") else 403)
        assert client.get(address).status_code == expected, (kind, address)
    for address, data in edits.items():
        response = client.post(address, data)
        if kind in EDITORS:
            assert response.status_code == 302, (kind, address, response.content[:2000])
        else:
            expected = 302 if kind in ("anonymous", "inactive") else 403
            assert response.status_code == expected, (kind, address)
            if expected == 302:
                assert "/login" in response["Location"] or "login" in response["Location"]
    if kind not in EDITORS:
        assert AuditEvent.objects.count() == events
        assert not Target.objects.exists()
        assert Holiday.objects.count() == 1
    else:
        assert AuditEvent.objects.count() == events + 4


@pytest.mark.parametrize("kind", STAFF + OTHERS + ("anonymous",))
def test_dashboard_and_order_page(client, setup, kind):
    if kind != "anonymous":
        client.force_login(person(kind))
    dashboard = client.get(reverse("dashboard"))
    page = client.get(reverse("accessions:order-detail", args=[setup["order"].pk]))
    if kind in STAFF:
        assert dashboard.status_code == 200
        assert b"Turnaround by section" in dashboard.content
        assert page.status_code == 200
        assert b"Due date" in page.content
    else:
        assert b"Turnaround by section" not in dashboard.content
        assert b"Due date" not in page.content
        assert page.status_code in (302, 403, 404)


@pytest.mark.parametrize("kind", OTHERS + ("anonymous",))
def test_selectors_and_services_refuse_who_may_not_read(setup, kind):
    actor = AnonymousUser() if kind == "anonymous" else person(kind)
    for call in (
        lambda: selectors.scheduled_orders(actor),
        lambda: selectors.section_deadlines(actor),
        lambda: selectors.order_deadline(actor, setup["order"]),
        lambda: selectors.monthly_counts(actor, date(2026, 12, 1)),
        lambda: services.working_week(actor),
        lambda: services.save_weekdays(
            actor=actor, weekdays=[0, 1], expected_revision=0, reason="Review"
        ),
        lambda: services.save_holiday(actor=actor, day=date(2026, 12, 30), name="Review"),
        lambda: services.save_target(
            actor=actor, test_code=setup["test"].code, business_days=2, expected_revision=0
        ),
    ):
        with pytest.raises(PermissionDenied):
            call()


@pytest.mark.parametrize("kind", STAFF)
def test_selectors_read_for_every_staff_role(setup, kind):
    actor = person(kind)
    assert selectors.scheduled_orders(actor).count() == 1
    assert selectors.section_deadlines(actor)["overdue"] == 0
    assert selectors.order_deadline(actor, setup["order"]).due_day is None
    assert selectors.monthly_counts(actor, date.today())
    assert services.working_week(actor).weekdays == (0, 1, 2, 3, 4)
