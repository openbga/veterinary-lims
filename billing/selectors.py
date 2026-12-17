"""One authorized reading of a charge's effective payer, signed amount and readiness."""

from decimal import Decimal, localcontext

from django.db.models import (
    BigIntegerField,
    Case,
    CharField,
    F,
    OuterRef,
    Prefetch,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce

from core.forms import SearchFilter
from core.lists import ListQuery

from .forms import ChargeFilter
from .models import Charge, ChargeOrder, PayerChange, PriceList
from .permissions import BILLING_ROLES, require_billing


def price_lists(actor):
    require_billing(actor)
    return PriceList.objects.select_related("recorded_by")


def _lines():
    latest = PayerChange.objects.filter(charge=OuterRef("pk")).order_by("-accession_revision")
    return Charge.objects.select_related("accession", "price_list").annotate(
        bill_to_id=Coalesce(
            Subquery(latest.values("payer_id")[:1]), F("payer_id"), output_field=BigIntegerField()
        ),
        bill_to_name=Coalesce(Subquery(latest.values("payer__name")[:1]), F("payer__name")),
        signed_amount=Coalesce("assigned__amount", "amount"),
        currency_code=Coalesce("assigned__currency", "currency"),
        ready_at=F("readiness__recorded_at"),
        state=Case(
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


def ready_charges(actor):
    """One row per eligible charge, with bill_to_id, signed_amount, currency_code and ready_at."""
    return charges(actor).filter(state="ready")


CHARGES = ListQuery(
    rows=charges,
    form_class=ChargeFilter,
    search_fields=("accession__number", "bill_to_name", "description"),
    filter_fields={"state": "state", "kind": "kind"},
    roles=BILLING_ROLES,
)
PRICES = ListQuery(
    rows=price_lists,
    form_class=SearchFilter,
    search_fields=("number", "currency", "reason"),
    roles=BILLING_ROLES,
)


def accession_charges(actor, accession):
    return list(
        charges(actor)
        .filter(accession=accession)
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


def priced_total(lines):
    """Even a full bigint range of twelve-digit amounts adds exactly, including credits."""
    with localcontext() as ctx:
        ctx.prec = 32
        return sum(
            (line.signed_amount for line in lines if line.state in ("ready", "waiting")),
            Decimal("0.00"),
        )


def history(lines, accession):
    entries = []

    def add(record, title, reason=""):
        entries.append(
            {
                "title": title,
                "actor": record.recorded_by,
                "at": record.recorded_at,
                "reason": reason,
            }
        )

    for row in lines:
        name = f"Line {row.pk} · {row.description}"
        original = f"{row.currency} {row.amount:.2f}" if row.amount is not None else "Missing price"
        add(row, f"{name} · {original} · Bill to {row.payer.name}", row.reason)
        for change in row.payer_changes.all():
            add(change, f"{name} · Bill to {change.payer.name}", change.reason)
        if hasattr(row, "assigned"):
            add(
                row.assigned,
                f"{name} · Price assigned · {row.currency_code} {row.signed_amount:.2f}",
                row.assigned.reason,
            )
        if hasattr(row, "readiness"):
            add(row.readiness, f"{name} · Ready after {row.readiness.version.code}")
        if hasattr(row, "reversal"):
            source = row.reversal.order or accession
            add(row.reversal, f"{name} · Reversed", source.cancel_reason)
    return sorted(entries, key=lambda entry: entry["at"])
