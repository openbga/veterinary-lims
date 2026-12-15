"""How the dashboard draws its figures (docs/ui-standards.md, section 12): each group's RowSet as
the section table and each run of other figures as headline tiles; a section row's bar against the
largest row; a figure or part at zero drawn without the tone that marks work."""

import re

import pytest
from django.core.management import call_command
from django.urls import reverse

from accounts.models import User
from core.dashboards import _blocks

pytestmark = pytest.mark.django_db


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


def dashboard(client, username, view=None):
    client.force_login(User.objects.get(username=username))
    return client.get(reverse("dashboard"), {"view": view} if view else {})


def figure_markup(html, key):
    return html.split(f'data-figure="{key}"', 1)[1].split("</li>", 1)[0]


def test_tiles_gather_in_runs_and_each_row_set_is_its_own_table():
    figures = [
        {"key": "a", "kind": "figure"},
        {"key": "b", "kind": "statement"},
        {"key": "c", "kind": "rows"},
        {"key": "d", "kind": "figure"},
        {"key": "e", "kind": "rows"},
    ]
    drawn = [(block["kind"], [f["key"] for f in block["figures"]]) for block in _blocks(figures)]
    assert drawn == [
        ("tiles", ["a", "b"]),
        ("rows", ["c"]),
        ("tiles", ["d"]),
        ("rows", ["e"]),
    ]
    assert _blocks([]) == []


def test_the_bench_dashboard_draws_the_section_table_then_tiles(client, seeded):
    response = dashboard(client, "demo_technologist")
    (now,) = [group for group in response.context["figure_groups"] if group["key"] == "now"]
    assert [block["kind"] for block in now["blocks"]] == ["rows", "tiles"]
    assert [f["key"] for block in now["blocks"] for f in block["figures"]] == [
        f["key"] for f in now["figures"]
    ]
    html = response.content.decode()
    assert 'class="vr-queue-list vr-figure-table"' in html
    (sections,) = now["blocks"][0]["figures"]
    largest = max(row["count"] for row in sections["rows"])
    assert sections["max_count"] == largest
    for row in sections["rows"]:
        bar = f'<progress class="vr-figure-bar" value="{row["count"]}" max="{largest}"'
        assert bar in figure_markup(html, row["key"])
        assert 'aria-hidden="true"' in figure_markup(html, row["key"]).split(bar, 1)[1]
    assert 'class="vr-queue-list vr-figure-tiles" data-group="now"' in html


def test_a_tile_at_zero_has_no_tone_and_a_part_at_zero_is_marked(client, seeded):
    html = dashboard(client, "demo_admin").content.decode()
    failed_jobs = figure_markup(html, "jobs.failed")
    assert 'data-tone="neutral"' in failed_jobs  # the seed has no failed scheduled job
    notices = figure_markup(html, "jobs.notices_failed")
    assert 'data-tone="danger"' in notices  # the seed's one failed notice
    retried = re.search(r'<a href="[^"]*"( data-zero)? aria-label="[^"]*retried[^"]*"', notices)
    assert retried and retried.group(1) == " data-zero"
