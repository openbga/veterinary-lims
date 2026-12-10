"""Observe which parser budget a normal one-field result-entry request receives."""

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.tests.order_fixtures import cancel
from core import request_limits
from results import forms
from results.tests import test_verify_request_limits
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db
parser_budgets = test_verify_request_limits.parser_budgets


def post_without_token(client, url, body):
    response = client.post(url, body, content_type="application/x-www-form-urlencoded")
    assert response.status_code == 403


def client_with_csrf_cookie(user=None):
    client = Client(enforce_csrf_checks=True)
    # An ordinary GET establishes the cookie. CSRF will read the subsequent POST to
    # look for its form token, making the default parser observable as well.
    assert client.get(reverse("account_login")).status_code == 200
    if user is not None:
        client.force_login(user)
    return client


@pytest.mark.parametrize("role", ["anonymous", "roleless", "portal", "client_services", "billing"])
def test_ineligible_account_uses_default_without_reading_order(
    role, make_user, clinic, order, settings, parser_budgets, monkeypatch
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    if role == "anonymous":
        user = None
    elif role == "portal":
        user = make_user("demo-portal-parser", client=clinic)
    elif role == "roleless":
        user = make_user("demo-roleless-parser")
    else:
        user = make_user(f"demo-parser-{role}", role)
    client = client_with_csrf_cookie(user)
    body, budgets = parser_budgets

    route_budget = forms.posted_fields
    estimates = []

    def observe_access_decision(request, pk):
        assert not request._read_started and not hasattr(request, "_post")
        with CaptureQueriesContext(connection) as queries:
            estimates.append(route_budget(request, pk))
        assert not any("accessions_orderedtest" in query["sql"] for query in queries)
        return estimates[-1]

    monkeypatch.setattr(forms, "posted_fields", observe_access_decision)
    post_without_token(client, reverse("results:enter", args=[order.pk]), body)
    assert estimates == [None]
    assert budgets == [10]


def test_the_entry_budget_is_capped_after_authentication_before_body_read(
    tech, order, settings, parser_budgets, monkeypatch
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    client = client_with_csrf_cookie(tech)
    body, budgets = parser_budgets
    route_budget = forms.posted_fields
    estimates = []

    def large_order_estimate(request, pk):
        assert request.user.pk == tech.pk and pk == order.pk
        assert not request._read_started and not hasattr(request, "_post")
        estimates.append(route_budget(request, pk))
        # Simulate a very large line count while keeping the request to one field.
        return 100_000

    monkeypatch.setattr(forms, "posted_fields", large_order_estimate)
    post_without_token(client, reverse("results:enter", args=[order.pk]), body)
    assert estimates == [35]
    assert budgets == [request_limits.FIELDS_CAP] == [20_000]


@pytest.mark.parametrize("closure", ["cancelled-order", "cancelled-accession", "reviewed"])
def test_a_closed_order_uses_the_default_even_for_its_technologist(
    tech, cs, order, settings, parser_budgets, closure
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    client = client_with_csrf_cookie(tech)
    url = reverse("results:enter", args=[order.pk])
    body, budgets = parser_budgets

    assert client.get(url).status_code == 200
    post_without_token(client, url, body)
    assert budgets == [35]

    if closure == "cancelled-order":
        cancel(cs, order, reason="Synthetic duplicate order.")
    elif closure == "cancelled-accession":
        accession = order.accession
        accession.refresh_from_db()
        cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Synthetic duplicate accession.",
        )
    else:
        # Review belongs to the following feature. Use its reserved state, as the
        # candidate's workflow regressions do, to verify the entry gate at this head.
        enter(tech, order, {"NOTE": "Synthetic result."})
        OrderedTest.objects.filter(pk=order.pk).update(status=OrderStatus.REVIEWED)
    assert client.get(url).status_code == 302
    budgets.clear()
    post_without_token(client, url, body)
    assert budgets == [10]
