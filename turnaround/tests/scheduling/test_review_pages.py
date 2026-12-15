"""Independent review: the pages' query counts as rows grow, STAT first, empty sections, the
demonstration seed run twice."""

from datetime import date
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.tests.order_fixtures import place
from catalog.models import Section
from core.models import AuditEvent
from turnaround import services
from turnaround.models import Holiday, Target

pytestmark = pytest.mark.django_db


def queries(client, address):
    with CaptureQueriesContext(connection) as captured:
        response = client.get(address)
    assert response.status_code == 200, address
    return len(captured)


ADDRESSES = [
    reverse("turnaround:worklist"),
    reverse("turnaround:worklist") + "?deadline=overdue",
    reverse("turnaround:monthly"),
    reverse("turnaround:settings"),
    reverse("dashboard"),
]


def test_page_queries_do_not_grow_with_rows(client, sup, cs, add, chem, titre):
    client.force_login(sup)
    Target.objects.create(test=chem, business_days=0)
    place(cs, add(decision="accepted"), chem, titre)
    services.save_holiday(actor=sup, day=date(2026, 1, 1), name="Review closure 0")
    for address in ADDRESSES:  # the first request of a session reads more (preferences, cursor)
        queries(client, address)
    few = {address: queries(client, address) for address in ADDRESSES}
    for i in range(12):
        place(cs, add(decision="accepted"), chem, titre, priority="stat" if i % 2 else "routine")
        services.save_holiday(actor=sup, day=date(2026, 2, 1 + i), name=f"Review closure {i + 1}")
    Section.objects.create(code="EMPTY", name="Empty section")
    many = {address: queries(client, address) for address in ADDRESSES}
    assert many == few


def test_worklist_puts_stat_first_and_shows_empty_sections(client, sup, cs, add, chem, make_user):
    client.force_login(sup)
    routine = place(cs, add(decision="accepted"), chem)[0]
    stat = place(cs, add(decision="accepted"), chem, priority="stat")[0]
    Section.objects.create(code="EMPTY", name="Empty section")
    page = client.get(reverse("turnaround:worklist"))
    assert [row.pk for row in page.context["page_obj"]] == [stat.pk, routine.pk]
    # Laboratory supervisor dashboard item (rule 26): its section rows fold empty sections and
    # moved turnaround's panel off the supervisor's page; client services keeps the panel.
    client.force_login(make_user("panel-reader", "client_services"))
    dashboard = client.get(reverse("dashboard"))
    assert b"Empty section" in dashboard.content


def test_seed_demo_twice_adds_nothing_the_second_time(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Alpine-violet-river-8231")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0, stdout=StringIO())
    rows = (
        list(Holiday.objects.order_by("pk").values()),
        list(Target.objects.order_by("pk").values()),
        AuditEvent.objects.filter(object_type__startswith="turnaround.").count(),
    )
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    assert (
        list(Holiday.objects.order_by("pk").values()),
        list(Target.objects.order_by("pk").values()),
        AuditEvent.objects.filter(object_type__startswith="turnaround.").count(),
    ) == rows
    assert "turnaround" not in out.getvalue()


@pytest.mark.parametrize(
    "address",
    [
        "/turnaround/settings/holidays/99999999999999999999/",
        "/turnaround/settings/targets/99999999999999999999/",
        "/turnaround/settings/holidays/0/",
        "/turnaround/settings/targets/0/",
        "/turnaround/?section=abc&deadline=nope&sort=bogus",
        "/turnaround/?section=99999999999999999999",
        "/turnaround/monthly/?month=2026-13",
        "/turnaround/monthly/?month=99999-01",
        "/turnaround/monthly/?month=%00",
    ],
)
def test_malformed_addresses_are_never_a_server_error(client, sup, address):
    client.force_login(sup)
    assert client.get(address).status_code in (200, 404)
    if "settings" in address:
        posted = client.post(address, {"business_days": "x", "day": "2026-02-30", "name": ""})
        assert posted.status_code in (200, 404)
