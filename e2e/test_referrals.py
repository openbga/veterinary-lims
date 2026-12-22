"""A referral stays on the same order and the report is accessible only to staff. The Send-outs
list names the order's submitter and animal and finds the order by them."""

import re
from urllib.parse import urlencode

import pytest
from django.urls import reverse
from helpers import field, pick
from playwright.sync_api import Locator, Page, expect
from test_phone_layout import check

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
    _find_on_send_outs(page, view, order)
    assert page.console_errors == []


def _find_on_send_outs(page: Page, view, order):
    """Search finds the order by its animal's number and by its submitter, and the row names
    both under the accession number, in the first column at 1280px and on the phone card."""
    order = OrderedTest.objects.select_related(
        "accession__submitter", "accession__owner", "specimen__subject__species"
    ).get(pk=order.pk)
    accession, subject = order.accession, order.specimen.subject
    link = f"{accession.number} {order.test_code} on {order.specimen.display_code}"
    for search in (subject.number, accession.submitter.name):
        page.goto(reverse("referrals:list") + "?" + urlencode({"q": search}))
        row = page.locator("table[aria-label='Send-outs'] tbody tr").filter(
            has=page.get_by_role("link", name=link, exact=True)
        )
        expect(row).to_have_count(1)
    header = row.locator("th")
    expect(header).to_contain_text(accession.submitter.name)
    if accession.owner_shown:
        expect(header).to_contain_text(f"Owner {accession.owner_shown}")
    expect(header).to_contain_text(subject.label)
    expect(header.locator(".vr-signalment-species")).to_have_text(subject.species_name)
    _check_names_layout(page, view, header, "Send-outs")


def _check_names_layout(page: Page, view, header: Locator, where: str):
    """The names sit on their own lines under the identifier: within the list's card at 1280px
    (ui-standards section 5, rule 2) and within the card on a phone."""
    link = header.locator("a.vr-row-link")
    names = header.locator(":scope > div")
    if view.phone:
        problems = []
        for width in (360, 430, view.viewport["width"]):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, f"{where} {width}", problems)
        assert not problems, problems
    else:
        page.set_viewport_size({**view.viewport, "width": 1280})
        assert page.evaluate("document.documentElement.scrollWidth") <= 1280
        wrap = page.locator(".vr-table-wrap")
        assert wrap.evaluate("box => box.scrollWidth <= box.clientWidth"), where
    top = link.bounding_box()
    below = names.first.bounding_box()
    assert top and below and top["y"] + top["height"] <= below["y"] + 1, where
    page.set_viewport_size(view.viewport)
