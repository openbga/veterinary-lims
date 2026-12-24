"""Portal submission, original PDF and a separate reasoned receipt on desktop and phone."""

import re

import pytest
from conftest import View
from helpers import field, pick, sign_in, sign_out
from playwright.sync_api import Page, expect
from test_phone_layout import PHONES, check

from accessions.days import laboratory_today
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from submissions.models import Receipt, Submission

pytestmark = pytest.mark.django_db(transaction=True)


def _fits(page, view):
    assert page.evaluate("document.documentElement.scrollWidth") <= view.viewport["width"]
    dialog = page.locator("#vr-form-dialog.show .modal-body")
    if dialog.count():
        assert dialog.first.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    if view.phone:
        problems = []
        for phone in PHONES:
            page.set_viewport_size(phone)
            check(page, f"{page.url} at {phone['width']}px", problems)
        page.set_viewport_size(view.viewport)
        assert not problems, "\n".join(problems)


def _help(page, trigger, doc_id):
    trigger.click()
    panel = page.locator("#vr-documentation")
    expect(panel).to_be_visible()
    expect(panel.locator("[data-vr-documentation-id]")).to_have_attribute(
        "data-vr-documentation-id", doc_id
    )
    panel.get_by_role("button", name="Close documentation").click()
    expect(trigger).to_be_focused()


def test_request_to_accession(page: Page, demo, view: View):
    sign_in(page, "demo_client", demo.password)
    page.goto("/portal/")
    _fits(page, view)
    waiting = page.get_by_role("link", name="1 request not yet received")
    expect(waiting).to_contain_text("Oldest submission")
    waiting.click()
    expect(page).to_have_url(re.compile(r"/portal/requests/\?status=waiting$"))
    _fits(page, view)
    top_help = page.locator(".vr-topbar [data-vr-documentation-toggle]")
    _help(page, top_help, "submissions-portal-list")
    trigger = page.get_by_role("link", name="New request", exact=True).first
    trigger.focus()
    page.keyboard.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    _fits(page, view)
    dialog_help = dialog.locator("[data-vr-documentation-toggle]")
    _help(page, dialog_help, "submissions-new")
    field(dialog, "Reference").fill("REQUEST-628")
    field(dialog, "Collection date").fill(laboratory_today().isoformat())
    field(dialog, "Animal name").fill("Snowdrop")
    pick(field(dialog, "Species"), label="Dog (DOG)")
    pick(field(dialog, "Specimen type"), label="Serum (SERUM)")
    dialog.get_by_role("button", name="Add animal").press("Enter")
    expect(dialog.get_by_role("group", name="Animal 2", exact=True)).to_be_visible()
    second = dialog.locator('[name="a2_name"]')
    expect(second).to_be_focused()
    second.fill("Maple")
    second.press("Enter")
    expect(second).to_be_focused()
    expect(dialog.locator('[name="a1_name"]')).to_have_value("Snowdrop")
    dialog.get_by_role("button", name="Remove animal 2").press("Enter")
    expect(dialog.get_by_role("group", name="Animal 2", exact=True)).to_have_count(0)
    expect(field(dialog, "Animal name")).to_be_focused()
    expect(field(dialog, "Animal name")).to_have_value("Snowdrop")
    pick(field(dialog, "Tests and panels"), label="Chemistry profile (CHEM)")
    field(dialog, "Containers").fill("0")
    dialog.get_by_role("button", name="Submit request").click()
    expect(field(dialog, "Containers")).to_be_focused()
    expect(field(dialog, "Reference")).to_have_value("REQUEST-628")
    field(dialog, "Containers").fill("1")
    dialog.get_by_role("button", name="Submit request").click()
    expect(dialog).to_be_hidden()
    request = Submission.objects.get(reference="REQUEST-628")
    expect(page.locator("h1")).to_have_text(request.number)
    _help(page, top_help, "submissions-portal-detail")
    with page.expect_download() as download:
        page.get_by_role("link", name=re.compile("Print requisition")).click()
    assert download.value.path().read_bytes() == request.requisition
    _fits(page, view)
    assert not Accession.objects.filter(client_reference=request.reference).exists()
    sign_out(page, who=r"^(Demo |E2E |Account)")
    sign_in(page, "demo_client_services", demo.password)
    page.goto("/")
    page.locator('[data-figure="submissions.waiting"] a').first.click()
    _fits(page, view)
    _help(page, top_help, "submissions-list")
    page.get_by_role("link", name=request.number).click()
    _help(page, top_help, "submissions-detail")
    _fits(page, view)
    page.get_by_role("link", name="Receive request", exact=True).first.click()
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text("Snowdrop")
    _help(page, dialog_help, "submissions-receive")
    pick(field(dialog, "How it came"), label="Courier")
    pick(field(dialog, "Purpose of testing"), label="Other")
    pick(field(dialog, "Animal record"), label="Record a new animal")
    pick(field(dialog, "Coolant on arrival"), label="No coolant (ambient)")
    field(dialog, "Containers").fill("2")
    dialog.get_by_role("button", name="Receive request").click()
    expect(field(dialog, "Reason for differences")).to_be_focused()
    _fits(page, view)
    field(dialog, "Reason for differences").fill("Count confirmed at the desk.")
    dialog.get_by_role("button", name="Receive request").click()
    expect(dialog).to_be_hidden()
    receipt = Receipt.objects.get(submission=request)
    expect(page.locator("h1")).to_have_text(receipt.accession.number)
    assert Specimen.objects.get(accession=receipt.accession).containers == 2
    assert not OrderedTest.objects.filter(specimen__accession=receipt.accession).exists()
    page.get_by_role("link", name=request.number).click()
    reason = page.locator(".vr-history-reason", has_text="Count confirmed at the desk.")
    expect(reason).to_have_text("Reason Count confirmed at the desk.")
    expect(reason).to_be_visible()
    _fits(page, view)
    assert page.console_errors == []


