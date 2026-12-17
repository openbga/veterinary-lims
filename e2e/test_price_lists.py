"""Publish, resolve an older line, and add a credit from the keyboard."""

import re
from decimal import Decimal

import pytest
from django.urls import reverse
from helpers import field, pick
from playwright.sync_api import Page, expect

from billing.models import Charge, Invoice, PriceList

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page: Page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.console_errors == []


@pytest.fixture
def seed_before_billing_dashboard(monkeypatch):
    """The first publication sets the currency before any dashboard examples exist."""
    monkeypatch.setattr("billing.seed.seed_records", lambda ctx: None)


@pytest.mark.usefixtures("seed_before_billing_dashboard")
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


def test_revise_the_dashboard_price_list_without_changing_issued_work(page: Page, sign_in_as, view):
    sign_in_as("billing")
    first = PriceList.objects.values().get()
    assert (first["number"], first["currency"], first["entry_count"]) == (1, "USD", 0)
    documents = list(Invoice.objects.order_by("pk").values())
    assert len(documents) == 4
    page.goto(reverse("billing:prices"))
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    main = page.get_by_role("main")
    main.get_by_role("link", name="Price list 1", exact=True).press("Enter")
    expect(main).to_contain_text("In effect")
    expect(main).to_contain_text("No prices")
    main.get_by_role("link", name="New price list", exact=True).press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    expect(field(dialog, "Currency")).to_have_value("USD")
    expect(field(dialog, "Currency")).not_to_be_editable()
    field(dialog, "Accession fee").fill("1.02")
    field(dialog, "Named fees").fill("Example courier = 4.56")
    field(dialog, "Reason").fill("Updated courier and accession fees")
    dialog.get_by_role("button", name="Publish price list", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    expect(main).to_contain_text("Price list 2")
    expect(main).to_contain_text("In effect")
    expect(main).to_contain_text("4.56")
    assert PriceList.objects.count() == 2
    latest = PriceList.objects.get(number=2)
    assert latest.currency == "USD" and latest.entry_count == 2
    assert dict(latest.prices.values_list("description", "amount")) == {
        "Accession fee": Decimal("1.02"),
        "Example courier": Decimal("4.56"),
    }
    page.goto(reverse("billing:price", args=[first["id"]]))
    expect(main).to_contain_text("Superseded")
    expect(main).to_contain_text("No prices")
    assert PriceList.objects.values().get(number=1) == first
    assert list(Invoice.objects.order_by("pk").values()) == documents
    fits(page)
