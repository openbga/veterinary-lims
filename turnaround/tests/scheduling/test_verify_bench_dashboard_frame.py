"""Neighboring cases for the second Bench and Administrator dashboard review."""

import re

import pytest
from django.test.utils import override_script_prefix
from django.urls import reverse, reverse_lazy
from django.utils.functional import lazy

from core.dashboards import Part

from .test_review_bench_frame import DashboardText, Links, by_key, change_declaration
from .test_selectors import order_at  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def dashboard(client, make_user):
    client.force_login(make_user("verify-dashboard-admin", "admin"))
    return lambda role: client.get(reverse("dashboard"), {"view": role})


@pytest.mark.parametrize("slot", ["part", "folded", "row", "statement"])
@pytest.mark.parametrize("broken", [False, True], ids=["valid", "broken"])
def test_all_deferred_destinations_resolve_with_the_declaration(
    dashboard, monkeypatch, slot, broken
):
    url = reverse_lazy("missing-example-queue" if broken else "accessions:worklists")
    index = reverse("accessions:worklists")
    part = {"key": "example", "label": "Example", "count": 1, "url": index}
    row = {
        "key": "section-example",
        "label": "Example section",
        "count": 1,
        "url": index,
        "parts": [part],
    }
    folded = {"label": "1 section with no open orders", "count": 1, "url": index}
    if slot == "statement":
        role, key, sibling = "admin", "jobs.scheduler", "jobs.notices_failed"
        measured = {"text": "Running", "at": None, "alert": False, "url": url}
    else:
        role, key, sibling = "technologist", "accessions.sections", "accessions.undecided"
        {"row": row, "part": part, "folded": folded}[slot]["url"] = url
        measured = {"rows": [row], "folded": folded}

    change_declaration(monkeypatch, key, measure=lambda user, today: measured)
    response = dashboard(role)
    figures = by_key(response)
    assert not figures[sibling]["failed"]
    shown = figures[key]
    assert shown["failed"] is broken
    if broken:
        assert shown["count"] is None
        assert "could not be counted" in DashboardText(response).words
    else:
        if slot == "statement":
            address = shown["url"]
        elif slot == "folded":
            address = shown["folded"]["url"]
        elif slot == "part":
            address = shown["rows"][0]["parts"][0]["url"]
        else:
            address = shown["rows"][0]["url"]
        assert isinstance(address, str) and address == index


@pytest.mark.parametrize("slot", ["figure", "part"])
def test_measured_figure_guards_deferred_url_names_and_part_parameters(
    dashboard, monkeypatch, slot
):
    def unavailable():
        raise ValueError("Destination unavailable")

    broken = lazy(unavailable, str)()
    if slot == "figure":
        change_declaration(monkeypatch, "jobs.notices_failed", url=broken)
    else:
        change_declaration(
            monkeypatch,
            "jobs.notices_failed",
            parts=(Part("retrying", "Waiting", {"state": broken}),),
        )
    response = dashboard("admin")
    figures = by_key(response)
    assert figures["jobs.notices_failed"]["failed"]
    assert not figures["jobs.scheduler"]["failed"]
    assert "could not be counted" in DashboardText(response).words


@pytest.mark.parametrize("count", [0, 1])
def test_a_part_in_a_zero_count_row_decides_the_group_message(dashboard, monkeypatch, count):
    link = reverse("accessions:worklists")
    part = {"key": "waiting", "label": "Awaiting retry", "count": count, "url": link}
    row = {"key": "sample", "label": "Example", "count": 0, "parts": [part], "url": link}
    change_declaration(
        monkeypatch,
        "accessions.sections",
        measure=lambda user, today: {"rows": [row], "folded": None},
    )
    response = dashboard("technologist")
    group = next(group for group in response.context["figure_groups"] if group["key"] == "now")
    assert all(item["count"] == 0 for item in group["figures"])
    assert group["clear"] is (count == 0)
    assert ("nothing waiting" in DashboardText(response).words) is (count == 0)
    assert f'aria-label="Example, Awaiting retry: {count}"'.encode() in response.content


def test_statement_without_a_destination_is_readable_without_a_link(dashboard, monkeypatch):
    change_declaration(
        monkeypatch,
        "jobs.scheduler",
        measure=lambda user, today: {
            "text": "Example status",
            "at": None,
            "alert": True,
            "url": None,
        },
    )
    response = dashboard("admin")
    assert not by_key(response)["jobs.scheduler"]["failed"]
    assert "example status" in DashboardText(response).words
    assert all(anchor.get("href") not in ("", "None") for anchor in Links(response).anchors)


def find_orders_steps(response):
    return next(
        task["steps"]
        for task in response.context["page_documentation"]["tasks"]
        if task["title"] == "Find orders that need attention"
    )


def test_pathologist_help_points_to_cases_and_keeps_sections_on_the_bench(client, make_user):
    client.force_login(make_user("pathologist-help", "pathologist"))
    response = client.get(reverse("dashboard"))
    assert response.context["dashboard"].key == "pathologist"
    assert response.context["turnaround"] is None
    steps = find_orders_steps(response)
    assert "accessions.sections" not in by_key(response)
    assert "results.your_cases" in by_key(response)
    assert any("[[Pathologist]]" in s and "[[Your cases]]" in s for s in steps)
    assert any("[[Your cases waiting on other sections]]" in s for s in steps)
    assert all("pathologist" not in s.casefold() for s in steps if "[[Turnaround by section]]" in s)


def test_named_bench_help_destination_is_visible_with_work(dashboard, order_at, chem):  # noqa: F811
    order_at("2024-12-20T10:00:00+00:00", chem)
    response = dashboard("technologist")
    assert len(by_key(response)["accessions.sections"]["rows"]) == 1
    body = " ".join(DashboardText(response).words)
    for step in find_orders_steps(response):
        if "[[STAT]]" in step:
            for label in re.findall(r"\[\[(.*?)\]\]", step):
                assert label.lower() in body, label


def test_reusable_folded_link_resolves_for_each_request(client, make_user, monkeypatch):
    # A provider can reuse the overview link while recomputing its rows and count.
    folded = {"count": 1, "label": "One quiet section", "url": reverse_lazy("accessions:worklists")}
    change_declaration(
        monkeypatch,
        "accessions.sections",
        measure=lambda user, today: {"rows": [], "folded": folded},
    )
    client.force_login(make_user("shared-overview", "technologist"))
    for prefix in ("/first", "/second"):
        # WSGI sets the URL prefix from each request's SCRIPT_NAME.
        with override_script_prefix(prefix):
            response = client.get("/", SCRIPT_NAME=prefix)
            figure = by_key(response)["accessions.sections"]
            expected = reverse("accessions:worklists")
            assert any(
                a.get("href") == expected and "vr-queue-link" in a.get("class", "")
                for a in Links(response).anchors
            ), (expected, figure["folded"]["url"])
