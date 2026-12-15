"""The independent review item's figures on the dashboards (results.dashboard), on the
demonstration seed: Waiting for your review on every dashboard of a holder of the capability,
whatever the role, with its STAT part and the oldest time marked complete, each number what its
link lists; Returned to you on the Technologist dashboard (and the Pathologist's, which shows the
bench), with the oldest return; neither for a person who may not open its list. And the oldest
time given when the longest waiting order has no recorded completion (ruling RI-02)."""

import pytest
from django.core.management import call_command
from django.db import connection
from django.urls import reverse

from accessions.order_models import OrderedTest
from accounts.models import User
from results.models import OrderCompletion, Review

pytestmark = pytest.mark.django_db

WAITING = "results.waiting_for_review"
RETURNED = "results.returned_to_you"


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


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
def test_waiting_for_your_review_on_each_holder_s_dashboard(client, seeded, username):
    figure = figures_of(client, username)[WAITING]
    assert not figure["failed"]
    assert figure["group"] == "now"
    assert figure["count"] == 1  # the heartworm antigen
    assert listed(client, figure["url"]) == figure["count"]
    (stat,) = figure["parts"]
    assert stat["key"] == "stat" and stat["count"] == 0 == listed(client, stat["url"])
    heartworm = OrderedTest.objects.get(test__code="HW-AG")
    marked = OrderCompletion.objects.filter(order=heartworm).latest("number").completed_at
    assert figure["oldest_at"] == marked


def test_waiting_for_your_review_follows_the_holder_onto_any_dashboard(client, seeded):
    supervisor = User.objects.get(username="demo_supervisor")
    supervisor.groups.add(*User.objects.get(username="demo_technologist").groups.all())
    for view in ("supervisor", "technologist"):
        assert WAITING in figures_of(client, "demo_supervisor", view), view


@pytest.mark.parametrize(
    "username", ["demo_admin", "demo_technologist", "demo_client_services", "demo_billing"]
)
def test_no_waiting_figure_without_the_capability(client, seeded, username):
    assert WAITING not in figures_of(client, username)


def test_returned_to_you_on_the_technologist_dashboard(client, seeded):
    figure = figures_of(client, "demo_technologist")[RETURNED]
    assert not figure["failed"]
    assert figure["count"] == 1  # the blood count the supervisor returned
    assert listed(client, figure["url"]) == figure["count"]
    returned = Review.objects.get(decision="returned")
    assert figure["oldest_at"] == returned.reviewed_at
    # The pathologist entered none of its values: on the bench, nothing returned to them.
    assert figures_of(client, "demo_pathologist")[RETURNED]["count"] == 0
    assert RETURNED not in figures_of(client, "demo_client_services")


def test_the_oldest_is_not_given_when_the_longest_waiting_has_no_recorded_completion(
    client, seeded
):
    heartworm = OrderedTest.objects.get(test__code="HW-AG")
    with connection.cursor() as cursor:  # as an order completed before completions were kept
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")  # the seed's deferred checks run now
        cursor.execute("ALTER TABLE results_ordercompletion DISABLE TRIGGER USER")
        cursor.execute("DELETE FROM results_ordercompletion WHERE order_id = %s", [heartworm.pk])
        cursor.execute("ALTER TABLE results_ordercompletion ENABLE TRIGGER USER")
    figure = figures_of(client, "demo_pathologist")[WAITING]
    assert figure["count"] == 1 == listed(client, figure["url"])
    assert figure["oldest_at"] is None
