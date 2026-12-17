"""Publish and read a complete price list for the laboratory's local day.

Publication and order placement take conflicting table locks even before the
first list exists. Readers can place orders concurrently. Hold the shared lock
before reading the placement clock, and read the list after acquiring it.
"""

import datetime
import re
from decimal import Context, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from catalog.models import Panel, Test
from core.audit import record_event
from jobs.locks import share_lock
from results.values import storable

from .models import CURRENCY, MAX_AMOUNT, Item, Price, PriceList
from .permissions import billing_actor, require_billing

STALE = "The price lists or catalog changed. Reopen the form and compare your entries."


def hold_lists():
    if not connection.in_atomic_block:
        raise RuntimeError("Hold the price lists inside the order transaction.")
    with connection.cursor() as cursor:
        cursor.execute("LOCK TABLE billing_pricelist IN SHARE MODE")
        # PostgreSQL sessions operate in UTC. The source check must use the same
        # configured zone as laboratory_date, even before the profile is created.
        cursor.execute(
            "SELECT set_config('billing.laboratory_zone', %s, true)", [settings.TIME_ZONE]
        )


def _effective(day):
    return PriceList.objects.filter(effective_on__lte=day).first()


def later_list(day):
    """The first published list dated after the day, which replaces any list dated earlier for
    new orders from its own effective date."""
    return PriceList.objects.filter(effective_on__gt=day).order_by("effective_on", "number").first()


def _checked_text(value, field, *, required=True, limit=2000):
    if not isinstance(value, str):
        raise ValidationError({field: "Enter text."})
    value = storable(value).strip()
    if required and not value:
        raise ValidationError({field: "This field is required."})
    if len(value) > limit:
        raise ValidationError({field: f"Enter at most {limit} characters."})
    return value


def _money(value, field="amount"):
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or not 0 <= value <= MAX_AMOUNT
        or value.as_tuple().exponent < -2
    ):
        raise ValidationError({field: "Enter 0 to 9999999999.99 with at most two decimal places."})
    return value.quantize(Decimal("0.01"), context=Context(prec=12))


def _catalog(*, lock=False):
    items = {}
    for kind, model in ((Item.PANEL, Panel), (Item.TEST, Test)):
        rows = (
            model.objects.filter(is_active=True).only("code", "name", "revision").order_by("code")
        )
        if lock:
            share_lock(model, rows.values_list("pk", flat=True))
        items[kind] = list(rows)
    return items


def _claim(catalog, latest):
    values = [(kind, row.pk, row.revision) for kind, rows in catalog.items() for row in rows]
    return salted_hmac("billing.publish", str((latest, values)), algorithm="sha256").hexdigest()


def publication(actor):
    """Form inputs and a claim over the whole catalog and most recent publication."""
    require_billing(actor)
    catalog = _catalog()
    latest = PriceList.objects.order_by("-number").first()
    return catalog, latest, _claim(catalog, latest.number if latest else 0)


def _entries(catalog, tests, panels, fees, accession_fee, stat):
    for kind, values in ((Item.TEST, tests), (Item.PANEL, panels)):
        items = {item.pk: item for item in catalog[kind]}
        if not isinstance(values, dict) or any(
            type(pk) is not int or pk not in items for pk in values
        ):
            raise ValidationError("Choose active catalog entries.")
        for pk, amount in values.items():
            row = items[pk]
            yield Price(
                kind=kind,
                **{kind: row},
                description=f"{row.code} · {row.name}",
                amount=_money(amount, f"{kind}_{pk}"),
            )
    for kind, amount in ((Item.ACCESSION, accession_fee), (Item.STAT, stat)):
        if amount is not None:
            yield Price(kind=kind, description=kind.label, amount=_money(amount, kind))
    if not isinstance(fees, dict):
        raise ValidationError({"fees": "Enter a name and amount for each fee."})
    names = set()
    for name, amount in fees.items():
        name = _checked_text(name, "fees", limit=200)
        if name.casefold() in names or any(char in name for char in "\r\n="):
            raise ValidationError({"fees": "Use distinct names without an equals sign."})
        names.add(name.casefold())
        yield Price(kind=Item.FEE, description=name, amount=_money(amount, "fees"))


@transaction.atomic
def publish(
    *,
    actor,
    shown,
    effective_on,
    currency,
    tests,
    panels,
    fees,
    accession_fee=None,
    stat=None,
    reason="",
):
    """Omitted prices stay absent. A later publication never changes an order already placed."""
    current = billing_actor(actor)
    if type(effective_on) is not datetime.date:
        raise ValidationError({"effective_on": "Enter a date."})
    currency = _checked_text(currency, "currency", limit=3)
    if not re.fullmatch(CURRENCY, currency):
        raise ValidationError({"currency": "Enter three capital letters."})
    catalog = _catalog(lock=True)
    with connection.cursor() as cursor:
        cursor.execute("LOCK TABLE billing_pricelist IN SHARE ROW EXCLUSIVE MODE")
    latest = PriceList.objects.order_by("-number").first()
    number = latest.number + 1 if latest else 1
    if not isinstance(shown, str) or not constant_time_compare(shown, _claim(catalog, number - 1)):
        raise ValidationError(STALE)
    if latest and currency != latest.currency:
        raise ValidationError({"currency": f"Keep the laboratory currency {latest.currency}."})
    entries = list(_entries(catalog, tests, panels, fees, accession_fee, stat))
    price_list = PriceList.objects.create(
        effective_on=effective_on,
        number=number,
        currency=currency,
        recorded_by=current,
        recorded_at=timezone.now(),
        reason=_checked_text(reason, "reason", required=bool(latest)),
        entry_count=len(entries),
    )
    for entry in entries:
        entry.price_list = price_list
    Price.objects.bulk_create(entries)
    record_event(
        actor=current,
        action="billing.published",
        obj=price_list,
        after={"number": number, "effective_on": effective_on.isoformat(), "entries": len(entries)},
        reason=price_list.reason,
    )
    return price_list
