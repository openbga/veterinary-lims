"""Verify the round-two rulings on section rows on the bench dashboard."""

from dataclasses import replace
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest
from django.db.models import Q
from django.test import modify_settings
from django.urls import reverse
from django.utils import timezone

from accessions.dashboard import sections
from catalog.models import Section
from catalog.services import update_section
from turnaround.models import Holiday, Target

from .test_review_bench_frame import DashboardText, by_key
from .test_selectors import order_at  # noqa: F401

pytestmark = pytest.mark.django_db

NOW = datetime(2024, 12, 25, 21, tzinfo=UTC)  # Wednesday in New York.
TARGET_NOTE = "some open orders use demonstration targets."
CALENDAR_NOTE = "the calendar includes demonstration holidays."


@pytest.fixture
def bench_page(client, make_user, settings, monkeypatch):
    settings.TIME_ZONE = "America/New_York"
    client.force_login(make_user("verify-bench", "technologist"))

    def read(url=None, params=None):
        with monkeypatch.context() as clock:
            clock.setattr(timezone, "now", lambda: NOW)
            return client.get(url or reverse("dashboard"), params)

    return read


def part_counts(row):
    return {part["key"]: part["count"] for part in row["parts"]}


# ruff: noqa: F811 -- order_at is an imported fixture.
def test_switching_off_one_provider_keeps_other_parts_and_worklist_links(
    bench_page, order_at, chem, monkeypatch
):
    (routine,) = order_at("2024-12-25T16:00:00+00:00", chem)
    order_at("2024-12-25T17:00:00+00:00", chem, priority="stat")
    Target.objects.create(test=chem, business_days=0, is_demo=True)
    by_key(bench_page())  # Load the normal dashboard registrations first.

    (turnaround,) = [p for p in sections.SECTION_ROW_PROVIDERS if p.app == "turnaround"]
    prepare_turnaround = Mock(wraps=turnaround.prepare)
    routine_url = (
        reverse("accessions:worklist", args=[chem.section_id])
        + "?"
        + urlencode({"priority": "routine"})
    )
    catalog = sections.SectionRowProvider(
        app="catalog",
        prepare=Mock(side_effect=lambda rows, today: rows),
        parts=(
            sections.SectionPart(
                "routine",
                "Routine",
                lambda today: Q(priority="routine"),
                lambda section, today: routine_url,
            ),
        ),
    )
    monkeypatch.setattr(
        sections,
        "SECTION_ROW_PROVIDERS",
        [replace(turnaround, prepare=prepare_turnaround), catalog],
    )
    enabled = bench_page()
    (row,) = by_key(enabled)["accessions.sections"]["rows"]
    expected = {"stat": 1, "overdue": 0, "due_today": 2, "routine": 1}
    assert part_counts(row) == expected
    assert TARGET_NOTE in DashboardText(enabled).words
    assert prepare_turnaround.call_count == catalog.prepare.call_count == 1
    prepare_turnaround.reset_mock()
    catalog.prepare.reset_mock()

    with modify_settings(INSTALLED_APPS={"remove": ["turnaround"]}):
        disabled = bench_page()
        (row,) = by_key(disabled)["accessions.sections"]["rows"]
        assert part_counts(row) == {"stat": 1, "routine": 1}
        assert row["count"] == 2 and row["oldest_days"] == 0
        assert TARGET_NOTE not in DashboardText(disabled).words
        assert b", Overdue:" not in disabled.content and b", Due today:" not in disabled.content
        prepare_turnaround.assert_not_called()
        catalog.prepare.assert_called_once()
        (part,) = [part for part in row["parts"] if part["key"] == "routine"]
        listed = bench_page(part["url"])
        assert listed.status_code == 200
        assert [order.pk for order in listed.context["page_obj"]] == [routine.pk]

    (row,) = by_key(bench_page())["accessions.sections"]["rows"]
    assert part_counts(row) == expected
    prepare_turnaround.assert_called_once()


@pytest.mark.parametrize("demonstration", ["target", "calendar"])
def test_a_due_today_order_labels_the_demonstration_setting_that_determined_its_deadline(
    bench_page, order_at, chem, demonstration
):
    use_calendar = demonstration == "calendar"
    receipt = "2024-12-23T16:00:00+00:00" if use_calendar else "2024-12-24T16:00:00+00:00"
    (order,) = order_at(receipt, chem)
    Target.objects.create(test=chem, business_days=1, is_demo=not use_calendar)
    if use_calendar:
        Holiday.objects.create(day=date(2024, 12, 24), name="Example closure", is_demo=True)

    response = bench_page()
    (row,) = by_key(response)["accessions.sections"]["rows"]
    assert part_counts(row) == {"stat": 0, "overdue": 0, "due_today": 1}
    (due_today,) = [part for part in row["parts"] if part["key"] == "due_today"]
    listed = bench_page(due_today["url"])
    assert listed.status_code == 200
    assert [(o.pk, o.due_day) for o in listed.context["page_obj"]] == [(order.pk, NOW.date())]
    words = DashboardText(response).words
    assert (TARGET_NOTE in words) is not use_calendar
    assert (CALENDAR_NOTE in words) is use_calendar


