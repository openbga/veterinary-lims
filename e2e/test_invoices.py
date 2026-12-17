"""Find, issue and credit invoices through the staff interface in both themes."""

from decimal import Decimal

import pytest
from django.urls import reverse
from helpers import field, pick
from invoice_examples import invoice_examples
from playwright.sync_api import Page, expect

from billing.models import Invoice
from clients.models import Client
from core.models import AccessKind, AccessRecord

pytestmark = pytest.mark.django_db(transaction=True)


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.console_errors == []


def check_help(page, text):
    page.locator(".vr-topbar [data-vr-documentation-toggle]").press("Enter")
    drawer = page.locator("#vr-documentation")
    expect(drawer).to_be_visible()
    expect(drawer).to_contain_text(text)
    drawer.get_by_role("button", name="Close documentation", exact=True).press("Enter")
    expect(drawer).to_be_hidden()


def test_preview_issue_credit_and_retrieve(page: Page, sign_in_as, view):
    example = invoice_examples()
    Client.objects.create(name=example.payer.name, is_active=False)
    sign_in_as("billing")
    page.goto(reverse("billing:invoices"))
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    table = page.get_by_role("table", name="Invoices")
    expect(table).to_contain_text(example.invoice.code)
    expect(table).to_contain_text("USD -1.25")
    fits(page)
    check_help(page, "Find a document")
    trigger = page.get_by_role("link", name="New invoice", exact=True).first
    trigger.press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    payer = dialog.get_by_role("combobox", name="Bill to")
    expect(payer).to_be_focused()
    if payer.get_attribute("aria-expanded") == "true":
        page.keyboard.press("Escape")
        expect(payer).to_have_attribute("aria-expanded", "false")
    fits(page)
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(trigger).to_be_focused()
    trigger.press("Enter")
    reference = (
        f"Account {example.payer.account_number}"
        if example.payer.account_number
        else f"Client ID {example.payer.pk}"
    )
    payer_label = f"{example.payer.name} · {reference}"
    pick(field(dialog, "Bill to"), label=payer_label)
    dialog.get_by_role("button", name="Preview invoice", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    main = page.get_by_role("main")
    expect(main).to_contain_text(payer_label)
    expect(main).to_contain_text("Return delivery")
    expect(main).to_contain_text("USD 15.05")
    expect(main).not_to_contain_text("Specimen processing")
    assert Invoice.objects.count() == 2
    fits(page)
    check_help(page, "Check the proposed invoice")
    page.get_by_role("button", name="Issue invoice", exact=True).press("Enter")
    expect(main).to_contain_text("INV-000002")
    issued = Invoice.objects.get(code="INV-000002")
    assert issued.total == Decimal("15.05")
    fits(page)
    check_help(page, "Get the issued copy")
    with page.expect_download() as downloaded:
        page.get_by_role("link", name="Download PDF", exact=True).press("Enter")
    pdf = downloaded.value
    assert pdf.suggested_filename == "INV-000002.pdf"
    assert pdf.path().read_bytes() == bytes(issued.pdf)
    assert (
        AccessRecord.objects.filter(
            object_type="billing.invoice", object_id=str(issued.pk), kind=AccessKind.FILE
        ).count()
        == 1
    )
    issue_note = page.get_by_role("link", name="Issue credit note", exact=True)
    issue_note.press("Enter")
    expect(dialog).to_be_visible()
    first = field(dialog, "Line 1 · Additional handling")
    expect(first).to_be_focused()
    fits(page)
    first.fill("10.00")
    field(dialog, "Reason").fill("Corrected handling cost")
    save = dialog.get_by_role("button", name="Issue credit note", exact=True)
    save.press("Enter")
    expect(first).to_have_attribute("aria-invalid", "true")
    expect(first).to_be_focused()
    expect(field(dialog, "Reason")).to_have_value("Corrected handling cost")
    fits(page)
    first.fill("2.85")
    save.press("Enter")
    expect(dialog).to_be_hidden()
    expect(main).to_contain_text("CN-000002")
    expect(main).to_contain_text("USD -2.85")
    expect(main).to_contain_text("Corrected handling cost")
    fits(page)
    main.get_by_role("link", name="INV-000002", exact=True).press("Enter")
    expect(main).to_contain_text("USD 12.20")
    expect(main.get_by_role("link", name="CN-000002", exact=True)).to_be_visible()
    fits(page)
    page.goto(example.preview_url)
    expect(main).to_contain_text("No unissued charges")
    expect(page.get_by_role("button", name="Issue invoice", exact=True)).to_be_disabled()
    fits(page)
    line = issued.lines.first()
    page.goto(reverse("billing:accession", args=[line.accession_id]))
    expect(main.get_by_text("Current bill to", exact=True)).to_be_visible()
    expect(main.get_by_text("Accession total", exact=True)).to_be_visible()
    expect(main.locator(f"#charge-{line.charge_id}")).to_contain_text(f"Billed to {payer_label}")
    fits(page)
    check_help(page, "Check the charges across payers")
