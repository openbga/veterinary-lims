"""Publish, resolve an older line, and add a credit from the keyboard."""

import re

import pytest
from django.urls import reverse
from helpers import field, pick
from playwright.sync_api import Page, expect

from billing.models import Charge, PriceList

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page: Page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.console_errors == []


def test_publish_and_resolve(page: Page, sign_in_as, view):
    sign_in_as("billing")
    assert not PriceList.objects.exists()
    line = Charge.objects.filter(reversal__isnull=True, amount__isnull=True).order_by("pk").first()
    page.goto(reverse("billing:prices"))
    page.locator(".vr-topbar [data-vr-documentation-toggle]").press("Enter")
    help_panel = page.locator("#vr-documentation")
    expect(help_panel).to_be_visible()
    expect(help_panel).to_contain_text("Check the prices in use")
    help_panel.get_by_role("button", name="Close documentation", exact=True).press("Enter")
    expect(help_panel).to_be_hidden()
    fits(page)
    button = page.get_by_role("link", name="New price list", exact=True).first
    button.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    fits(page)
    field(dialog, "Currency").fill("USD")
    field(dialog, "Accession fee").fill("1.002")
    field(dialog, "Named fees").fill("Example courier = 4.56")
    save = dialog.get_by_role("button", name="Publish price list", exact=True)
    save.press("Enter")
    expect(field(dialog, "Accession fee")).to_be_focused()
    expect(field(dialog, "Named fees")).to_have_value("Example courier = 4.56")
    field(dialog, "Accession fee").fill("1.02")
    save.press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("4.56")
    fits(page)
    assert PriceList.objects.get().entry_count == 2
    page.goto(reverse("accessions:detail", args=[line.accession_id]))
    page.get_by_role("link", name="Accession charges", exact=True).press("Enter")
    trigger = page.get_by_role("link", name=f"Assign price for line {line.pk}", exact=True)
    fits(page)
    trigger.press("Enter")
    expect(field(dialog, "Amount")).to_be_focused()
    fits(page)
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    trigger.press("Enter")
    field(dialog, "Amount").fill("8.95")
    field(dialog, "Reason").fill("Checked outside price")
    dialog.get_by_role("button", name="Assign price", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("USD 8.95")
    page.get_by_role("link", name="Add charge or credit", exact=True).press("Enter")
    fits(page)
    pick(field(dialog, "Type"), label="Credit")
    field(dialog, "Description").fill("Example credit")
    field(dialog, "Amount").fill("0.15")
    field(dialog, "Reason").fill("Duplicate shipping")
    dialog.get_by_role("button", name="Add charge or credit", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("USD -0.15")
    expect(page.get_by_role("main")).to_contain_text("USD 8.80")
    page.goto(reverse("billing:charges"))
    expect(page.get_by_role("table", name="Charges")).to_contain_text("Example credit")
    page.get_by_role("link", name=re.compile("^Missing price")).first.press("Enter")
    expect(page.get_by_role("table", name="Charges")).not_to_contain_text("Example credit")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    fits(page)
