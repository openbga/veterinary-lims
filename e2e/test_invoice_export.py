"""Export issued documents from the staff list, in the dialog and without JavaScript."""

import csv
from datetime import timedelta

import pytest
from django.urls import reverse
from helpers import field, native_select, sign_in
from invoice_examples import invoice_examples
from playwright.sync_api import Page, expect

from billing.models import Invoice
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)


def enter_day(scope, label, day):
    date = field(scope, label)
    date.fill(day.isoformat())
    date.press("Tab")
    expect(native_select(date)).to_have_value(day.isoformat())


def test_choose_and_download_accounting_period(page: Page, sign_in_as, view):
    example = invoice_examples()
    start, end = example.invoice.issued_on, example.note.issued_on
    sign_in_as("billing")
    page.goto(reverse("billing:invoices", query={"kind": "invoice"}))
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    expect(page.get_by_role("table", name="Invoices")).not_to_contain_text(example.note.code)
    trigger = page.get_by_role("link", name="Export accounting CSV", exact=True)
    trigger.press("Enter")
    dialog = page.get_by_role("dialog", name="Export accounting CSV")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Issued from")).to_be_focused()
    expect(dialog.get_by_text("Issue period", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth")
    if not view.phone and view.theme == "light":
        dialog.get_by_role("button", name="Help", exact=True).press("Enter")
        help_drawer = page.locator("#vr-documentation")
        expect(help_drawer.get_by_text("Download the period’s charges", exact=True)).to_be_visible()
        help_drawer.get_by_role("button", name="Close documentation", exact=True).press("Enter")
        expect(help_drawer).to_be_hidden()

    check = dialog.get_by_role("button", name="Check period", exact=True)
    enter_day(dialog, "Issued from", end + timedelta(days=1))
    enter_day(dialog, "Issued through", end)
    check.press("Enter")
    expect(dialog.get_by_text("End date must be on or after the start date.").first).to_be_visible()
    expect(field(dialog, "Issued through")).to_be_focused()
    expect(native_select(field(dialog, "Issued from"))).to_have_value(
        (end + timedelta(days=1)).isoformat()
    )

    enter_day(dialog, "Issued through", end + timedelta(days=1))
    check.press("Enter")
    expect(dialog.get_by_text("No issued documents", exact=True)).to_be_visible()
    expect(dialog.locator("#vr-form-content")).to_have_attribute("aria-busy", "false")
    dialog.get_by_role("link", name="Change dates", exact=True).press("Enter")
    expect(field(dialog, "Issued from")).to_be_focused()
    enter_day(dialog, "Issued from", start)
    enter_day(dialog, "Issued through", end)
    check.press("Enter")
    download = dialog.get_by_role("link", name="Download CSV", exact=True)
    expect(download).to_be_visible()
    expect(dialog.locator("#vr-form-content")).to_have_attribute("aria-busy", "false")
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth")

    with page.expect_download() as saved:
        download.press("Enter")
    file = saved.value
    assert file.suggested_filename == f"accounting-{start}-to-{end}.csv"
    with file.path().open(encoding="utf-8-sig", newline="") as content:
        rows = list(csv.DictReader(content))
    # The period also holds any documents the demonstration seed issued that day.
    issued = set(
        Invoice.objects.filter(issued_on__range=(start, end)).values_list("code", flat=True)
    )
    assert {example.invoice.code, example.note.code} <= issued
    assert {row["document_number"] for row in rows} == issued
    assert rows[-1]["line_amount"] == "-1.25"
    assert rows[-1]["original_invoice_number"] == example.invoice.code
    assert AuditEvent.objects.filter(action="billing.accounting_csv_downloaded").count() == 1

    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    assert page.console_errors == []


def test_accounting_period_works_without_javascript(browser, browser_context_args, demo):
    example = invoice_examples()
    with browser.new_context(**browser_context_args, java_script_enabled=False) as context:
        page = context.new_page()
        sign_in(page, "demo_billing", demo.password)
        page.goto(reverse("billing:invoices"))
        page.get_by_role("link", name="Export accounting CSV", exact=True).press("Enter")
        expect(page.get_by_role("heading", level=1)).to_have_text("Export accounting CSV")
        start, end = example.invoice.issued_on, example.note.issued_on
        field(page, "Issued from").fill(start.isoformat())
        field(page, "Issued through").fill(end.isoformat())
        page.get_by_role("button", name="Check period", exact=True).press("Enter")
        expect(page.get_by_role("heading", level=1)).to_have_text("Export accounting CSV")
        with page.expect_download() as saved:
            page.get_by_role("link", name="Download CSV", exact=True).press("Enter")
        assert saved.value.suggested_filename == f"accounting-{start}-to-{end}.csv"
        page.get_by_role("link", name="Cancel", exact=True).press("Enter")
        expect(page.get_by_role("heading", level=1)).to_have_text("Invoices")
