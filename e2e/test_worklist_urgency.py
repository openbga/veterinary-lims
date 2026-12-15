"""The urgency edge of the result entry worklist (docs/ui-standards.md section 5, rule 11) on the
grid as DataTables presents it: an overdue row shows a solid 4 px red edge and a due-today row a
solid 4 px orange one, at the start of its first cell on a desktop and of its stacked card on a
phone (never both), in both themes; in forced colours the edge is a solid border. The
demonstration laboratory's clinical pathology orders are made overdue, and one due today, through
the Turnaround settings."""

import re

import pytest
from conftest import View
from helpers import sign_in
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)

# The token colours of each state, as the browser computes them, by theme.
COLOURS = {
    "light": {"overdue": "rgb(163, 38, 43)", "today": "rgb(192, 122, 0)"},
    "dark": {"overdue": "rgb(216, 74, 82)", "today": "rgb(194, 149, 38)"},
}

# For each urgent row: its state and, for the row and its first cell, the edge as the browser
# computes it (background image and size, and the left border that forced colours draw).
EDGES = """() => [...document.querySelectorAll("tbody > tr[data-vr-urgency]")].map((row) => {
  const look = (element) => {
    const style = getComputedStyle(element);
    return {
      image: style.backgroundImage,
      size: style.backgroundSize,
      border: style.borderLeftStyle,
      width: style.borderLeftWidth,
    };
  };
  return { state: row.dataset.vrUrgency, row: look(row), cell: look(row.firstElementChild) };
})"""


def set_target(lead, code, days):
    from turnaround import services
    from turnaround.models import Target

    target = Target.objects.filter(test_id=code).first()
    services.save_target(
        actor=lead,
        test_code=code,
        business_days=days,
        expected_revision=target.revision if target else 0,
        reason="Synthetic reason: a target for this check.",
    )


def overdue_and_due_today():
    """Every weekday a working day and a zero-day target on each clinical pathology test, so its
    orders received before today are overdue; then the shortest target (within 60 days) that makes
    one test's latest order due today (the demonstration laboratory receives none of them today)."""
    from django.contrib.auth import get_user_model

    from accessions.days import laboratory_today
    from catalog.models import Section
    from turnaround import services
    from turnaround.models import WorkingWeek
    from turnaround.selectors import scheduled_orders

    lead = get_user_model().objects.get(username="demo_supervisor")
    week = WorkingWeek.objects.filter(pk=1).first()
    services.save_weekdays(
        actor=lead,
        weekdays=range(7),
        expected_revision=week.revision if week else 0,
        reason="Synthetic reason: every day is a working day for this check.",
    )
    section, today = Section.objects.get(code="CLINPATH"), laboratory_today()
    codes = sorted(
        set(scheduled_orders(lead, section=section).values_list("test__code", flat=True))
    )
    for code in codes:
        set_target(lead, code, 0)
    for code in codes:
        for days in range(1, 61):
            set_target(lead, code, days)
            if scheduled_orders(lead, section=section, today=today, deadline="today").exists():
                return
        set_target(lead, code, 0)
    pytest.fail("No clinical pathology order can be made due today.")


def drawn_and_other(edge, view):
    return (edge["row"], edge["cell"]) if view.phone else (edge["cell"], edge["row"])


def test_urgent_rows_carry_the_edge_on_the_presented_grid(page: Page, view: View, demo):
    from catalog.models import Section

    overdue_and_due_today()
    sign_in(page, "demo_technologist", demo.password)
    page.goto(f"/results/worklists/{Section.objects.get(code='CLINPATH').pk}/")
    table = page.locator("table[data-vr-grid='results.worklist']")
    if not view.phone:
        expect(table).to_have_class(re.compile(r"\bdataTable\b"))  # presented by DataTables
    expect(table.locator("tbody > tr[data-vr-urgency]").first).to_be_visible()
    edges = page.evaluate(EDGES)
    assert {edge["state"] for edge in edges} == {"overdue", "today"}
    for edge in edges:
        drawn, other = drawn_and_other(edge, view)
        colour = COLOURS[view.theme][edge["state"]]
        assert drawn["image"] == f"linear-gradient({colour}, {colour})", edge  # one solid colour
        assert drawn["size"] == "4px 100%", edge
        assert other["image"] == "none", edge

    page.emulate_media(forced_colors="active")
    for edge in page.evaluate(EDGES):
        drawn, other = drawn_and_other(edge, view)
        assert (drawn["border"], drawn["width"]) == ("solid", "4px"), edge
        assert other["width"] == "0px", edge