def test_an_unordered_test_with_a_demonstration_target_adds_no_note(
    bench_page, order_at, chem, titre
):
    order_at("2024-12-24T16:00:00+00:00", chem)
    Target.objects.create(test=chem, business_days=1)
    Target.objects.create(test=titre, business_days=1, is_demo=True)
    response = bench_page()
    (row,) = by_key(response)["accessions.sections"]["rows"]
    assert part_counts(row) == {"stat": 0, "overdue": 0, "due_today": 1}
    assert TARGET_NOTE not in DashboardText(response).words


def test_a_demonstration_holiday_adds_no_note_when_no_open_order_has_a_deadline(
    bench_page, order_at, chem
):
    # A holiday on the receipt day would affect a zero-day target, but this test has no target.
    (order,) = order_at("2024-12-25T16:00:00+00:00", chem)
    Holiday.objects.create(day=NOW.date(), name="Example closure", is_demo=True)
    response = bench_page()
    (row,) = by_key(response)["accessions.sections"]["rows"]
    assert row["count"] == 1
    assert part_counts(row) == {"stat": 0, "overdue": 0, "due_today": 0}
    for part in row["parts"]:
        if part["key"] != "stat":
            listed = bench_page(part["url"])
            assert listed.status_code == 200
            assert listed.context["page_obj"].paginator.count == 0
    unscheduled = bench_page(
        reverse("turnaround:worklist"), {"section": chem.section_id, "deadline": "unscheduled"}
    )
    assert unscheduled.status_code == 200
    assert [(o.pk, o.due_day) for o in unscheduled.context["page_obj"]] == [(order.pk, None)]
    assert CALENDAR_NOTE not in DashboardText(response).words


def test_three_sections_on_one_day_use_receipt_instant_within_priority(
    bench_page, order_at, chem, titre, make_test, serum
):
    histology = Section.objects.create(code="HISTO", name="Histology")
    stain = make_test("STAIN", "Stain review", histology, [], [serum])
    order_at("2024-12-25T19:00:00+00:00", chem)
    order_at("2024-12-25T17:00:00+00:00", stain)
    order_at("2024-12-25T14:00:00+00:00", titre)

    rows = by_key(bench_page())["accessions.sections"]["rows"]
    assert [row["code"] for row in rows] == ["SEROLOGY", "HISTO", "CLINPATH"]
    assert [row["oldest_days"] for row in rows] == [0, 0, 0]
    assert [row["note"] for row in rows] == ["oldest received today"] * 3

    order_at("2024-12-25T20:00:00+00:00", titre, priority="stat")
    order_at("2024-12-25T19:30:00+00:00", chem, priority="stat")
    rows = by_key(bench_page())["accessions.sections"]["rows"]
    assert [row["code"] for row in rows] == ["SEROLOGY", "CLINPATH", "HISTO"]
    assert [row["stat"] for row in rows] == [1, 1, 0]
    assert [row["oldest_days"] for row in rows] == [0, 0, 0]


class LinkNames(HTMLParser):
    """Read explicit link labels or the link text, including visually hidden text."""

    def __init__(self, response, urls):
        super().__init__()
        self.urls = urls
        self.names = {}
        self.anchor = None
        self.words = []
        self.feed(response.content.decode())

    def handle_starttag(self, tag, attrs):
        if tag == "a" and dict(attrs).get("href") in self.urls:
            self.anchor = dict(attrs)
            self.words = []

    def handle_data(self, data):
        if self.anchor and data.strip():
            self.words.append(data.strip())

    def handle_endtag(self, tag):
        if tag == "a" and self.anchor:
            self.names[self.anchor["href"]] = self.anchor.get("aria-label") or " ".join(self.words)
            self.anchor = None


def test_active_and_retired_replacement_links_say_the_corresponding_section_code(
    bench_page, order_at, chem, titre, clinpath, serology, sup
):
    order_at("2024-12-25T16:00:00+00:00", titre)
    order_at("2024-12-25T17:00:00+00:00", chem)
    update_section(
        actor=sup,
        section_id=serology.pk,
        expected_revision=serology.revision,
        reason="Section replaced",
        name=clinpath.name,
        is_active=False,
    )
    response = bench_page()
    rows = by_key(response)["accessions.sections"]["rows"]
    assert [row["label"] for row in rows] == [f"{clinpath.name} (retired)", clinpath.name]
    expected = {
        item["url"]: (row["label"], section.code)
        for row, section in zip(rows, (serology, clinpath), strict=True)
        for item in [row, *row["parts"]]
    }
    assert len(expected) == 8
    names = LinkNames(response, set(expected)).names
    assert set(names) == set(expected)
    assert len(set(names.values())) == len(expected)
    for url, (label, code) in expected.items():
        assert names[url].startswith(f"{label} ({code})"), names[url]
