"""A supervisor follows the expiry figure, records new authority and withdraws it."""

import re

import pytest
from conftest import View
from helpers import field, pick
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.django_db(transaction=True)


def test_authorizations(page: Page, sign_in_as, view: View):
    from catalog.models import Section

    section = Section.objects.get(code="MICRO")
    sign_in_as("supervisor")
    ending = page.locator('[data-figure="authorizations.ending"]')
    expect(ending).to_contain_text("Soonest end")
    ending.get_by_role("link").click()
    expect(page).to_have_url(re.compile(r"/authorizations/\?status=ending"))
    expect(page.locator("tbody tr")).to_have_count(1)
    expect(page.locator("tbody")).to_contain_text("demo_admin")
    page.get_by_role("link", name="New authorization", exact=True).click()
    dialog = page.get_by_role("dialog", name="New authorization")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Staff member"), label="Demo Technologist (demo_technologist)")
    pick(field(dialog, "Work"), label="Enter results")
    field(dialog, "Evidence reference").fill("Demo assignment 108")
    submit = dialog.get_by_role("button", name="Save authorization")
    submit.click()
    expect(dialog.get_by_text("Choose one section or one test.").first).to_be_visible()
    expect(field(dialog, "Evidence reference")).to_have_value("Demo assignment 108")
    pick(field(dialog, "Section"), value=str(section.pk))
    submit.click()
    expect(page.get_by_text("Demo assignment 108", exact=True)).to_be_visible()
    expect(page.get_by_text("Section MICRO · Microbiology", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    page.get_by_role("link", name="Withdraw authorization").click()
    withdrawal = page.get_by_role("dialog", name="Withdraw authorization")
    field(withdrawal, "Reason").fill("Demo assignment ended")
    withdrawal.get_by_role("button", name="Withdraw authorization").click()
    # The reason stands under its label in the History.
    expect(page.locator(".vr-history-reason")).to_have_text("Reason Demo assignment ended")
    expect(page.get_by_role("link", name="Withdraw authorization")).to_have_count(0)
    page.goto("/authorizations/")
    page.get_by_role("link", name="Edit notice period").click()
    notice = page.get_by_role("dialog", name="Edit notice period")
    field(notice, "Notice period").fill("0")
    notice.get_by_role("button", name="Save notice period").click()
    expect(page.get_by_text("Notice period 0 days", exact=True)).to_be_visible()
    assert not page.console_errors
