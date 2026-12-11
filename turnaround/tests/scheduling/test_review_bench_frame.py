# ruff: noqa: F811 -- order_at is an imported pytest fixture.
"""Independent checks for the Bench and Administrator dashboard additions."""

from dataclasses import replace
from datetime import UTC, date, datetime
from html.parser import HTMLParser

import pytest
from django.apps import apps
from django.db import connection
from django.test import modify_settings
from django.urls import NoReverseMatch, reverse, reverse_lazy
from django.utils import timezone

from catalog.models import Section
from core import dashboards
from turnaround.models import Holiday, Target

from .test_selectors import order_at  # noqa: F401

pytestmark = pytest.mark.django_db


class Links(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.anchors = []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.anchors.append(dict(attrs))


class DashboardText(HTMLParser):
    """Visible text in the dashboard body, excluding the separate help drawer."""

    def __init__(self, response):
        super().__init__()
        self.div_depth = 0
        self.words = []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "div" and (
            self.div_depth or "vr-dashboard" in dict(attrs).get("class", "").split()
        ):
            self.div_depth += 1

    def handle_endtag(self, tag):
        if tag == "div" and self.div_depth:
            self.div_depth -= 1

    def handle_data(self, data):
        if self.div_depth:
            self.words.append(data.strip().lower())


@pytest.fixture
def admin_page(client, make_user):
    client.force_login(make_user("frame-admin", "admin"))
    return lambda role: client.get(reverse("dashboard"), {"view": role})


def by_key(response):
    assert response.status_code == 200
    return {row["key"]: row for row in response.context["figures"]}


def change_declaration(monkeypatch, key, **changes):
    dashboards.figures()
    original = dashboards._FIGURES[key]
    monkeypatch.setitem(dashboards._FIGURES, key, replace(original, **changes))


@pytest.mark.parametrize(
    ("key", "role", "other"),
    [
        ("accessions.sections", "technologist", "accessions.undecided"),
        ("jobs.scheduler", "admin", "jobs.notices_failed"),
        ("jobs.failed", "admin", "jobs.scheduler"),
    ],
)
@pytest.mark.parametrize("failure", ["database", "parameters", "link"])
def test_failure_is_local(admin_page, monkeypatch, key, role, other, failure, caplog):
    def measure(user, today):
        if failure == "database":
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1/0")
        if failure == "parameters":
            raise ValueError("synthetic parameters")
        return reverse("core:no-such-destination")

    change_declaration(monkeypatch, key, measure=measure)
    response = admin_page(role)
    figures = by_key(response)
    assert figures[key]["failed"] and figures[key]["count"] is None
    assert not figures[other]["failed"]
    assert b"Could not be counted" in response.content
    assert key in caplog.text
    assert "synthetic parameters" not in caplog.text


def test_failed_scheduler_has_no_self_link(admin_page, monkeypatch):
    def no_link(user, today):
        raise NoReverseMatch("Unregistered destination")

    change_declaration(monkeypatch, "jobs.scheduler", measure=no_link)
    response = admin_page("admin")
    assert by_key(response)["jobs.scheduler"]["failed"]
    assert not [a for a in Links(response).anchors if a.get("href") == ""]


@pytest.mark.parametrize("key", ["jobs.scheduler", "accessions.sections"])
def test_lazy_list_address_failure_is_local(admin_page, client, monkeypatch, key):
    # Django's reverse_lazy is an address that is resolved only when displayed.
    broken = reverse_lazy("no-such-queue")
    if key == "jobs.scheduler":
        measured = {"url": broken, "text": "Running", "alert": False, "at": None}
        role = "admin"
    else:
        row = dict(key="example", url=broken, label="Example section", count=1, parts=[], note="")
        measured = {"rows": [row], "folded": None}
        role = "technologist"
    change_declaration(monkeypatch, key, measure=lambda user, today: measured)
    client.raise_request_exception = False
    response = admin_page(role)
    figures = by_key(response)
    assert figures[key]["failed"]
    assert any(not item["failed"] for item in figures.values())
    assert b"Could not be counted" in response.content


@pytest.mark.parametrize(
    "role,key",
    [
        ("technologist", "accessions.sections"),
        ("admin", "jobs.scheduler"),
        ("admin", "jobs.failed"),
    ],
)
def test_restricted_declaration_is_never_measured(admin_page, monkeypatch, role, key):
    def measure(user, today):
        pytest.fail("An unreadable list was counted")

    change_declaration(
        monkeypatch, key, query=dashboards.Readers(("admin",), "review_only"), measure=measure
    )
    assert key not in by_key(admin_page(role))


def test_disabled_app_takes_statements_and_measured_figures_with_it(admin_page):
    assert "jobs.scheduler" in by_key(admin_page("admin"))
    with modify_settings(INSTALLED_APPS={"remove": ["jobs"]}):
        assert not apps.is_installed("jobs")
        shown = by_key(admin_page("admin"))
    assert not any(key.startswith("jobs.") for key in shown)


def test_disabled_app_takes_its_rowset_with_it(admin_page):
    assert "accessions.sections" in by_key(admin_page("technologist"))
    # Exercise declaration discovery alone. Other apps depend on Accessions' models.
    with modify_settings(INSTALLED_APPS={"remove": ["accessions"]}):
        assert "accessions.sections" not in {item.key for item in dashboards.figures()}


def test_switching_off_turnaround_removes_its_section_parts(admin_page, order_at, chem):
    order_at("2024-12-20T10:00:00+00:00", chem)

    def part_keys():
        (row,) = by_key(admin_page("technologist"))["accessions.sections"]["rows"]
        return [part["key"] for part in row["parts"]]

    assert part_keys() == ["stat", "overdue", "due_today"]
    with modify_settings(INSTALLED_APPS={"remove": ["turnaround"]}):
        assert not apps.is_installed("turnaround")
        assert part_keys() == ["stat"]


@pytest.mark.parametrize(("demo_setting", "word"), [("target", "target"), ("holiday", "holiday")])
def test_bench_preserves_demonstration_deadline_labels(
    admin_page, order_at, chem, demo_setting, word, monkeypatch
):
    order_at("2024-12-20T10:00:00+00:00", chem)
    Target.objects.create(test=chem, business_days=1, is_demo=demo_setting == "target")
    Holiday.objects.create(
        day=date(2024, 12, 23), name="Sample closure", is_demo=demo_setting == "holiday"
    )

    def labels(response):
        html = " ".join(DashboardText(response).words)
        return f"demonstration {word}" in html

    monkeypatch.setattr(timezone, "now", lambda: datetime(2024, 12, 24, 17, tzinfo=UTC))
    assert labels(admin_page("supervisor"))
    response = admin_page("technologist")
    (row,) = by_key(response)["accessions.sections"]["rows"]
    assert next(p["count"] for p in row["parts"] if p["key"] == "due_today") == 1
    assert labels(response)


def test_reused_retired_names_distinguish_section_part_destinations(
    admin_page, order_at, chem, titre, clinpath, serology
):
    order_at("2024-12-20T10:00:00+00:00", chem, titre)
    Section.objects.filter(pk__in=[clinpath.pk, serology.pk]).update(
        name="Example bench", is_active=False
    )
    response = admin_page("technologist")
    rows = by_key(response)["accessions.sections"]["rows"]
    assert len(rows) == 2
    urls = {part["url"] for row in rows for part in row["parts"]}
    labels = [a["aria-label"] for a in Links(response).anchors if a.get("href") in urls]
    assert len(set(labels)) == len(urls)


@pytest.mark.parametrize(
    ("page", "field", "value"),
    [
        ("turnaround:worklist", "deadline", "due_tomorrow"),
        ("turnaround:worklist", "section", "absent"),
        ("turnaround:worklist", "section", "-1"),
        ("turnaround:worklist", "section", "9223372036854775808"),
        ("accessions:worklist", "priority", "urgent"),
        ("announcement-list", "state", "unknown"),
        ("accessions:specimen-list", "decision", "undecided"),
        ("accessions:specimen-list", "cancelled", "maybe"),
        ("accessions:specimen-list", "received_to", "2024-02-30"),
    ],
)
def test_invalid_link_filters_show_no_rows(client, make_user, order_at, chem, page, field, value):
    order_at("2024-12-20T10:00:00+00:00", chem)
    client.force_login(make_user("filter-check", "admin"))
    args = [chem.section_id] if page == "accessions:worklist" else []
    response = client.get(reverse(page, args=args), {field: value})
    assert response.status_code in (200, 400, 404)
    if response.status_code == 200:
        assert response.context["page_obj"].paginator.count == 0


@pytest.mark.parametrize("segment", ["no-section", "-1", "9223372036854775808"])
def test_invalid_worklist_address_is_refused(client, make_user, segment):
    client.force_login(make_user("worklist-check", "technologist"))
    response = client.get(reverse("accessions:worklists") + segment + "/")
    assert response.status_code in (400, 404)


def test_bench_help_does_not_direct_every_reader_to_the_removed_panel(admin_page):
    response = admin_page("technologist")
    assert response.context["turnaround"] is None
    tasks = response.context["page_documentation"]["tasks"]
    for task in tasks:
        steps = " ".join(task["steps"])
        if "In [[Turnaround by section]]" in steps and "[[All sections]]" in steps:
            # Shared instructions for the other roles can stay if their scope is clear.
            assert any(
                role in (task["title"] + steps).casefold()
                for role in ("dashboard", "role", "technologist", "pathologist", "bench")
            )
