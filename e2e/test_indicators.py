"""Supervisor journey through a section's month, its records and a reasoned recount."""

import re

import pytest
from conftest import View
from django.urls import reverse
from helpers import contrast_failures, field, sign_in, theme_samples
from playwright.sync_api import Page, expect

from indicators.models import MonthlyRevision

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page, view, name):
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    assert not contrast_failures(theme_samples(page)), name
    if view.phone:
        for width in (360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_trace_a_section_and_compare_saved_counts(page: Page, demo, view: View):
    sign_in(page, "demo_supervisor", demo.password)
    page.get_by_role("link", name="Laboratory indicators", exact=True).click()
    expect(page.get_by_role("heading", level=1, name="Laboratory indicators")).to_be_visible()
    fits(page, view, "overview")
    # Seven primary charts. Each is named separately and follows the same 13-month table.
    charts = page.get_by_role("img").and_(page.locator("svg[aria-labelledby]"))
    expect(charts).to_have_count(7)
    ids = page.locator("figure svg title[id]").evaluate_all("nodes => nodes.map(el => el.id)")
    assert len(ids) == len(set(ids))
    for table in page.get_by_role("table").all():
        expect(table.locator("thead th")).to_have_count(14)
        expect(table.locator("thead th").nth(1)).to_contain_text("To date")
        if view.phone:
            assert table.locator("a").evaluate_all(
                "links => links.every(a => a.offsetWidth >= 44 && a.offsetHeight >= 44)"
            )
    section = page.locator("details").filter(
        has_text=re.compile("Orders finished on time · .*MOLDX")
    )
    toggle = section.locator("summary")
    toggle.focus()
    toggle.press("Enter")
    expect(section.get_by_role("table")).to_be_visible()
    wrapper = section.get_by_role("region")
    wrapper.focus()
    wrapper.press("End")
    wrapper.press("Home")
    toggle.scroll_into_view_if_needed()
    fits(page, view, "section")
    saved = MonthlyRevision.objects.order_by("-month")[2]
    title = f"{saved.month:%B %Y}"
    row = section.get_by_role("row", name=re.compile("^Finished"))
    link = row.get_by_role("link").nth(3)
    expect(link).to_have_text("1")
    expect(link).to_have_attribute("aria-label", re.compile(title))
    link.click()
    expect(page).to_have_url(re.compile(r"finished/\?revision=1&section=MOLDX$"))
    table = page.get_by_role("table", name="Records counted")
    expect(table).to_contain_text("BVDV-PCR")
    expect(table).to_contain_text("MOLDX")
    expect(table).to_contain_text("Late")
    expect(table).to_contain_text(f"{saved.month:%Y-%m}-19 11:10")
    expect(table.locator("tbody tr")).to_have_count(1)
    fits(page, view, "records")
    page.goto(reverse("indicators:overview"))
    page.get_by_role("link", name="Count history").click()
    history = page.get_by_role("table", name="Closed months")
    expect(history.locator("tbody tr")).to_have_count(12)
    fits(page, view, "history")
    first = f"{saved.month:%b %Y} · Count 1"
    history.get_by_role("link", name=first).click()
    trigger = page.get_by_role("link", name="Count again")
    trigger.click()
    dialog = page.locator("#vr-form-dialog")
    reason = field(dialog, "Reason")
    expect(reason).to_be_focused()
    dialog.get_by_role("link", name="Cancel", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    trigger.press("Enter")
    submit = dialog.get_by_role("button", name="Count again", exact=True)
    submit.click()
    expect(dialog).to_contain_text("This field is required")
    expect(reason).to_be_focused()
    fits(page, view, "reason")
    explanation = "The laboratory corrected the holiday calendar."
    reason.fill(explanation)
    submit.click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("heading", level=1)).to_have_text(f"{title} · Count 2")
    expect(page.get_by_role("main")).to_contain_text(explanation)
    page.get_by_role("link", name="Count history").click()
    history.get_by_role("link", name=first).click()
    expect(page.get_by_role("main")).to_contain_text("Earlier count")
    expect(trigger).to_have_count(0)
    expect(page.get_by_role("link", name="Use the latest count")).to_be_visible()
    fits(page, view, "original")
    assert page.console_errors == []