def test_no_script_requests(browser, live_server, demo):
    context = browser.new_context(
        base_url=live_server.url, java_script_enabled=False, viewport={"width": 360, "height": 780}
    )
    try:
        page = context.new_page()
        sign_in(page, "demo_client", demo.password)
        page.goto("/portal/requests/new/")
        page.locator('[name="reference"]').fill("REQUEST-954")
        page.locator('[name="collected_on"]').fill(laboratory_today().isoformat())
        page.locator('[name="a1_name"]').fill("Bramble")
        page.locator('[name="a1_species"]').select_option(label="Dog (DOG)")
        page.locator('[name="s1_type"]').select_option(label="Serum (SERUM)")
        page.get_by_role("button", name="Add animal").press("Enter")
        second = page.locator('[name="a2_name"]')
        expect(second).to_be_focused()
        second.fill("Maple")
        second.press("Enter")
        expect(second).to_be_focused()
        expect(page.locator('[name="a1_name"]')).to_have_value("Bramble")
        page.get_by_role("button", name="Remove animal 2").press("Enter")
        page.get_by_role("button", name="Add specimen for animal 1").click()
        # The removed animal owned specimen 2. Its number is never reused.
        expect(page.locator('[name="s3_type"]')).to_be_visible()
        page.get_by_role("button", name="Remove specimen 3").click()
        page.get_by_role("button", name=re.compile("^Show tests and panels")).click()
        page.locator('[name="s1_requested"]').select_option(label="Chemistry profile (CHEM)")
        page.get_by_role("button", name="Submit request").click()
        expect(page.locator("h1")).to_have_text(re.compile(r"RQ-[0-9]+"))
        record = Submission.objects.get(reference="REQUEST-954")
        assert record.declaration["animals"][0]["name"] == "Bramble"
        assert not Receipt.objects.filter(submission=record).exists()

        context.clear_cookies()
        sign_in(page, "demo_client_services", demo.password)
        page.goto(f"/submissions/{record.pk}/receive/")
        page.locator('[name="route"]').select_option("courier")
        page.locator('[name="purpose"]').select_option("other")
        page.locator('[name="a1_match"]').select_option("new")
        page.locator('[name="s1_coolant"]').select_option("none")
        page.get_by_role("button", name="Receive request").click()
        receipt = Receipt.objects.get(submission=record)
        expect(page.locator("h1")).to_have_text(receipt.accession.number)
        assert not receipt.differences
    finally:
        context.close()
