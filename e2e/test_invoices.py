"""Find, issue and credit invoices through the staff interface in both themes."""

from decimal import Decimal
from hashlib import sha256

import pytest
from django.urls import reverse
from helpers import field, pick
from invoice_examples import invoice_examples
from playwright.sync_api import Page, expect

from billing.models import Invoice, PriceList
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


@pytest.fixture
def seed_before_billing_dashboard(monkeypatch):
    """The first-issue journey starts with the earlier demo and its empty number series."""
    monkeypatch.setattr("billing.seed.seed_records", lambda ctx: None)


@pytest.mark.usefixtures("seed_before_billing_dashboard")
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


def test_issue_and_credit_the_next_numbers_after_the_dashboard_examples(
    page: Page, sign_in_as, view
):
    sign_in_as("billing")
    expect(page.locator("html")).to_have_attribute("data-bs-theme", view.theme)
    expect(page.get_by_role("main")).to_contain_text("USD 41.60")
    original_list = PriceList.objects.values().get()
    assert original_list["number"] == 1 and original_list["currency"] == "USD"
    prior = Invoice.objects.order_by("pk")
    assert list(prior.values_list("code", "original__code", "payer_account", "total")) == [
        ("INV-000001", None, "EXMAC", Decimal("30.25")),
        ("CN-000001", "INV-000001", "EXMAC", Decimal("-2.15")),
        ("INV-000002", None, "EXCAH", Decimal("26.40")),
        ("CN-000002", "INV-000002", "EXCAH", Decimal("-1.05")),
    ]
    originals = list(prior.values())
    page.goto(reverse("billing:invoices"))
    main = page.get_by_role("main")
    for row in originals:
        expect(main.get_by_role("link", name=row["code"], exact=True)).to_be_visible()
    main.get_by_role("link", name="New invoice", exact=True).press("Enter")
    dialog = page.locator("#vr-form-dialog")
    expect(dialog).to_be_visible()
    pick(field(dialog, "Bill to"), label="Example Mixed Animal Clinic · Account EXMAC")
    dialog.get_by_role("button", name="Preview invoice", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    expect(main).to_contain_text("Demonstration specimen return")
    expect(main).to_contain_text("USD 6.35")
    expect(main).not_to_contain_text("Demonstration specimen handling")
    assert Invoice.objects.count() == 4
    main.get_by_role("button", name="Issue invoice", exact=True).press("Enter")
    expect(main).to_contain_text("INV-000003")
    issued = Invoice.objects.get(code="INV-000003")
    assert issued.total == Decimal("6.35") and issued.payer_account == "EXMAC"
    line = issued.lines.get()
    assert line.amount == issued.total and Invoice.objects.count() == 5
    fits(page)

    main.get_by_role("link", name="Issue credit note", exact=True).press("Enter")
    expect(dialog).to_be_visible()
    field(dialog, "Line 1 · Demonstration specimen return").fill("2.85")
    field(dialog, "Reason").fill("Corrected return charge")
    dialog.get_by_role("button", name="Issue credit note", exact=True).press("Enter")
    expect(dialog).to_be_hidden()
    expect(main).to_contain_text("CN-000003")
    expect(main).to_contain_text("USD -2.85")
    note = Invoice.objects.get(code="CN-000003")
    assert note.original == issued and note.total == Decimal("-2.85")
    assert note.lines.get().original == line and Invoice.objects.count() == 6
    assert list(prior.filter(number__lte=2).values()) == originals
    assert PriceList.objects.values().get() == original_list
    for document in Invoice.objects.defer(None).order_by("pk"):
        page.goto(reverse("billing:invoice", args=[document.pk]))
        expect(main).to_contain_text(document.pdf_sha256)
        with page.expect_download() as downloaded:
            main.get_by_role("link", name="Download PDF", exact=True).press("Enter")
        pdf = downloaded.value
        assert pdf.suggested_filename == f"{document.code}.pdf"
        data = pdf.path().read_bytes()
        assert data == bytes(document.pdf) and len(data) == document.pdf_size
        assert sha256(data).hexdigest() == document.pdf_sha256
    page.goto(reverse("dashboard"))
    expect(main).to_contain_text("USD 35.25")
    expect(main).to_contain_text("USD 32.75")
    expect(main).to_contain_text("USD -3.90")
    fits(page)
