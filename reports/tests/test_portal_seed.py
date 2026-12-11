"""Both demonstration portal accounts show both counts of the portal home (the roadmap's Client
portal home with work and reports), each equal to the Reports list it opens."""

import io

import pytest
from django.core.management import call_command
from django.urls import reverse

from accessions.tests.conftest import PASSWORD
from accounts.models import User
from reports.portal import home_figures

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def laboratory():  # the seed sets up its own laboratory profile
    return None


def listed(client, show):
    response = client.get(reverse("portal_reports:accessions"), {"show": show})
    assert response.status_code == 200
    return response.context["page_obj"].paginator.count


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0, stdout=io.StringIO())


@pytest.mark.parametrize("username", ["demo_client", "demo_client_farm"])
def test_both_demonstration_portal_accounts_show_both_counts(client, seeded, username):
    account = User.objects.get(username=username)
    figures = home_figures(account)
    assert figures.access and figures.new >= 1 and figures.at_laboratory >= 1, figures
    client.force_login(account)
    assert figures.new == listed(client, "new")
    assert figures.at_laboratory == listed(client, "laboratory")
