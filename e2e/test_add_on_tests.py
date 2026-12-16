"""Place and withdraw add-ons from a final demonstration case with both order forms."""

import re
from datetime import timedelta

import pytest
from conftest import View
from django.utils import timezone
from helpers import contrast_failures, field, pick, sign_in, theme_samples
from playwright.sync_api import Page, expect
from test_phone_layout import PHONES, check
from test_reports import accession_named, fits, reports_panel, theme_is, versions_of

pytestmark = pytest.mark.django_db(transaction=True)

REQUESTER = "River Example"


def readable(page, view, where):
    fits(page, view)
    theme_is(page, view)
    problems = contrast_failures(theme_samples(page))
    if view.phone:
        for size in PHONES:
            page.set_viewport_size(size)
            check(page, where, problems)
        page.set_viewport_size(view.viewport)
    assert not problems, problems


def test_staff_record_an_add_on_and_a_panel_then_restore_the_original_final(
    page: Page, demo, view: View
):
    accession = accession_named("CAH-8904")
    specimen = accession.specimens.get(specimen_type__code="SERUM")
    original = versions_of(accession)[-1]
    requested = timezone.localtime(timezone.now() - timedelta(minutes=5))
    sign_in(page, "demo_supervisor", demo.password)
    dialog = page.locator("#vr-form-dialog")
    for panel in (False, True):
        page.goto(f"/accessions/specimens/{specimen.pk}/")
        orders = page.get_by_role("region", name=re.compile("^Orders"))
        link = "Order a panel" if panel else "Order tests"
        submit = "Order panel" if panel else "Order tests"
        opener = orders.get_by_role("link", name=link, exact=True)
        opener.focus()
        opener.press("Enter")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text(original.code)
        help_button = dialog.locator("[data-vr-documentation-toggle]")
        help_button.click()
        help_panel = page.locator("#vr-documentation")
        expect(help_panel).to_contain_text("Record an add-on after receipt")
        expect(help_panel).to_contain_text("Request channel")
        help_panel.get_by_role("button", name="Close documentation", exact=True).click()
        expect(help_button).to_be_focused()
        selected = dialog.get_by_role(
            "radio" if panel else "checkbox",
            name=re.compile("Canine wellness screen" if panel else "Heartworm antigen"),
        )
        selected.check()
        dialog.get_by_role("radio", name="Add-on after receipt").check()
        pick(field(dialog, "Request channel"), label="Portal message")
        field(dialog, "Requested at").fill(requested.strftime("%Y-%m-%d %H:%M:%S"))
        confirm = dialog.get_by_role("checkbox", name=re.compile("I checked"))
        save = dialog.get_by_role("button", name=submit, exact=True)
        confirm.check()
        save.click()
        expect(dialog).to_contain_text("Name the person who requested the add-on.")
        expect(field(dialog, "Requested by")).to_be_focused()
        expect(confirm).not_to_be_checked()
        field(dialog, "Requested by").fill(REQUESTER)
        save.click()
        expect(dialog).to_contain_text("Confirm that enough specimen remains")
        expect(confirm).to_be_focused()
        expect(field(dialog, "Requested by")).to_have_value(REQUESTER)
        expect(selected).to_be_checked()
        readable(page, view, link)
        confirm.press("Space")
        save.click()
        expect(dialog).to_be_hidden()
        expect(reports_panel(page)).to_contain_text(f"final report replacing {original.code}")
        expect(reports_panel(page).get_by_role("button", name="Open amendment")).to_be_disabled()
        readable(page, view, "Reopened accession")
        added = list(accession.orders.filter(requested_by="add_on", status="ordered"))
        assert len(added) == (2 if panel else 1)
        for order in added:
            page.goto(f"/accessions/orders/{order.pk}/")
            detail = page.get_by_role("region", name="Add-on request")
            expect(detail).to_contain_text(REQUESTER)
            expect(detail).to_contain_text("Portal message")
            expect(detail).to_contain_text(requested.strftime("%Y-%m-%d %H:%M:%S"))
            expect(detail).to_contain_text(order.ordered_by.get_full_name())
            readable(page, view, "Order with add-on")
            page.get_by_role("link", name="Cancel order", exact=True).click()
            expect(dialog).to_contain_text("add-on request")
            dialog.locator("textarea").fill("The practice withdrew its request.")
            dialog.get_by_role("button", name="Cancel order", exact=True).click()
            expect(dialog).to_be_hidden()
            expect(detail).to_contain_text(REQUESTER)
            expect(page.get_by_role("main")).to_contain_text("The practice withdrew")
        accession.refresh_from_db()
        assert accession.status == "final" and versions_of(accession)[-1] == original
    assert not page.console_errors
