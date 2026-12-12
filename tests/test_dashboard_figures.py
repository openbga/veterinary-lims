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
    "referrals.unshipped",
    "referrals.overdue",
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


def _check(client, declared, shown):
    """The number each link of `shown` (a counted figure, or a row of a RowSet) opens is the
    number shown beside it."""
    listed = getattr(declared, "listed", None)
    if listed is not None:
        response = client.get(shown["url"])
        assert response.status_code == 200, shown["url"]
        assert listed(response, None) == shown["count"], shown["key"]
        for part in shown["parts"]:
            assert listed(client.get(part["url"]), part["key"]) == part["count"], part
        return
    assert _listed(client, shown["url"]) == shown["count"], shown["key"]
    for part in shown["parts"]:
        assert _listed(client, part["url"]) == part["count"], (shown["key"], part)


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
            declared = dashboards._FIGURES[figure["key"]]
            if figure["kind"] == "figure":
                _check(client, declared, figure)
            elif figure["kind"] == "rows":
                for row in figure["rows"]:
                    _check(client, declared, row)
                if figure["folded"]:
                    index = client.get(figure["folded"]["url"])
                    assert index.status_code == 200
                    zero = [s for s in index.context["sections"] if not s.open_count]
                    assert len(zero) == figure["folded"]["count"]
            elif figure["kind"] == "panel":
                for url, count in declared.links(figure["data"]):
                    assert _listed(client, url) == count, (figure["key"], url)
            else:
                assert client.get(figure["url"]).status_code == 200, figure["key"]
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
        "Referred, not shipped",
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


def test_the_bench_dashboard_on_the_seed(client, seeded):
    """The seed gives open orders to at least two sections, one of them STAT."""
    client.force_login(User.objects.get(username="demo_technologist"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "technologist"
    (sections,) = [f for f in response.context["figures"] if f["key"] == "accessions.sections"]
    assert len(sections["rows"]) >= 2
    assert any(row["stat"] for row in sections["rows"])
    assert sections["rows"][0]["stat"]  # STAT first


def test_the_administrator_dashboard_on_the_seed(client, seeded):
    """The seed has one failed email notice."""
    client.force_login(User.objects.get(username="demo_admin"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "admin"
    figures = {f["key"]: f for f in response.context["figures"]}
    assert figures["jobs.notices_failed"]["count"] == 1


def test_the_supervisor_dashboard_on_the_seed(client, seeded):
    """Decided specimens this month and last, at least one rejected and one deviation without
    consultation."""
    client.force_login(User.objects.get(username="demo_supervisor"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "supervisor"
    figures = {f["key"]: f for f in response.context["figures"]}
    data = figures["accessions.receipt_outcomes"]["data"]
    assert data["current"]["decided"] > 0 and data["previous"]["decided"] > 0
    assert data["current"]["rejected"] + data["previous"]["rejected"] >= 1
    assert data["previous"]["rejected"] >= 1
    assert figures["accessions.deviation_unconsulted"]["count"] >= 1


def test_billing_seed_shows_work_and_issued_documents_in_both_months(client, seeded):
    client.force_login(User.objects.get(username="demo_billing"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "billing"
    figures = {figure["key"]: figure for figure in response.context["figures"]}
    assert all(not figure["failed"] for figure in figures.values())
    ready = figures["billing.ready"]["data"]
    assert ready["count"] == 4 and ready["payers"] == 2 and ready["oldest"] is not None
    assert figures["billing.final_no_charges"]["count"] == 1
    assert figures["billing.final_no_charges"]["oldest_at"] is not None
    assert figures["billing.ready_without_contact"]["count"] == 1
    for period in figures["billing.issued"]["data"]["periods"]:
        invoice, credit_note = period["documents"]
        assert invoice["count"] == credit_note["count"] == 1
        assert invoice["total"] > 0 > credit_note["total"]
