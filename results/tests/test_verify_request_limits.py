"""Observe the form parser's field budget on ordinary, single-field requests."""

from urllib.parse import urlencode

import pytest
from django.http import request as django_request
from django.test import Client
from django.urls import reverse

from core import request_limits
from results.tests.test_views import lines_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def parser_budgets(monkeypatch):
    """Both parsers use parse_qsl. Record the actual budget used for our one-field body."""
    observed = []
    body = urlencode({"comment": "Synthetic parser check"})
    parse = django_request.parse_qsl

    def record(query, *args, **kwargs):
        if query == body:
            observed.append(kwargs.get("max_num_fields"))
        return parse(query, *args, **kwargs)

    monkeypatch.setattr(request_limits, "parse_qsl", record)
    monkeypatch.setattr(django_request, "parse_qsl", record)
    return body, observed


@pytest.mark.parametrize("who", ["anonymous", "portal", "roleless", "technologist"])
def test_entry_parser_budget_follows_permission_to_read_order(
    settings, parser_budgets, make_user, clinic, tech, order, who
):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    client = Client(enforce_csrf_checks=True)
    if who == "portal":
        client.force_login(make_user("synthetic-portal", client=clinic))
    elif who == "roleless":
        client.force_login(make_user("synthetic-roleless"))
    elif who == "technologist":
        client.force_login(tech)
    body, observed = parser_budgets
    response = client.post(
        reverse("results:enter", args=[order.pk]),
        body,
        content_type="application/x-www-form-urlencoded",
    )
    assert response.status_code in (302, 403)
    if who == "technologist":
        assert observed == [20 + 3 * len(lines_of(order))]
    else:
        # Refusal before parsing and parsing with the configured default are both safe.
        assert all(n == settings.DATA_UPLOAD_MAX_NUMBER_FIELDS for n in observed), observed


def test_only_named_results_routes_get_a_record_budget(settings, parser_budgets, tech, order):
    settings.DATA_UPLOAD_MAX_NUMBER_FIELDS = 10
    # The amendment and price list forms' budgets are checked with their own pages.
    assert set(request_limits.FIELD_LIMITS) == {
        "results:enter",
        "results:record-call",
        "results:correct-call",
        "reports:amend",
        "billing:publish",
    }
    body, observed = parser_budgets
    client = Client(enforce_csrf_checks=True)
    client.force_login(tech)
    for url in (
        reverse("results:complete", args=[order.pk]),
        reverse("results:order", args=[order.pk]),
        reverse("accessions:order-detail", args=[order.pk]),
        reverse("results:enter", args=[0]),
    ):
        observed.clear()
        response = client.post(url, body, content_type="application/x-www-form-urlencoded")
        assert response.status_code in (403, 404, 405)
        assert all(n == settings.DATA_UPLOAD_MAX_NUMBER_FIELDS for n in observed), (url, observed)
