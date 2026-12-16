# ruff: noqa: F811, B023 (imported fixtures; each hook runs inside its own loop pass)
"""Verification of the supervisor dashboard's review round 3 (head 5213327): S2 and S3 at a month's
edge in zones far from UTC, with decisions corrected on another connection at every point of the
page's work; S4 for a chart and a drawing failure; the page's query count with decisions over
thirteen months and many reasons (the one statement). Synthetic records only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.dashboard import outcomes
from accessions.specimen_models import Decision, RejectionReason, Specimen
from accessions.specimens import correct_specimen
from indicators import views
from indicators.tests.receipt_tables import receipt_tables

from .test_qa_supervisor_outcomes import (  # noqa: F401 - fixtures
    OUTCOME_COUNTS,
    at,
    dashboard,
    linked_specimens,
    record,
)

pytestmark = pytest.mark.django_db
KEY = "accessions.receipt_outcomes"


def local(zone, *parts):
    return datetime(*parts, tzinfo=ZoneInfo(zone))


def _reading(data):
    def month(m):
        return (
            m["decided"],
            m["rejected"],
            m["deviation"],
            [(r["code"], r["count"]) for r in m["reasons"]],
        )

    return (
        month(data["current"]),
        month(data["previous"]),
        [m["decided"] for m in data["months"]],
        data["current"]["decided"],
        data["previous"]["decided"],
    )


def _consistent(data):
    for m in (data["current"], data["previous"]):
        assert m["rejected"] == sum(r["count"] for r in m["reasons"])  # under five reasons here
        assert m["decided"] >= m["rejected"] + m["deviation"]
    assert data["months"][-1]["decided"] == data["previous"]["decided"]


def _links_agree(client, data):
    for m in (data["current"], data["previous"]):
        for key in OUTCOME_COUNTS:
            assert linked_specimens(client, m[f"{key}_url"])[0] == m[key], (m["first"], key)
        for reason in m["reasons"]:
            assert linked_specimens(client, reason["url"])[0] == reason["count"]


def _correct(cs, specimen, reason, **decision):
    specimen = Specimen.objects.get(pk=specimen.pk)
    return correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Synthetic corrected receipt assessment.",
        **decision,
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Pago_Pago"])
def test_decisions_corrected_at_a_months_edge_never_split_the_panel(
    settings, at, record, dashboard, client, cs, monkeypatch, zone
):
    settings.TIME_ZONE = zone
    leaked = RejectionReason.objects.create(code="VLEAK", label="Synthetic leaked container")
    record(local(zone, 2026, 6, 30, 23, 0), Decision.DEVIATION)
    record(local(zone, 2026, 6, 1, 0, 0, 30), Decision.REJECTED, reason=leaked)
    # The page took its laboratory day, June 30, just before midnight; the clock then passed
    # midnight. Every reading below is of that page day.
    monkeypatch.setattr(views, "laboratory_today", lambda: date(2026, 6, 30))
    page_clock = local(zone, 2026, 7, 1, 0, 0, 30)

    def pair():
        """June's acceptance and May's last-minute rejection, both to be corrected on another
        connection: each correction moves its specimen to July 1, out of the page's window."""
        a = record(local(zone, 2026, 6, 15, 12), Decision.ACCEPTED)
        b = record(local(zone, 2026, 5, 31, 23, 59), Decision.REJECTED, reason=leaked)
        at(page_clock)
        return a, b

    def write(a, b):
        try:
            _correct(
                cs,
                a,
                leaked,
                decision="rejected",
                rejection_reason=leaked.pk,
                reason_shown=leaked.label,
                rejection_note="Synthetic.",
            )
            _correct(cs, b, leaked, decision="accepted")
        finally:
            connections.close_all()

    seen = []

    def counting(execute, sql, params, many, context):
        if '"accessions_specimen"' in sql or "SET TRANSACTION ISOLATION" in sql:
            seen.append(sql)
        return execute(sql, params, many, context)

    pair()
    with connection.execute_wrapper(counting):
        dashboard()
    points = len(seen)
    assert points >= 1
    changed, sides = 0, set()
    for point in range(1, points + 1):
        a, b = pair()
        _, data = dashboard()
        _consistent(data)
        before = _reading(data)
        fired = []
        with ThreadPoolExecutor(max_workers=1) as worker:

            def step(execute, sql, params, many, context, point=point, a=a, b=b):
                result = execute(sql, params, many, context)
                if '"accessions_specimen"' in sql or "SET TRANSACTION ISOLATION" in sql:
                    fired.append(sql)
                    if len(fired) == point:
                        worker.submit(write, a, b).result(timeout=20)
                return result

            with connection.execute_wrapper(step):
                _, during_data = dashboard()
        assert len(fired) >= point
        _consistent(during_data)
        _, after_data = dashboard()
        after = _reading(after_data)
        assert _reading(during_data) in (before, after), (zone, point, fired[point - 1][:300])
        _links_agree(client, after_data)
        changed += before != after
        sides.add(_reading(during_data) == after)
    assert changed == points  # every correction left the page's window
    assert sides == {True, False}  # some writes landed before the panel's reading, some after


@pytest.mark.parametrize("fault", ["share", "drawing"])
def test_a_share_or_drawing_failure_fails_the_panel_alone(client, sup, add, monkeypatch, fault):
    add(decision="accepted")
    client.force_login(sup)

    class Unprintable:
        def __str__(self):
            raise ValueError("synthetic drawing failure")

    if fault == "share":
        monkeypatch.setattr(outcomes, "share", lambda part, whole: 1 / 0)
    else:
        real = outcomes.receipt_outcomes

        def measured(user, today):
            data = real(user, today)
            data["url"] = Unprintable()
            return data

        import dataclasses

        from core import dashboards

        dashboards.figures()
        panel = dashboards._FIGURES[KEY]
        monkeypatch.setitem(dashboards._FIGURES, KEY, dataclasses.replace(panel, measure=measured))
    response = client.get(reverse("dashboard"), {"view": "supervisor"})
    assert response.status_code == 200
    shown = {f["key"]: f for f in response.context["figures"]}
    assert shown[KEY]["failed"]
    assert b"Could not be counted" in response.content
    assert not any(f["failed"] for key, f in shown.items() if key != KEY)
    assert "accessions.led_sections" in shown


def test_the_page_takes_a_fixed_number_of_queries_over_thirteen_months_and_many_reasons(
    client, sup, at, record
):
    zone = "America/New_York"
    client.force_login(sup)
    now = local(zone, 2026, 12, 10, 12)

    def measured():
        at(now)
        with CaptureQueriesContext(connection) as queries:
            response = client.get(reverse("indicators:overview"))
        data = receipt_tables(response)
        return len(queries), data

    record(local(zone, 2026, 12, 1, 9), Decision.ACCEPTED)
    at(now)
    client.get(reverse("indicators:overview"))
    first, data = measured()
    assert data["current"]["decided"] == 1
    reasons = [
        RejectionReason.objects.create(code=f"VR{n}", label=f"Synthetic reason {n}")
        for n in range(7)
    ]
    for month in range(13):
        moment = local(zone, 2025, 12, 5, 9) + timedelta(days=30 * month)
        record(moment, Decision.REJECTED, reason=reasons[month % 7])
        record(moment, Decision.DEVIATION)
    then, data = measured()
    assert then == first
    assert data["previous"]["reasons"] and sum(m["decided"] for m in data["months"][:-1]) > 0
