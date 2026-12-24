"""Billing work and issued amounts from the same scoped queries as the linked lists."""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, Min, Q, Sum
from django.urls import reverse
from django.utils.translation import gettext, pgettext_lazy
from django.utils.translation import gettext_lazy as _

from accessions.days import laboratory_date
from accessions.views import ACCESSION_LIST
from clients.views import CLIENT_LIST
from core.dashboards import Figure, Panel, register

from .dashboard_filters import FINAL_NO_CHARGES, READY_PAYERS
from .models import InvoiceKind
from .permissions import BILLING_ROLES
from .selectors import CHARGES, INVOICES, MISSING_BILLING_CONTACT, READY, price_lists

ZERO = Decimal("0.00")


def _currency(user):
    return price_lists(user).order_by("number").values_list("currency", flat=True).first()


def _ready(user, _today):
    charges = CHARGES.filtered(user, READY).aggregate(
        count=Count("pk"), total=Sum("signed_amount", default=ZERO), oldest=Min("ready_at")
    )
    payers = CLIENT_LIST.filtered(user, READY_PAYERS).count()
    return {
        **charges,
        "payers": payers,
        "oldest": laboratory_date(charges["oldest"]) if charges["oldest"] else None,
        "currency": _currency(user),
        "charges_url": reverse("billing:charges", query=READY),
        "payers_url": reverse("clients:client-list", query=READY_PAYERS),
    }


def _ready_links(data):
    return (
        (data["charges_url"], data["count"]),
        (data["payers_url"], data["payers"]),
    )


def _issued(user, today):
    month_start = today.replace(day=1)
    previous_end = month_start - timedelta(days=1)
    periods = [
        {"name": gettext("This month"), "first": month_start, "last": today},
        {
            "name": gettext("Previous month"),
            "first": previous_end.replace(day=1),
            "last": previous_end,
        },
    ]
    filters = [
        {"kind": kind, "issued_from": period["first"], "issued_to": period["last"]}
        for period in periods
        for kind in (InvoiceKind.INVOICE, InvoiceKind.CREDIT)
    ]
    rows, subsets = INVOICES.filtered_sets(user, filters)
    aggregates = {}
    for index, subset in enumerate(subsets):
        matching = Q(pk__in=subset.order_by().values("pk"))
        aggregates[f"count_{index}"] = Count("pk", filter=matching)
        aggregates[f"total_{index}"] = Sum("total", filter=matching, default=ZERO)
    totals = rows.aggregate(**aggregates)
    documents = [
        {
            "count": totals[f"count_{index}"],
            "total": totals[f"total_{index}"],
            "url": reverse("billing:invoices", query=params),
        }
        for index, params in enumerate(filters)
    ]
    periods[0]["documents"], periods[1]["documents"] = documents[:2], documents[2:]
    return {
        "count": sum(document["count"] for document in documents),
        "periods": periods,
        "currency": _currency(user),
    }


def _issued_links(data):
    return [
        (document["url"], document["count"])
        for period in data["periods"]
        for document in period["documents"]
    ]


register(
    Panel(
        key="billing.ready",
        label=_("Ready to invoice"),
        definition=_(
            "Charges made ready by a final report that have not been issued on an invoice, "
            "with the signed total, the bill-to organizations and the first day any became ready."
        ),
        group="now",
        roles=BILLING_ROLES,
        query=CHARGES,
        measure=_ready,
        template="billing/_ready_dashboard.html",
        links=_ready_links,
        linked_queries=(CLIENT_LIST,),
    )
)
register(
    Figure(
        key="billing.final_no_charges",
        label=_("Final with no charges"),
        definition=_(
            "Accessions first finalized on or after the first price list's effective date "
            "with no recorded charge line other than credits, with the oldest final release."
        ),
        group="now",
        roles=BILLING_ROLES,
        url="accessions:list",
        query=ACCESSION_LIST,
        params=FINAL_NO_CHARGES,
        oldest="first_final_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest release"),
        icon="file-earmark-text",
        unit="accession",
        tone="warning",
        order=200,
    )
)
register(
    Figure(
        key="billing.ready_without_contact",
        label=_("Ready charges without a billing contact"),
        definition=_(
            "Ready charges for inactive bill-to organizations or for organizations with no "
            "active contact with the Billing responsibility."
        ),
        group="risk",
        roles=BILLING_ROLES,
        url="billing:charges",
        query=CHARGES,
        params=MISSING_BILLING_CONTACT,
        icon="person-circle",
        unit="charge line",
        tone="warning",
    )
)
register(
    Panel(
        key="billing.issued",
        label=_("Issued invoices and credit notes"),
        definition=_(
            "Counts and signed amounts by document type and local issue date for this "
            "month through today and the previous whole calendar month."
        ),
        group="doing",
        roles=BILLING_ROLES,
        query=INVOICES,
        measure=_issued,
        template="billing/_issued_dashboard.html",
        links=_issued_links,
    )
)
