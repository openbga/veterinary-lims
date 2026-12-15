# ruff: noqa: F811 -- accession_orders and hour are imported pytest fixtures.
"""Check the train corrections for reports' filters and queue wording."""

import re
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from django import forms
from django.apps import apps
from django.db import connection
from django.test import modify_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions import dashboard as accession_dashboard
from accessions import forms as accession_forms
from accessions import specimen_list
from accessions.tests.order_fixtures import place
from reports.tests.conftest import finish, release
from results.tests.conftest import grant_review

from .test_train_registrations import deviation
from .test_train_unreleased_figures import accession_orders, hour  # noqa: F401

DEVIATIONS = "accessions.deviation_unconsulted"
UNRELEASED = "reports.unreleased"
REPORT_WORDING = "have no final report"
OTHER_WORDING = "have a synthetic matching reference"


@pytest.fixture
def distinct_catalog_filters(monkeypatch):
    """A second installed app adds distinct filters independently of Reports."""
    # Ruled (V3): the fixture, not its assertions. The dashboards are discovered before the
    # registrations are copied, so restoring the copy leaves them as found after discovery
    # (reports' narrowing included), whatever test opened a dashboard first in this process.
    from core.dashboards import figures

    figures()
    for registry in (
        accession_forms.LIST_FILTERS,
        specimen_list.LIST_FILTERS,
        accession_dashboard.DEVIATION_FILTERS,
    ):
        monkeypatch.setattr(registry, "_entries", registry._entries.copy())
    for filter_class in (accession_forms.AccessionFilter, specimen_list.SpecimenFilter):
        monkeypatch.setattr(filter_class, "base_fields", filter_class.base_fields.copy())

    accession_forms.register_list_filter(
        "example_accession",
        forms.ChoiceField(label="Example accession", required=False, choices=[("yes", "Matching")]),
        lambda rows, value: rows.filter(client_reference__startswith="MATCH-"),
        app="catalog",
    )
    specimen_list.register_list_filter(
        "example_specimen",
        forms.ChoiceField(label="Example specimen", required=False, choices=[("yes", "Matching")]),
        lambda rows, value: rows.filter(accession__client_reference__startswith="MATCH-"),
        app="catalog",
    )
    accession_dashboard.narrow_deviations(
        {"example_specimen": "yes"}, wording=OTHER_WORDING, app="catalog"
    )


def dashboard(client, selected=None):
    response = client.get(reverse("dashboard"), {"view": selected} if selected else {})
    assert response.status_code == 200
    figures = {item["key"]: item for item in response.context["figures"]}
    definitions = (
        response.content.decode().split('id="queue-definitions"', 1)[1].split("</dl>", 1)[0]
    )
    return response, figures, definitions


def read_list(client, url, expected, **params):
    response = client.get(url, params)
    assert response.status_code == 200
    page = response.context["page_obj"]
    assert {row.pk for row in page} == expected
    assert page.paginator.count == len(expected)
    return response


def field_is_rendered(response, name):
    in_form = name in response.context["filter_form"].fields
    in_html = f'<select name="{name}"'.encode() in response.content
    assert in_form == in_html
    return in_form


