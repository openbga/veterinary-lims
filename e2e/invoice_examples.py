"""Synthetic billing documents for isolated browser journeys and screenshots only."""

from decimal import Decimal
from typing import NamedTuple

from billing_examples import billing_examples
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.models import Accession, Status
from accounts.models import User
from billing.charges import add_charge, charge_form_state
from billing.invoices import issue_credit, issue_invoice, preview_credit, preview_invoice
from billing.models import Invoice, Item
from clients.models import Client


class Examples(NamedTuple):
    payer: Client
    invoice: Invoice
    note: Invoice
    preview_url: str


def invoice_examples():
    billing_examples()
    actor = User.objects.get(username="demo_billing")
    # The demonstration seed issues documents of its own. Bill a client that has none, so each
    # journey counts only the documents issued here.
    accession = (
        Accession.objects.filter(status__in=(Status.FINAL, Status.AMENDED))
        .exclude(bill_to__in=Invoice.objects.values("payer"))
        .order_by("pk")
        .first()
    )
    payer = accession.bill_to

    def add(description, amount, kind=Item.MANUAL):
        add_charge(
            actor=actor,
            accession_id=accession.pk,
            shown=charge_form_state(actor, accession)[2],
            kind=kind,
            amount=Decimal(amount),
            description=description,
            reason="Example service on the submission",
        )

    add("Specimen processing", "42.00")
    add("Courier pickup", "12.35")
    add("Shared transport allowance", "2.00", Item.CREDIT)
    day = laboratory_today()
    options = dict(actor=actor, payer_id=payer.pk, ready_from=day, ready_to=day)
    invoice = issue_invoice(**options, shown=preview_invoice(**options).shown)
    note = issue_credit(
        actor=actor,
        invoice_id=invoice.pk,
        shown=preview_credit(actor=actor, invoice_id=invoice.pk).shown,
        amounts={invoice.lines.get(description="Courier pickup").pk: Decimal("1.25")},
        reason="Corrected pickup distance",
    )
    add("Additional handling", "9.80")
    add("Return delivery", "5.25")
    preview_url = reverse("billing:invoice-preview", args=[payer.pk, day, day])
    return Examples(payer, invoice, note, preview_url)
