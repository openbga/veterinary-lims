"""Train verification for the optional reports integration at the Accessions boundary."""

import ast
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from django.apps import apps
from django.db import connection
from django.test import modify_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.models import Accession, Status
from accessions.orders import reported_status
from accessions.tests.order_fixtures import place
from reports.tests.conftest import finish, release

KEY = "accessions.deviation_unconsulted"


def board(client):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    return {f["key"]: f for f in response.context["figures"]}


def deviation(add, **extra):
    return add(
        decision="deviation",
        deviation="Temperature above the requested range.",
        report_statement="Interpret the synthetic result with the receipt note.",
        **extra,
    )


def listed(client, url):
    response = client.get(url)
    assert response.status_code == 200
    page = response.context["page_obj"]
    rows = {row.pk for row in page}
    assert len(rows) == page.paginator.count
    return rows


def test_refinement_tracks_any_final_version_and_counts_specimens(
    client, cs, accession, add, reviewed_order, releaser, tech, second, specimen, chem, receive, rex
):
    client.force_login(cs)
    one, two = deviation(add), deviation(add)
    another = receive(animals=[rex])
    separate = deviation(add, accession_id=another.pk, subject=another.subjects.get().pk)
    deviation(add, client_consulted=True, client_asked=True)

    def check(expected):
        figure = board(client)[KEY]
        assert not figure["failed"]
        assert parse_qs(urlsplit(figure["url"]).query) == {
            "decision": ["deviation"],
            "consulted": ["no"],
            "cancelled": ["no"],
            "final_report": ["no"],
        }
        assert figure["count"] == len(expected)
        assert listed(client, figure["url"]) == expected

    all_three = {one.pk, two.pk, separate.pk}
    check(all_three)
    assert release(releaser, accession).version.kind == "preliminary"
    check(all_three)
    finish(second, tech, releaser)
    assert release(releaser, accession).version.kind == "final"
    check({separate.pk})
    place(tech, specimen, chem)
    accession.refresh_from_db()
    assert accession.status == Status.PRELIMINARY
    check({separate.pk})


def test_removing_reports_restores_the_original_deviations_figure_and_link(
    client, cs, accession, add, reviewed_order, releaser
):
    client.force_login(cs)
    sample = deviation(add)
    assert board(client)[KEY]["count"] == 1
    assert release(releaser, accession).version.kind == "final"
    enabled = board(client)[KEY]
    assert enabled["count"] == 0 and listed(client, enabled["url"]) == set()
    with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
        assert not apps.is_installed("reports")
        figures = board(client)
        assert "reports.unreleased" not in figures
        shown = figures[KEY]
        observed = (
            shown["count"],
            listed(client, shown["url"]),
            parse_qs(urlsplit(shown["url"]).query),
        )
        assert observed == (
            1,
            {sample.pk},
            {"decision": ["deviation"], "consulted": ["no"], "cancelled": ["no"]},
        )
    assert board(client)[KEY]["count"] == 0


def test_disabled_reports_filter_does_not_narrow_the_specimens_list(
    client, cs, accession, add, reviewed_order, releaser
):
    sample = deviation(add)
    release(releaser, accession)
    client.force_login(cs)
    url = reverse("accessions:specimen-list")
    assert sample.pk not in listed(client, url + "?final_report=no")
    with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
        response = client.get(url, {"final_report": "no"})
        assert response.status_code == 200
        assert sample.pk in {row.pk for row in response.context["page_obj"]}
        assert "final_report" not in response.context["filter_form"].fields


@pytest.mark.xfail(
    strict=True,
    reason="Ruled (the reviewer's note): config/urls.py includes every app's addresses "
    "unconditionally, as the earlier apps (results, labels and the rest) are; no change.",
)
def test_dashboard_address_resolves_when_starting_without_reports():
    script = """
from django.conf import settings
settings.INSTALLED_APPS = [app for app in settings.INSTALLED_APPS if app.split('.')[0] != 'reports']
import django
django.setup()
from django.urls import reverse
from django.apps import apps
assert not apps.is_installed("reports")
assert reverse('dashboard') and reverse('accessions:specimen-list')
"""
    outcome = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"},
        capture_output=True,
        text=True,
    )
    assert outcome.returncode == 0, outcome.stderr.strip().splitlines()[-1]


def test_accessions_production_modules_have_no_static_reports_import():
    root = Path(__file__).resolve().parents[2] / "accessions"
    imports = []
    for path in root.rglob("*.py"):
        if "tests" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module or ""]
            else:
                continue
            imports.extend(
                (path.relative_to(root), n) for n in names if n.split(".")[0] == "reports"
            )
    assert imports == []


def test_status_reader_is_active_only_while_reports_is_installed(
    accession, reviewed_order, releaser
):
    release(releaser, accession)
    assert reported_status(accession.pk) == Status.FINAL
    with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
        with CaptureQueriesContext(connection) as queries:
            observed = reported_status(accession.pk)
        assert observed is None
        assert not any('"reports_reportversion"' in q["sql"] for q in queries)
    assert reported_status(accession.pk) == Status.FINAL


@pytest.mark.xfail(
    strict=True,
    reason="Ruled (T2): a follow-up. Converging means asking the reports rule on every order "
    "event of every accession, which reads the reports tables where they do not exist yet (the "
    "earlier items' upgrade tests run the order services with reports unapplied); switching the "
    "reports app off after releasing versions is outside what this item supports.",
)
def test_after_reports_returns_the_next_order_change_restores_the_report_based_status(
    client, accession, reviewed_order, releaser, tech, specimen, titre
):
    release(releaser, accession)
    with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
        added = place(tech, specimen, titre)[0]
        assert Accession.objects.get(pk=accession.pk).status == Status.IN_PROGRESS
    # The accepted new review is work for the next version of the already released accession.
    finish(added, tech, releaser)
    assert reported_status(accession.pk) == Status.PRELIMINARY
    client.force_login(releaser)
    rows = listed(client, reverse("accessions:list") + "?status=preliminary")
    assert (Accession.objects.get(pk=accession.pk).status, rows) == (
        Status.PRELIMINARY,
        {accession.pk},
    )


def test_queue_definition_describes_active_deviation_filters(client, cs):
    client.force_login(cs)
    assert "no final report" in board(client)[KEY]["definition"].lower()
    with modify_settings(INSTALLED_APPS={"remove": ["reports"]}):
        assert "final report" not in board(client)[KEY]["definition"].lower()
