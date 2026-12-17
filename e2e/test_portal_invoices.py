"""A billing contact can find and download each issued copy using the keyboard."""

import re

import pytest
from django.urls import reverse
from helpers import contrast_failures, grid_search, sign_in, theme_samples
from playwright.sync_api import expect
from portal_invoice_examples import READER, portal_invoice_examples
from test_phone_layout import check, open_filter_sheet

from clients.models import PortalAccess
from core.models import AccessCapacity, AccessKind, AccessRecord

pytestmark = pytest.mark.django_db(transaction=True)


def download(page, document):
    link = page.get_by_role("link", name=re.compile(rf"^{document.code}.*Download PDF"))
    with page.expect_download() as downloaded:
        link.press("Enter")
    copy = downloaded.value
    assert copy.suggested_filename == f"{document.code}.pdf"
    assert copy.path().read_bytes() == bytes(document.pdf)


def test_home_count_list_and_copies(page, demo, view):
    example = portal_invoice_examples(demo.password)
    sign_in(page, READER, demo.password)
    nav = page.get_by_role("navigation", name="Portal")
    home = nav.get_by_role("link", name="Home")
    invoices = nav.get_by_role("link", name="Invoices")
    count = page.get_by_role("link", name=re.compile("^New invoices"))
    expect(count).to_contain_text("2")
    count.press("Enter")
    expect(page).to_have_url(re.compile(r"/portal/invoices/\?show=new$"))
    expect(invoices).to_have_attribute("aria-current", "page")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    rows = page.locator("table.vr-table tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text(example.note.code)
    expect(rows.first).to_contain_text("USD -1.25")
    expect(rows.last).to_contain_text(example.invoice.code)
    assert not contrast_failures(theme_samples(page))
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    if view.phone:
        problems = []
        for width in (360, 430):
            page.set_viewport_size({**view.viewport, "width": width})
            check(page, "Invoices", problems)
            expect(invoices).to_be_in_viewport()
        assert not problems, problems
        page.set_viewport_size(view.viewport)
    page.locator(".vr-topbar [data-vr-documentation-toggle]").press("Enter")
    drawer = page.locator("#vr-documentation")
    expect(drawer).to_be_visible()
    expect(drawer).to_contain_text("Download a new document")
    drawer.get_by_role("button", name="Close documentation").press("Enter")
    expect(drawer).to_be_hidden()

    download(page, example.note)
    home.press("Enter")
    expect(count).to_contain_text("1")
    count.press("Enter")
    expect(rows).to_have_count(1)
    download(page, example.invoice)
    home.press("Enter")
    expect(page.get_by_text("No new invoices", exact=True)).to_be_visible()
    invoices.press("Enter")
    scope = open_filter_sheet(page) if view.phone else page
    grid_search(scope, "Filter invoices").fill(example.note.code)
    scope.get_by_role("button", name="Apply").press("Enter")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Downloaded")
    assert page.console_errors == []
    assert (
        AccessRecord.objects.filter(
            capacity=AccessCapacity.CLIENT, kind=AccessKind.FILE, object_type="billing.invoice"
        ).count()
        == 2
    )

    contact = PortalAccess.objects.get(user__username=READER).contact
    contact.responsibilities = []
    contact.save()
    home.press("Enter")
    expect(invoices).to_have_count(0)
    expect(page.get_by_role("region", name="Invoices and credit notes")).to_have_count(0)


def inline_filters(page, label):
    form = page.get_by_role("search", name=label)
    expect(form).to_be_visible()
    expect(page.get_by_role("button", name="Filter and sort")).to_have_count(0)
    expect(form.get_by_role("button", name="More filters")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    return form


@pytest.mark.parametrize("width", [360, 1366])
def test_filter_and_download_without_script(browser, browser_context_args, demo, width):
    example = portal_invoice_examples(demo.password)
    with browser.new_context(**browser_context_args, java_script_enabled=False) as context:
        page = context.new_page()
        page.set_viewport_size({"width": width, "height": 844})
        sign_in(page, READER, demo.password)
        page.get_by_role("navigation", name="Portal").get_by_role("link", name="Invoices").press(
            "Enter"
        )
        form = inline_filters(page, "Filter invoices")
        form.get_by_role("searchbox").fill(example.invoice.code)
        form.get_by_label("Type", exact=True).select_option("credit")
        for date in ("Issued from", "Issued through"):
            form.get_by_label(date, exact=True).fill(example.note.issued_on.isoformat())
        form.get_by_role("button", name="Apply").press("Enter")
        expect(page.locator("table.vr-table tbody tr")).to_have_count(1)
        download(page, example.note)


@pytest.mark.parametrize("width", [360, 1366])
def test_shared_staff_filters_without_script(browser, browser_context_args, demo, width):
    with browser.new_context(**browser_context_args, java_script_enabled=False) as context:
        page = context.new_page()
        page.set_viewport_size({"width": width, "height": 844})
        sign_in(page, "demo_client_services", demo.password)
        page.goto(reverse("clients:client-list"))
        form = inline_filters(page, "Filter client organizations")
        form.get_by_role("searchbox").fill("EXCAH")
        form.get_by_label("State", exact=True).select_option("NY")
        form.get_by_role("button", name="Apply").press("Enter")
        rows = page.locator("table.vr-table tbody tr")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("Example Companion Animal Hospital")
        form.get_by_role("link", name="Clear all").press("Enter")
        expect(form.get_by_role("searchbox")).to_have_value("")
        expect(form.get_by_label("State", exact=True)).to_have_value("")


def test_staff_see_what_linking_a_billing_contact_allows(page, demo, view):
    grant = PortalAccess.objects.get(user__username="demo_client")
    sign_in(page, "demo_client_services", demo.password)
    for route, pk, field in (
        ("clients:contact-edit", grant.contact_id, "responsibilities"),
        ("clients:portal-access-edit", grant.user_id, "contact"),
    ):
        page.goto(reverse(route, args=[grant.client_id, pk]))
        hint = page.locator(f"#id_{field}_helptext")
        expect(hint).to_be_visible()
        expect(hint).to_contain_text("whole-organization access")
        expect(hint).to_contain_text("all invoices and credit notes")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert page.console_errors == []
