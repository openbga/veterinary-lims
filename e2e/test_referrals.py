"""A referral stays on the same order and the report is accessible only to staff."""

import re

import pytest
from django.urls import reverse
from helpers import field, pick
from playwright.sync_api import Page, expect

from accessions.days import laboratory_today
from accessions.order_models import OrderedTest
from referrals.models import Laboratory
from referrals.selectors import current

pytestmark = pytest.mark.django_db(transaction=True)


def test_refer_ship_receive_and_find_the_source(page: Page, sign_in_as, view):
    sign_in_as("client_services")
    order = (
        OrderedTest.objects.filter(status="ordered", referral_history__isnull=True)
        .order_by("pk")
        .first()
    )
    origin = reverse("accessions:order-detail", args=[order.pk])
    page.goto(origin)
    page.get_by_role("link", name="Refer order", exact=True).click()
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Referral laboratory"), label=str(Laboratory.objects.get()))
    dialog.get_by_role("button", name="Refer order", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page).to_have_url(
        re.compile(re.escape(reverse("referrals:detail", args=[order.pk])) + "$")
    )

    page.get_by_role("link", name="Record shipment", exact=True).click()
    today = laboratory_today().isoformat()
    field(dialog, "Shipping date").fill(today)
    dialog.get_by_role("button", name="Record shipment", exact=True).click()
    expect(field(dialog, "Tracking number")).to_be_focused()
    expect(field(dialog, "Shipping date")).to_have_value(today)
    field(dialog, "Tracking number").fill("DEMO-MAIL-615")
    dialog.get_by_role("button", name="Record shipment", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("DEMO-MAIL-615")

    page.get_by_role("link", name="Record report", exact=True).click()
    field(dialog, "Date report received").fill(today)
    field(dialog, "Referral laboratory’s accession number").fill("DEMO-OUT-616")
    picker = dialog.locator("input[type=file]")
    confirm = dialog.get_by_role(
        "checkbox", name="I checked that this report belongs to this order."
    )
    expect(picker).to_have_attribute("data-max-files", "1")
    picker.set_input_files({"name": "early.txt", "mimeType": "text/plain", "buffer": b"Early copy"})
    remove = dialog.get_by_role("button", name="Remove early.txt")
    expect(remove).to_be_visible()
    confirm.check()
    remove.click()
    expect(confirm).not_to_be_checked()
    confirm.check()
    picker.set_input_files(
        {"name": "synthetic.txt", "mimeType": "text/plain", "buffer": b"Synthetic report"}
    )
    expect(confirm).not_to_be_checked()
    confirm.check()
    dialog.get_by_role("button", name="Record report", exact=True).click()
    expect(dialog).to_be_hidden()
    expect(page.get_by_role("main")).to_contain_text("DEMO-OUT-616")
    assert current().get(order=order).confirmed
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    page.get_by_role("link", name="Order results", exact=True).click()
    expect(page.get_by_role("link", name="Download returned report", exact=True)).to_be_visible()
    assert page.console_errors == []