def test_reports_switch_off_and_on_while_another_apps_filters_and_wording_stay(
    client,
    make_user,
    receive,
    rex,
    add,
    releaser,
    tech,
    titre,
    distinct_catalog_filters,
):
    final = receive(animals=[rex], client_reference="MATCH-RELEASED")
    pending = receive(animals=[rex], client_reference="MATCH-WAITING")
    excluded = receive(animals=[rex], client_reference="OTHER-REFERENCE")
    final_specimen, pending_specimen, _excluded_specimen = [
        deviation(add, accession_id=acc.pk, subject=acc.subjects.get().pk)
        for acc in (final, pending, excluded)
    ]
    for specimen in (final_specimen, pending_specimen):
        finish(place(tech, specimen, titre)[0], tech, releaser)
    assert release(releaser, final).version.kind == "final"

    desk = grant_review(make_user("train-round2-desk", "client_services"))
    client.force_login(desk)
    accession_list = reverse("accessions:list")
    specimen_list_url = reverse("accessions:specimen-list")

    def check(enabled):
        response, figures, definitions = dashboard(client, "client_services")
        assert response.context["dashboard"].key == "client_services"
        risk = figures[DEVIATIONS]
        expected_specimens = {pending_specimen.pk}
        expected_accessions = {pending.pk}
        if not enabled:
            expected_specimens.add(final_specimen.pk)
            expected_accessions.add(final.pk)
        filters = {
            "decision": ["deviation"],
            "cancelled": ["no"],
            "consulted": ["no"],
            "example_specimen": ["yes"],
        }
        if enabled:
            filters["final_report"] = ["no"]
        assert not risk["failed"] and risk["count"] == len(expected_specimens)
        assert parse_qs(urlsplit(risk["url"]).query) == filters
        assert (REPORT_WORDING in definitions) is enabled
        assert OTHER_WORDING in definitions
        assert (UNRELEASED in figures) is enabled
        read_list(client, risk["url"], expected_specimens)

        accessions = read_list(
            client,
            accession_list,
            expected_accessions,
            example_accession="yes",
            report="unreleased",
        )
        specimens = read_list(
            client,
            specimen_list_url,
            expected_specimens,
            example_specimen="yes",
            final_report="no",
        )
        for page, application_filter, independent_filter in (
            (accessions, "report", "example_accession"),
            (specimens, "final_report", "example_specimen"),
        ):
            assert field_is_rendered(page, application_filter) is enabled
            assert field_is_rendered(page, independent_filter)
            active = {chip["name"] for chip in page.context["active_filters"]}
            assert (application_filter in active) is enabled and independent_filter in active

        for url, expected, supplied in (
            (
                accession_list,
                expected_accessions,
                {"example_accession": "yes", "report": "unknown"},
            ),
            (
                specimen_list_url,
                expected_specimens,
                {"example_specimen": "yes", "final_report": "unknown"},
            ),
        ):
            invalid = read_list(client, url, set() if enabled else expected, **supplied)
            assert bool(invalid.context["filter_form"].errors) is enabled

    check(enabled=True)
    with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
        assert not apps.is_installed("reports")
        assert apps.is_installed("catalog")
        with CaptureQueriesContext(connection) as queries:
            check(enabled=False)
        assert not any('"reports_' in query["sql"] for query in queries)
    check(enabled=True)


@pytest.mark.parametrize("saved_sort", [None, "received"], ids=["default", "saved-oldest-first"])
def test_the_report_queue_definition_agrees_with_the_linked_order_count_and_oldest_time(
    client,
    accession_orders,
    releaser,
    tech,
    hour,
    saved_sort,
):
    older, (early_order,) = accession_orders(23)
    newer, (late_order, later_order) = accession_orders(24, orders=2)
    first_review = hour(2)
    finish(early_order, tech, releaser)
    second_review = hour(3)
    finish(late_order, tech, releaser)
    hour(4)
    finish(later_order, tech, releaser)
    client.force_login(releaser)
    if saved_sort:
        saved = client.get(reverse("accessions:list"), {"sort": saved_sort})
        assert saved.status_code == 200
        assert saved.context["sort"] == saved_sort

    response, figures, definitions = dashboard(client)
    figure = figures[UNRELEASED]
    # Ruled (T3-V1): the definition promises no order; the list opens in the reader's sort.
    assert "the list opens newest received first" not in definitions
    assert not figure["failed"] and figure["count"] == 2
    assert figure["oldest_at"] == first_review and figure["oldest_label"] == "Oldest review"
    markup = (
        response.content.decode().split(f'data-figure="{UNRELEASED}"', 1)[1].split("</li>", 1)[0]
    )
    rendered = re.search(r'<time datetime="([^"]+)"', markup)
    assert rendered and datetime.fromisoformat(rendered[1]) == first_review

    listed = read_list(client, figure["url"], {older.pk, newer.pk})
    rows = list(listed.context["page_obj"])
    assert {row.pk: row.oldest_unreleased_review for row in rows} == {
        older.pk: first_review,
        newer.pk: second_review,
    }
    # Ruled (T3-V1): newest received first by default; the reader's saved sort otherwise.
    assert [row.pk for row in rows] == (
        [older.pk, newer.pk] if saved_sort else [newer.pk, older.pk]
    ), (
        listed.context["sort"],
        [row.received_at for row in rows],
    )
