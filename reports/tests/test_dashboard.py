"""Release reports' figure on the dashboards (reports.dashboard), on the demonstration seed:
Reviewed, not yet released on every dashboard that shows Waiting for your review (each of a
holder of Can review and release results, whatever the role), its count what its link lists on
the Accessions list and its oldest date the oldest unreported review; none for a person without
the capability. And Deviations without client consultation narrowed to accessions with no final
version, through the Specimens list's filter Final report, which an invalid value cannot pass
(rule 9). Synthetic data."""

import pytest
from django.core.management import call_command
from django.urls import reverse

from accessions.dashboard import DEVIATION_FILTERS
from accessions.models import Accession
from accounts.models import User
from core import dashboards
from reports.models import ReportVersion
from reports.selectors import unreleased_accessions, unreleased_figures
from reports.tests.conftest import release

UNRELEASED = "reports.unreleased"
WAITING = "results.waiting_for_review"
DEVIATIONS = "accessions.deviation_unconsulted"


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture(autouse=True)
def laboratory(request):
    """The laboratory's profile (reports.tests.conftest), except where the seed sets up its own."""
    if "seeded" in request.fixturenames:
        return None
    return request.getfixturevalue("lab_profile")


@pytest.fixture
def lab_profile(db):
    from core.models import Lab

    return Lab.objects.update_or_create(
        pk=1,
        defaults={
            "name": "Example Veterinary Diagnostic Laboratory",
            "address_line1": "200 Example Way",
            "city": "Springfield",
            "state": "IL",
            "postal_code": "62701",
        },
    )[0]


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)


def figures_of(client, username, view=None):
    client.force_login(User.objects.get(username=username))
    response = client.get(reverse("dashboard"), {"view": view} if view else {})
    assert response.status_code == 200
    return {figure["key"]: figure for figure in response.context["figures"]}


def listed(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    return response.context["page_obj"].paginator.count


@pytest.mark.parametrize("username", ["demo_pathologist", "demo_supervisor"])
def test_reviewed_not_yet_released_on_every_dashboard_that_shows_waiting_for_your_review(
    client, seeded, username
):
    person = User.objects.get(username=username)
    views = [dashboard.key for dashboard in dashboards.available(_roles(person))]
    assert views
    for view in views:
        figures = figures_of(client, username, view)
        assert (UNRELEASED in figures) == (WAITING in figures) == True, view  # noqa: E712
        figure = figures[UNRELEASED]
        assert not figure["failed"] and figure["group"] == "now"
        assert figure["count"] >= 1  # the seed's first accession: reviewed, not released
        assert figure["count"] == listed(client, figure["url"]) == unreleased_figures().count
        assert figure["url"] == f"{reverse('accessions:list')}?report=unreleased"
        assert figure["oldest_at"] == unreleased_figures().oldest is not None
        assert figure["oldest_label"] == "Oldest review"


@pytest.mark.parametrize("username", ["demo_client_services", "demo_technologist"])
def test_no_figure_for_a_person_without_the_capability(client, seeded, username):
    assert UNRELEASED not in figures_of(client, username)


def test_a_release_takes_the_accession_off_the_figure(client, seeded):
    pathologist = User.objects.get(username="demo_pathologist")
    before = figures_of(client, "demo_pathologist")[UNRELEASED]["count"]
    waiting = unreleased_accessions().order_by("pk").first()
    release(pathologist, waiting)
    after = figures_of(client, "demo_pathologist")[UNRELEASED]
    assert after["count"] == before - 1 == listed(client, after["url"])
    assert waiting.pk not in {
        row.pk for row in client.get(after["url"]).context["page_obj"].object_list
    }


def _roles(person):
    from accounts.roles import roles_and_capabilities

    return roles_and_capabilities(person)[0]


def test_deviations_without_consultation_count_only_accessions_with_no_final_version(
    client, make_user, accession, add, reviewed_order, releaser
):
    assert DEVIATION_FILTERS.values() == [({"final_report": "no"}, "have no final report")]
    desk = make_user("desk-dashboard", "client_services")
    unconsulted = add(
        decision="deviation",
        deviation="Warm on arrival.",
        report_statement="Synthetic statement: enzyme activities may read low.",
    )
    figure = next(f for f in dashboards.figures() if f.key == DEVIATIONS)
    assert figure.filters(None)["final_report"] == "no"
    client.force_login(desk)

    def shown():
        counted = figures_of(client, "desk-dashboard")[DEVIATIONS]
        assert "final_report=no" in counted["url"]
        rows = client.get(counted["url"]).context["page_obj"].object_list
        assert counted["count"] == len(rows)
        return counted["count"], {row.pk for row in rows}

    count, rows = shown()
    assert count == 1 and unconsulted.pk in rows
    version = release(releaser, accession).version  # every order reviewed: final
    assert ReportVersion.objects.get(pk=version.pk).kind == "final"
    assert Accession.objects.get(pk=accession.pk).status == "final"
    assert shown() == (0, set())


def test_the_specimens_list_filters_by_final_report_and_refuses_another_value(
    client, make_user, accession, add, reviewed_order, releaser
):
    client.force_login(make_user("desk-specimens", "client_services"))
    url = reverse("accessions:specimen-list")
    specimens = set(accession.specimens.values_list("pk", flat=True))

    def rows(value):
        response = client.get(url, {"final_report": value})
        assert response.status_code == 200
        return response, {row.pk for row in response.context["page_obj"].object_list}

    assert rows("no")[1] == specimens and rows("yes")[1] == set()
    release(releaser, accession)
    assert rows("no")[1] == set() and rows("yes")[1] == specimens
    refused, listed_rows = rows("maybe")
    assert refused.context["filter_form"].errors and not listed_rows
    assert b"Final report" in rows("")[0].content
