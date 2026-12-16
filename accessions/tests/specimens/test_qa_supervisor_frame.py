"""Independent checks of the supervisor panel through the rendered dashboard."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from django.db import connection, connections
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.urls import reverse, reverse_lazy
from django.utils import timezone

from accessions.specimen_list import SPECIMEN_LIST
from accessions.specimens import correct_specimen
from core import dashboards
from core.lists import ListQuery
from indicators.charts import line_chart
from indicators.tests.receipt_tables import receipt_tables

pytestmark = pytest.mark.django_db
KEY = "accessions.receipt_outcomes"


def board(client):
    return client.get(reverse("dashboard"), {"view": "supervisor"})


def panel(response):
    assert response.status_code == 200
    return next(f for f in response.context["figures"] if f["key"] == KEY)


@pytest.mark.parametrize("fault", ["database", "template", "deferred-link"])
def test_failure_in_a_panel_leaves_other_figures_readable(client, sup, monkeypatch, fault):
    client.force_login(sup)
    dashboards.figures()
    declaration = dashboards._FIGURES[KEY]

    def unavailable(user, today):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 / 0")

    def broken_link(user, today):
        data = declaration.measure(user, today)
        data["url"] = reverse_lazy("qa-missing-list")
        return data

    change = {
        "database": {"measure": unavailable},
        "template": {"template": "qa/missing.html"},
        "deferred-link": {"measure": broken_link},
    }[fault]
    monkeypatch.setitem(dashboards._FIGURES, KEY, replace(declaration, **change))
    client.raise_request_exception = False
    response = board(client)
    assert panel(response)["failed"]
    assert b"Could not be counted" in response.content
    assert all(not f["failed"] for f in response.context["figures"] if f["key"] != KEY)


@pytest.mark.parametrize("length", [0, 1])
@pytest.mark.parametrize("share", [None, Decimal("0.0"), Decimal("50.0")])
def test_chart_accepts_a_table_of_one_month_or_none(length, share):
    day = date(2024, 2, 1)
    chart = line_chart([day] * length, [share] * length, percent=True)
    if not length or share is None:
        assert chart is None
        return
    assert len(chart["points"]) == 1
    point = chart["points"][0]
    assert (point["month"], point["share"]) == (day, share)
    html = render_to_string("includes/line_chart.html", {"chart": chart, "title": "Rejected share"})
    assert "February 2024" in html and f"{share}%" in html


def test_chart_and_adjacent_table_convey_values_and_gaps_without_colour(
    client, sup, add, monkeypatch
):
    add(decision="accepted")
    future = timezone.now() + timedelta(days=70)
    monkeypatch.setattr(timezone, "now", lambda: future)
    client.force_login(sup)
    response = client.get(panel(board(client))["data"]["url"])
    data = receipt_tables(response)
    chart = data["chart"]
    assert [(p["month"], p["share"]) for p in chart["points"]] == [
        (m["first"], m["rejected_share"])
        for m in [*data["months"], data["current"]]
        if m["rejected_share"] is not None
    ]
    html = response.content.decode()
    assert 'role="img" aria-labelledby="rejected-chart-title"' in html
    assert 'id="rejected-chart-title">Rejected share' in html
    assert "A gap means there was no denominator." in html
    assert '<th scope="row">Share</th>' in html
    assert "0.0%</a>" in html and "—</span>" in html


def test_history_is_on_indicators_and_the_dashboard_groups_only_current_figures(
    client, sup, add, monkeypatch
):
    add(decision="accepted")
    future = timezone.now() + timedelta(days=70)
    monkeypatch.setattr(timezone, "now", lambda: future)
    client.force_login(sup)
    response = board(client)
    data = receipt_tables(client.get(panel(response)["data"]["url"]))
    assert data["current"]["decided"] == data["previous"]["decided"] == 0
    assert sum(m["decided"] for m in data["months"]) == 1
    doing = next(g for g in response.context["figure_groups"] if g["key"] == "doing")
    assert b"Nothing counted yet" in response.content and doing["clear"]


def test_workload_comparison_includes_its_share_of_all_decided(client, sup, add):
    add(decision="accepted")
    client.force_login(sup)
    response = board(client)
    assert panel(response)["data"]["current"]["decided"] == 1
    html = client.get(panel(response)["data"]["url"]).content.decode()
    row = html.split('<th scope="row">Decisions</th>')[1].split("</tr>", 1)[0]
    # Ruled (S7): the shares are of specimens decided, given for the rejected and deviation rows;
    # the decided row is the workload they are shares of, and shows its counts only.
    assert "%" not in row and "no share" not in row


def test_administrator_can_choose_supervisor_and_a_denied_list_is_never_measured(
    client, make_user, monkeypatch
):
    admin = make_user("example-supervisor-choice", "admin")
    client.force_login(admin)
    assert not panel(board(client))["failed"]
    original = ListQuery.readable

    def restricted(self, roles, capabilities):
        if self is SPECIMEN_LIST:
            return False
        return original(self, roles, capabilities)

    monkeypatch.setattr(ListQuery, "readable", restricted)
    decl = dashboards._FIGURES[KEY]
    spy = Mock(wraps=decl.measure)
    monkeypatch.setitem(dashboards._FIGURES, KEY, replace(decl, measure=spy))
    response = board(client)
    assert response.status_code == 200 and response.context["dashboard"].key == "supervisor"
    assert KEY not in {f["key"] for f in response.context["figures"]}
    assert b'data-figure="accessions.receipt_outcomes"' not in response.content
    assert client.get(reverse("accessions:specimen-list")).status_code == 403
    spy.assert_not_called()


def test_supervisor_page_query_budget_with_growing_decision_and_reason_counts(
    client, sup, add, leaked
):
    client.force_login(sup)

    def measured():
        with CaptureQueriesContext(connection) as queries:
            data = panel(board(client))["data"]
        return len(queries), data["current"]["decided"]

    board(client)
    add(decision="accepted")
    first, count = measured()
    assert count == 1
    for _ in range(8):
        add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Synthetic example.")
    assert measured() == (first, 9)


@pytest.mark.django_db(transaction=True)
def test_a_committed_correction_never_puts_a_rejection_reason_beside_zero_rejections(
    client, sup, cs, add, leaked
):
    accepted = add(decision="accepted")
    client.force_login(sup)

    def reject():
        try:
            correct_specimen(
                actor=cs,
                specimen_id=accepted.pk,
                expected_revision=accepted.revision,
                reason="Updated receipt assessment.",
                decision="rejected",
                rejection_reason=leaked.pk,
                reason_shown=leaked.label,
                rejection_note="Leaked.",
            )
        finally:
            connections.close_all()

    committed = []

    def between(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if (
            not committed
            and "DATE_TRUNC" in sql.upper()
            and '"accessions_specimen"' in sql
            and "GROUP BY" in sql
        ):
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(reject).result(timeout=20)
            committed.append(True)
        return result

    with connection.execute_wrapper(between):
        response = client.get(reverse("indicators:overview"))
    current = receipt_tables(response)["current"]
    assert committed
    assert current["rejected"] == sum(r["count"] for r in current["reasons"])


@pytest.mark.parametrize("identity", ["portal", "no-role", "anonymous"])
def test_people_without_a_staff_list_cannot_open_the_supervisor_panel(
    client, make_user, clinic, identity
):
    if identity == "portal":
        client.force_login(make_user("qa-portal", client=clinic))
    if identity == "no-role":
        client.force_login(make_user("qa-no-role"))
    response = board(client)
    assert response.status_code in (302, 403)
    assert b'data-figure="accessions.receipt_outcomes"' not in response.content
    assert client.get(reverse("accessions:specimen-list")).status_code in (302, 403)


def test_chart_segments_follow_the_displayed_table_shares_and_skip_missing_values():
    shares = [Decimal("25.0"), Decimal("0.0"), None, Decimal("50.0")]
    months = [
        {"first": date(2024, index, 1), "rejected_share": share}
        for index, share in enumerate(shares, start=1)
    ]
    chart = line_chart([m["first"] for m in months], shares, percent=True)
    points = chart["points"]
    assert [point["month"] for point in points] == [months[i]["first"] for i in (0, 1, 3)]
    assert [point["share"] for point in points] == [shares[i] for i in (0, 1, 3)]
    assert [point["y"] for point in points] == [
        (chart["baseline"] + chart["pad"]) / 2,
        chart["baseline"],
        chart["pad"],
    ]
    assert chart["lines"] == [
        " ".join(f"{p['x']},{p['y']}" for p in segment) for segment in (points[:2], points[2:])
    ]
