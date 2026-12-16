"""Issue exactly the set reviewed. A preview takes no number and reserves no work.

An issue holds the acting account, issuer, payer and matching accessions in that order.
The payer lock in billing_hold_issue also covers additions on other accessions, including
an older writer reaching readiness while this issue waits. Its second lock serializes the
number series. Read again *after* both locks. A credit holds the original document instead
of clinical records. Both paths keep their locks through PDF creation, audit and commit.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from hashlib import sha256

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import OuterRef, Subquery, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.days import laboratory_date, laboratory_today, laboratory_zone
from accessions.models import Accession
from clients.models import Client
from core.audit import record_event
from core.concurrency import one_reading
from core.models import Lab
from jobs.locks import share_lock
from reports.content import person

from . import invoice_pdf
from .invoice_forms import FUTURE
from .models import Invoice, InvoiceKind, InvoiceLine, PayerChange
from .permissions import billing_actor, require_billing
from .pricing import _checked_text, _money
from .selectors import invoices, ready_charges

STALE = "The charges, payer or issue details changed. Preview the invoice again."
CREDIT_STALE = "The credit available changed. Reopen the invoice and check the remaining amounts."
EMPTY = "No unissued charges were ready for this organization in this period."
NEGATIVE = (
    "These lines total less than zero, so they cannot be invoiced. Include the charges they "
    "offset, or issue a credit note from the invoice that billed the work."
)
NO_LAB = "Ask an administrator to record the laboratory name and address before issue."
CLOCK = "The issue time would precede an earlier record. Check the laboratory clock."
PDF_FAILED = "The PDF could not be created. Nothing was issued and no number was taken."
NO_CREDIT = "This invoice has no amount left to credit."


@dataclass
class InvoicePreview:
    document: Invoice
    lines: list[InvoiceLine]
    shown: str
    inactive: bool
    latest_activity: datetime | None
    refusal: str


@dataclass
class CreditPreview:
    document: Invoice
    lines: list[InvoiceLine]
    remaining: Decimal
    shown: str


def _key(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValidationError("Choose a record from the list.")
    return value


def _require_claim(shown, expected, message):
    if not isinstance(shown, str) or not constant_time_compare(shown, expected):
        raise ValidationError(message)


def _sum(values):
    # Covers even a bigint's worth of 12-digit lines under a caller's short context.
    with localcontext() as ctx:
        ctx.prec = 32
        return sum(values, Decimal("0.00"))


def _selection(actor, payer_id, ready_from, ready_to):
    if type(ready_from) is not date or type(ready_to) is not date or ready_to < ready_from:
        raise ValidationError("Choose a start date and an end date on or after it.")
    # The period printed on the invoice never runs past the laboratory's day.
    if ready_to > (today := laboratory_today()):
        raise ValidationError({"ready_to": FUTURE.format(today=today.isoformat())})
    return (
        ready_charges(actor)
        .annotate(ready_day=TruncDate("ready_at", tzinfo=laboratory_zone()))
        .filter(bill_to_id=_key(payer_id), ready_day__range=(ready_from, ready_to))
        .order_by("pk")
    )


def preview_invoice(*, actor, payer_id, ready_from, ready_to):
    require_billing(actor)
    with one_reading():
        rows = _selection(actor, payer_id, ready_from, ready_to)
        payer = Client.objects.filter(pk=payer_id).first()
        if not payer:
            raise ValidationError("Choose a bill-to organization.")
        lab = Lab.objects.filter(pk=1).first() or Lab()
        details = dict(
            laboratory_name=lab.name,
            laboratory_address=lab.address_lines,
            laboratory_phone=lab.phone,
            laboratory_email=lab.email,
            payer_id=payer.pk,
            payer_name=payer.name,
            payer_account=payer.account_number,
            payer_address=payer.address_lines,
            ready_from=ready_from,
            ready_to=ready_to,
            zone=settings.TIME_ZONE,
            issued_by_id=actor.pk,
            issued_by_name=person(actor),
        )
        # The immutable source IDs distinguish even equal-priced replacement work.
        change = PayerChange.objects.filter(charge_id=OuterRef("pk")).order_by(
            "-accession_revision"
        )
        sources = list(
            rows.annotate(
                changed=Subquery(change.values("pk")[:1]),
                changed_at=Subquery(change.order_by("-recorded_at").values("recorded_at")[:1]),
            ).values(
                "pk",
                "accession_id",
                "accession__number",
                "description",
                "kind",
                "recorded_at",
                "signed_amount",
                "currency_code",
                "ready_at",
                "readiness__pk",
                "assigned__pk",
                "assigned__recorded_at",
                "changed",
                "changed_at",
            )
        )
    lines = [
        InvoiceLine(
            position=index,
            charge_id=row["pk"],
            accession_id=row["accession_id"],
            accession_number=row["accession__number"],
            kind=row["kind"],
            description=row["description"],
            amount=row["signed_amount"],
            charged_on=laboratory_date(row["recorded_at"]),
            ready_on=laboratory_date(row["ready_at"]),
        )
        for index, row in enumerate(sources, 1)
    ]
    currencies = {row["currency_code"] for row in sources}
    if len(currencies) > 1:
        raise ValidationError("All lines must use the laboratory currency.")
    doc = Invoice(
        **details,
        kind=InvoiceKind.INVOICE,
        currency=next(iter(currencies), ""),
        line_count=len(lines),
        total=_sum(line.amount for line in lines),
    )
    claim = salted_hmac(
        "billing.invoice",
        str((details, payer.revision, payer.is_active, sources)),
        algorithm="sha256",
    ).hexdigest()
    latest = max(
        (
            stamp
            for row in sources
            for stamp in (
                row["ready_at"],
                row["recorded_at"],
                row["assigned__recorded_at"],
                row["changed_at"],
            )
            if stamp
        ),
        default=None,
    )
    refusal = ""
    if not lines:
        refusal = EMPTY
    elif doc.total < 0:
        refusal = NEGATIVE
    elif not lab.name.strip() or not lab.address_lines:
        refusal = NO_LAB
    return InvoicePreview(doc, lines, claim, not payer.is_active, latest, refusal)


def _series(payer_id, *, credit):
    with connection.cursor() as cursor:
        cursor.execute("SELECT billing_hold_issue(%s, %s)", [payer_id, credit])


def _save(document, lines, actor, latest):
    prior = Invoice.objects.filter(kind=document.kind).order_by("-number").first()
    document.issued_at = timezone.now()
    if document.issued_at < latest or (prior and document.issued_at < prior.issued_at):
        raise ValidationError(CLOCK)
    document.issued_on = laboratory_date(document.issued_at)
    document.number = prior.number + 1 if prior else 1
    prefix = "CN" if document.is_credit else "INV"
    document.code = f"{prefix}-{document.number:06d}"
    try:
        data = invoice_pdf.render(document, lines)
    except Exception as exc:
        raise ValidationError(PDF_FAILED) from exc
    if not isinstance(data, bytes) or not data.startswith(b"%PDF-") or len(data) > 20 * 1024 * 1024:
        raise ValidationError(PDF_FAILED)
    document.pdf = data
    document.pdf_size = len(data)
    document.pdf_sha256 = sha256(data).hexdigest()
    document.save(force_insert=True)
    for line in lines:
        line.document = document
    InvoiceLine.objects.bulk_create(lines)
    record_event(
        actor=actor,
        obj=document,
        action="billing.credit_issued" if document.is_credit else "billing.invoice_issued",
        after={
            "code": document.code,
            "original": document.original_id,
            "payer": document.payer_id,
            "lines": document.line_count,
            "pdf_sha256": document.pdf_sha256,
            "pdf_size": len(data),
        },
        reason=document.reason,
    )
    return document


@transaction.atomic
def issue_invoice(*, actor, payer_id, ready_from, ready_to, shown):
    current = billing_actor(actor)
    params = dict(actor=current, payer_id=payer_id, ready_from=ready_from, ready_to=ready_to)
    selection = _selection(**params)
    share_lock(Lab, [1])
    share_lock(Client, [payer_id])
    list(
        Accession.objects.filter(pk__in=selection.values("accession_id"))
        .order_by("pk")
        .select_for_update(no_key=True)
        .values_list("pk", flat=True)
    )
    _series(payer_id, credit=False)
    preview = preview_invoice(**params)
    _require_claim(shown, preview.shown, STALE)
    if preview.refusal:
        raise ValidationError(preview.refusal)
    return _save(preview.document, preview.lines, current, preview.latest_activity)


def preview_credit(*, actor, invoice_id):
    """Original lines with the amounts still creditable, including prior partial notes."""
    with one_reading():
        base = invoices(actor).filter(pk=_key(invoice_id), kind=InvoiceKind.INVOICE).first()
        if not base:
            raise ValidationError("Choose an issued invoice.")
        lines = list(base.lines.annotate(credited=Sum("credits__amount")).order_by("position"))
    for line in lines:
        line.remaining = max(_sum((line.amount, line.credited or Decimal(0))), Decimal("0.00"))
    net = _sum([base.total, *(line.credited for line in lines if line.credited is not None)])
    claim = salted_hmac(
        "billing.credit",
        str(
            (
                actor.pk,
                person(actor),
                base.pk,
                base.pdf_sha256,
                [(row.pk, row.remaining) for row in lines],
            )
        ),
        algorithm="sha256",
    ).hexdigest()
    return CreditPreview(base, lines, max(net, Decimal("0.00")), claim)


@transaction.atomic
def issue_credit(*, actor, invoice_id, shown, amounts, reason):
    """Positive amounts keyed by original line ID. The note stores negative amounts."""
    current = billing_actor(actor)
    locked = (
        invoices(current)
        .filter(pk=_key(invoice_id), kind=InvoiceKind.INVOICE)
        .select_for_update(no_key=True)
        .first()
    )
    if not locked:
        raise ValidationError("Choose an issued invoice.")
    _series(locked.payer_id, credit=True)
    preview = preview_credit(actor=current, invoice_id=invoice_id)
    _require_claim(shown, preview.shown, CREDIT_STALE)
    if not preview.remaining:
        raise ValidationError(NO_CREDIT)
    if not isinstance(amounts, dict) or not amounts:
        raise ValidationError("Enter a credit amount for at least one line.")
    if any(type(pk) is not int for pk in amounts) or not amounts.keys() <= {
        row.pk for row in preview.lines
    }:
        raise ValidationError("Choose lines on the original invoice.")
    lines = []
    for row in preview.lines:
        if row.pk not in amounts:
            continue
        field = f"line_{row.pk}"
        amount = _money(amounts[row.pk], field)
        if not row.remaining:
            raise ValidationError({field: f"Line {row.position} has no amount left to credit."})
        if not amount or amount > row.remaining:
            message = f"Enter a positive credit up to {row.remaining:.2f} for line {row.position}."
            raise ValidationError({field: message})
        lines.append(
            InvoiceLine(
                position=len(lines) + 1,
                original=row,
                charge_id=row.charge_id,
                accession_id=row.accession_id,
                accession_number=row.accession_number,
                kind=row.kind,
                description=row.description,
                amount=amount.copy_negate(),
                charged_on=row.charged_on,
                ready_on=row.ready_on,
            )
        )
    total = _sum(line.amount for line in lines)
    if total.copy_abs() > preview.remaining:
        raise ValidationError(
            f"Credit at most {locked.currency} {preview.remaining:.2f} across these lines."
        )
    doc = Invoice(
        kind=InvoiceKind.CREDIT,
        original=locked,
        reason=_checked_text(reason, "reason"),
        issued_by=current,
        issued_by_name=person(current),
        zone=settings.TIME_ZONE,
        currency=locked.currency,
        line_count=len(lines),
        total=total,
        laboratory_name=locked.laboratory_name,
        laboratory_address=locked.laboratory_address,
        laboratory_phone=locked.laboratory_phone,
        laboratory_email=locked.laboratory_email,
        payer_id=locked.payer_id,
        payer_name=locked.payer_name,
        payer_address=locked.payer_address,
        payer_account=locked.payer_account,
        ready_from=locked.ready_from,
        ready_to=locked.ready_to,
    )
    return _save(doc, lines, current, locked.issued_at)
