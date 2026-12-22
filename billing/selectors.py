"""One authorized reading of a charge's effective payer, signed amount and readiness."""

from decimal import Decimal, localcontext

from django.db.models import (
    BigIntegerField,
    Case,
    CharField,
    Exists,
    F,
    OuterRef,
    Prefetch,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce

from clients.models import ClientContact, Responsibility
from core.forms import SearchFilter
from core.lists import ListQuery

from .forms import ChargeFilter
from .invoice_forms import InvoiceFilter
from .models import (
    Charge,
    ChargeOrder,
    Invoice,
    InvoiceLine,
    PayerChange,
    PriceList,
    account_reference,
)
from .permissions import BILLING_ROLES, require_billing


def price_lists(actor):
    require_billing(actor)
    return PriceList.objects.select_related("recorded_by")


def _lines():
    latest = PayerChange.objects.filter(charge=OuterRef("pk")).order_by("-accession_revision")
    issue = InvoiceLine.issue_of_charge()
    return Charge.objects.select_related("accession", "price_list").annotate(
        invoice_id=Subquery(issue.values("document_id")),
        invoice_code=Subquery(issue.values("document__code")),
        bill_to_id=Coalesce(
            Subquery(latest.values("payer_id")[:1]), F("payer_id"), output_field=BigIntegerField()
        ),
        bill_to_name=Coalesce(
            Subquery(issue.values("document__payer_name")),
            Subquery(latest.values("payer__name")[:1]),
            F("payer__name"),
        ),
        signed_amount=Coalesce("assigned__amount", "amount"),
        currency_code=Coalesce("assigned__currency", "currency"),
        ready_at=F("readiness__recorded_at"),
        state=Case(
            When(invoice_id__isnull=False, then=Value("issued")),
            When(reversal__isnull=False, then=Value("reversed")),
            When(signed_amount__isnull=True, then=Value("missing")),
            When(readiness__isnull=False, then=Value("ready")),
            default=Value("waiting"),
            output_field=CharField(),
        ),
    )


def charges(actor):
    require_billing(actor)
    return _lines()


READY = {"state": "ready"}
MISSING_BILLING_CONTACT = {"billing_contact": "missing"}


def ready_charges(actor):
    """One row per eligible charge, with bill_to_id, signed_amount, currency_code and ready_at."""
    return CHARGES.filtered(actor, READY)


def _charge_filters(queryset, cleaned):
    if cleaned.get("billing_contact") == MISSING_BILLING_CONTACT["billing_contact"]:
        reachable = ClientContact.objects.filter(
            client_id=OuterRef("bill_to_id"),
            client__is_active=True,
            is_active=True,
            responsibilities__contains=[Responsibility.BILLING],
        )
        return queryset.filter(**READY).exclude(Exists(reachable))
    return queryset


def invoices(actor):
    """Both kinds of issued document. Only the download requests the stored bytes."""
    require_billing(actor)
    return Invoice.objects.all()


CHARGES = ListQuery(
    rows=charges,
    form_class=ChargeFilter,
    search_fields=("accession__number", "bill_to_name", "description"),
    filter_fields={"state": "state", "kind": "kind"},
    refine=_charge_filters,
    roles=BILLING_ROLES,
)
PRICES = ListQuery(
    rows=price_lists,
    form_class=SearchFilter,
    search_fields=("number", "currency", "reason"),
    roles=BILLING_ROLES,
)
INVOICES = ListQuery(
    rows=invoices,
    form_class=InvoiceFilter,
    search_fields=("code", "payer_name", "payer_account"),
    filter_fields={"kind": "kind", "issued_from": "issued_on__gte", "issued_to": "issued_on__lte"},
    roles=BILLING_ROLES,
)


def accession_charges(actor, accession):
    issue = InvoiceLine.issue_of_charge()
    lines = list(
        charges(actor)
        .filter(accession=accession)
        .annotate(
            issued_at=Subquery(issue.values("document__issued_at")),
            issued_by_name=Subquery(issue.values("document__issued_by_name")),
            issued_account=Subquery(issue.values("document__payer_account")),
        )
        .select_related(
            "payer",
            "recorded_by",
            "assigned__recorded_by",
            "readiness__recorded_by",
            "readiness__version",
            "reversal__recorded_by",
            "reversal__order",
        )
        .defer(
            "readiness__version__pdf", "readiness__version__content", "readiness__version__release"
        )
        .prefetch_related(
            Prefetch(
                "members",
                queryset=ChargeOrder.objects.select_related(
                    "order__test_revision", "order__specimen"
                ).order_by("order_id"),
            ),
            Prefetch(
                "payer_changes",
                queryset=PayerChange.objects.select_related("payer", "recorded_by").order_by(
                    "accession_revision"
                ),
            ),
        )
        .order_by("pk")
    )
    for line in lines:
        if line.invoice_id:
            line.issued_reference = account_reference(line.issued_account, line.bill_to_id)
    return lines


def priced_total(lines):
    """Even a full bigint range of twelve-digit amounts adds exactly, including credits."""
    with localcontext() as ctx:
        ctx.prec = 32
        return sum(
            (line.signed_amount for line in lines if line.state in ("ready", "waiting", "issued")),
            Decimal("0.00"),
        )


def history(lines, accession):
    entries = []

    def add(record, title, reason="", *, action):
        entries.append(
            {
                "title": title,
                "action": action,  # the audit action of the same change (core.history)
                "actor": record.recorded_by,
                "at": record.recorded_at,
                "reason": reason,
            }
        )

    for row in lines:
        name = f"Line {row.pk} · {row.description}"
        original = f"{row.currency} {row.amount:.2f}" if row.amount is not None else "Missing price"
        charged = "billing.charged" if row.amount is not None else "billing.missing_price"
        add(row, f"{name} · {original} · Bill to {row.payer.name}", row.reason, action=charged)
        for change in row.payer_changes.all():
            add(
                change,
                f"{name} · Bill to {change.payer.name}",
                change.reason,
                action="billing.payer_changed",
            )
        if hasattr(row, "assigned"):
            add(
                row.assigned,
                f"{name} · Price assigned · {row.currency_code} {row.signed_amount:.2f}",
                row.assigned.reason,
                action="billing.price_assigned",
            )
        if hasattr(row, "readiness"):
            add(
                row.readiness,
                f"{name} · Ready after {row.readiness.version.code}",
                action="billing.ready",
            )
        if row.invoice_id:
            entries.append(
                {
                    "title": f"{name} · Issued on {row.invoice_code}",
                    "action": "billing.invoice_issued",
                    "at": row.issued_at,
                    "detail": f"Billed to {row.bill_to_name} · Issued by {row.issued_by_name}",
                }
            )
        if hasattr(row, "reversal"):
            source = row.reversal.order or accession
            add(row.reversal, f"{name} · Reversed", source.cancel_reason, action="billing.reversed")
    return sorted(entries, key=lambda entry: entry["at"])
