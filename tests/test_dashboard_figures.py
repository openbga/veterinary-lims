"""Every declared dashboard figure on the demonstration seed: its count, and each part's, is the
number of rows its link shows at the moment of reading; each role's page takes a fixed number of
queries whatever the number of records."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, Status
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen
from accounts.models import User
from accounts.roles import ROLES
from clients.models import Client
from core import dashboards

pytestmark = pytest.mark.django_db

# Each figure of the client services dashboard shows a count on the seed (docs/roadmap.md).
CLIENT_SERVICES = {
    "accessions.undecided",
    "accessions.no_specimen",
    "clients.no_contact",
    "accessions.deviation_unconsulted",
    "accessions.received_today",
}


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture(params=[None, "01:30", "23:30"], ids=["now", "utc-0130", "utc-2330"])
def clock(request, monkeypatch):
    """Run with the clock as it is, and pinned to 01:30 and 23:30 UTC today and running on, so
    that no figure depends on the hour (the laboratory's day differs from UTC's at both)."""
    if request.param is None:
        return
    hour, minute = (int(part) for part in request.param.split(":"))
    real = timezone.now
    started = real()
    base = started.replace(hour=hour, minute=minute, second=0, microsecond=0)
    monkeypatch.setattr(timezone, "now", lambda: base + (real() - started))


@pytest.fixture
def seeded(db, monkeypatch, clock):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)


def _listed(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.context["page_obj"].paginator.count


def test_every_declared_figure_counts_what_its_list_shows(client, staff, seeded):
    reader = staff("figures-admin", "admin")  # every role's dashboard
    client.force_login(reader)
    seen = {}
    for dashboard in dashboards.DASHBOARDS:
        response = client.get(reverse("dashboard"), {"view": dashboard.key})
        assert response.status_code == 200
        for figure in response.context["figures"]:
            assert not figure["failed"], figure["key"]
            seen[figure["key"]] = figure
            assert _listed(client, figure["url"]) == figure["count"], figure["key"]
            for part in figure["parts"]:
                assert _listed(client, part["url"]) == part["count"], (figure["key"], part)
    declared = {figure.key for figure in dashboards.figures() if not figure.capability}
    assert declared <= set(seen), declared - set(seen)
    for key in CLIENT_SERVICES:
        assert seen[key]["count"] > 0, key


def test_the_client_services_dashboard_on_the_seed(client, seeded):
    person = User.objects.get(username="demo_client_services")
    client.force_login(person)
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "client_services"
    groups = {group["key"]: group for group in response.context["figure_groups"]}
    assert [group["title"] for group in response.context["figure_groups"]] == [
        "Needs you now",
        "At risk",
        "Received today",
    ]
    assert [figure["label"] for figure in groups["now"]["figures"]] == [
        "Specimens not decided yet",
        "Accessions with no specimen",
        "Active organizations without an active contact",
    ]
    undecided = groups["now"]["figures"][0]
    assert (
        undecided["count"]
        == Specimen.objects.filter(decision="pending")
        .exclude(accession__status=Status.CANCELLED)
        .count()
    )
    assert undecided["oldest_at"] is not None
    (before_today,) = undecided["parts"]
    assert before_today["label"] == "Received before today" and before_today["count"] >= 1
    (stat,) = groups["today"]["figures"][0]["parts"]
    assert stat["label"] == "STAT" and stat["count"] >= 1
    html = response.content.decode()
    assert "Recently added organizations" in html
    assert "Turnaround by section" in html


@pytest.mark.parametrize("role", ROLES)
def test_each_role_page_takes_a_fixed_number_of_queries(client, staff, seeded, role):
    person = staff(f"bound-{role}", role)
    client.force_login(person)
    client.get(reverse("dashboard"))  # warm content-type and permission caches

    def measured():
        with CaptureQueriesContext(connection) as queries:
            response = client.get(reverse("dashboard"))
        assert response.status_code == 200
        return len(queries)

    before = measured()
    # More of everything the figures count.
    recorder = User.objects.get(username="demo_client_services")
    open_accession = (
        Accession.objects.exclude(status=Status.CANCELLED).filter(specimens__isnull=False).first()
    )
    subject = open_accession.subjects.first()
    specimen_type = open_accession.specimens.first().specimen_type
    for _ in range(4):
        add_specimen(
            actor=recorder,
            accession_id=open_accession.pk,
            subject=subject.pk,
            specimen_type=specimen_type.pk,
            type_shown=specimen_type.name,
            coolant_state="cold",
        )
    Client.objects.bulk_create(Client(name=f"Example Extra Clinic {n:02}") for n in range(30))
    assert measured() == before
    assert before <= 40
