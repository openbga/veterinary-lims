"""The Technologist dashboard (bench): one row per section with open orders, counted as its
worklist counts them, with the STAT, overdue and due-today parts each opening its own list, STAT
rows first then the oldest; sections with none folded into one line; then Specimens not decided
yet. A Pathologist sees the same. The rows take the place of the Turnaround by section panel."""

from datetime import UTC, datetime

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.services import cancel_accession
from catalog.models import Section
from turnaround.models import Target

from .test_selectors import order_at  # noqa: F401 - the fixture

pytestmark = pytest.mark.django_db

NOW = datetime(2024, 12, 25, 16, tzinfo=UTC)  # a Wednesday, 11:00 in New York


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture
def bench(order_at, chem, titre, clinpath, serology, monkeypatch):  # noqa: F811
    """Clinical pathology: one routine chemistry received two days ago, overdue (one working
    day). Serology: one STAT titre received today, due today (no working day). Histology: none."""
    (old,) = order_at("2024-12-23T18:00:00+00:00", chem)
    (stat,) = order_at("2024-12-25T15:00:00+00:00", titre, priority="stat")
    Target.objects.create(test=chem, business_days=1)
    Target.objects.create(test=titre, business_days=0)
    Section.objects.create(code="HISTO", name="Histology")
    monkeypatch.setattr(timezone, "now", lambda: NOW)
    return {"old": old, "stat": stat}


def rows(response):
    (sections,) = [f for f in response.context["figures"] if f["key"] == "accessions.sections"]
    assert not sections["failed"]
    return sections


def listed(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.context["page_obj"].paginator.count


def test_section_rows_count_as_the_lists_they_open(client, make_user, bench):
    client.force_login(make_user("bench-tech", "technologist"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "technologist"
    shown = rows(response)
    assert [row["label"] for row in shown["rows"]] == ["Serology", "Clinical pathology"]
    serology, clinpath = shown["rows"]
    parts = {row["label"]: {p["key"]: p["count"] for p in row["parts"]} for row in shown["rows"]}
    assert (serology["count"], clinpath["count"]) == (1, 1)
    assert parts["Serology"] == {"stat": 1, "overdue": 0, "due_today": 1}
    assert parts["Clinical pathology"] == {"stat": 0, "overdue": 1, "due_today": 0}
    assert clinpath["oldest_days"] == 2 and "oldest 2 days since receipt" in clinpath["note"]
    assert serology["oldest_days"] == 0
    for row in shown["rows"]:
        assert listed(client, row["url"]) == row["count"]
        for part in row["parts"]:
            assert listed(client, part["url"]) == part["count"], (row["label"], part)
    assert shown["folded"]["count"] == 1
    assert shown["folded"]["label"] == "1 section with no open orders"
    assert shown["folded"]["url"] == reverse("accessions:worklists")
    html = response.content.decode()
    assert "1 section with no open orders" in html
    assert 'aria-label="Serology (SEROLOGY), STAT: 1"' in html
    assert 'aria-label="Clinical pathology (CLINPATH), Overdue: 1"' in html


def test_stat_rows_first_then_the_oldest(client, make_user, order_at, chem, titre, monkeypatch):  # noqa: F811
    order_at("2024-12-20T15:00:00+00:00", titre)  # serology, oldest, routine
    order_at("2024-12-24T15:00:00+00:00", chem)  # clinical pathology, newer, routine
    monkeypatch.setattr(timezone, "now", lambda: NOW)
    client.force_login(make_user("bench-order", "technologist"))
    first = [row["label"] for row in rows(client.get(reverse("dashboard")))["rows"]]
    assert first == ["Serology", "Clinical pathology"]  # no STAT: the oldest first
    order_at("2024-12-25T15:00:00+00:00", chem, priority="stat")
    then = [row["label"] for row in rows(client.get(reverse("dashboard")))["rows"]]
    assert then == ["Clinical pathology", "Serology"]  # a STAT order puts its section first


def test_cancelled_accessions_and_retired_sections(client, make_user, cs, bench, clinpath):
    stat = bench["stat"]
    accession = stat.accession
    accession.refresh_from_db()
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    Section.objects.filter(pk=clinpath.pk).update(is_active=False)
    client.force_login(make_user("bench-retired", "technologist"))
    shown = rows(client.get(reverse("dashboard")))
    # Serology's only order is on a cancelled accession: folded with Histology. Clinical
    # pathology is retired but still has an open order: its row stays, marked.
    assert [row["label"] for row in shown["rows"]] == ["Clinical pathology (retired)"]
    assert shown["folded"]["count"] == 2


def test_a_pathologist_sees_the_bench_and_the_panel_has_moved(client, make_user, bench):
    # Both bench roles see returned orders and critical results without a call. Waiting for
    # your review requires a capability these accounts lack.
    expected_keys = {
        "technologist": [
            "accessions.sections",
            "accessions.undecided",
            "results.returned_to_you",
            "retention.due",
            "results.critical_without_call",
        ],
        "pathologist": [
            "accessions.sections",
            "accessions.undecided",
            "results.returned_to_you",
            "results.critical_without_call",
        ],
    }
    for role, expected in expected_keys.items():
        client.force_login(make_user(f"bench-{role}-page", role))
        response = client.get(reverse("dashboard"))
        assert response.context["dashboard"].key == role
        keys = [f["key"] for f in response.context["figures"]]
        assert keys == expected, role
        assert response.context["turnaround"] is None
        assert response.context["recent_clients"] is None
        html = response.content.decode()
        assert "Overdue orders, all sections" not in html  # the panel's own links
        assert 'id="recent-heading"' not in html
    # Roles whose own dashboard does not move it keep the panel.
    client.force_login(make_user("bench-cs", "client_services"))
    assert b"Overdue orders, all sections" in client.get(reverse("dashboard")).content


def test_no_open_orders_folds_every_section(client, make_user, clinpath, serology):
    client.force_login(make_user("bench-empty", "technologist"))
    response = client.get(reverse("dashboard"))
    shown = rows(response)
    assert shown["rows"] == [] and shown["count"] == 0
    assert shown["folded"]["count"] == Section.objects.filter(is_active=True).count()
    now = next(g for g in response.context["figure_groups"] if g["key"] == "now")
    assert now["clear"] is True  # no open orders, no specimen waiting for a decision
    assert b"Nothing waiting" in response.content


def test_the_page_takes_a_fixed_number_of_queries(client, make_user, bench, order_at, chem, titre):  # noqa: F811
    person = make_user("bench-queries", "technologist")
    client.force_login(person)
    client.get(reverse("dashboard"))

    def measured():
        with CaptureQueriesContext(connection) as queries:
            assert client.get(reverse("dashboard")).status_code == 200
        return len(queries)

    before = measured()
    for _ in range(3):
        order_at("2024-12-24T15:00:00+00:00", chem, titre, priority="stat")
    for code in ("EXTRA1", "EXTRA2"):
        Section.objects.create(code=code, name=f"Example {code}")
    assert measured() == before


def test_staff_who_read_no_worklist_see_no_rows(client, make_user, bench):
    nobody = make_user("bench-no-role")
    client.force_login(nobody)
    assert client.get(reverse("dashboard")).status_code == 403
    tech = make_user("bench-tech-only", "technologist")
    tech.groups.remove(Group.objects.get(name="technologist"))
    client.force_login(tech)
    assert client.get(reverse("dashboard")).status_code == 403
