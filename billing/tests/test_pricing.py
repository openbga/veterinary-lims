"""Whole-list publication, exact arithmetic and the local day of placement."""

from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from billing.models import AssignedPrice, Charge, ChargeOrder, Item, Price, PriceList
from billing.pricing import publication
from billing.selectors import charges, price_lists
from core.models import AuditEvent
from core.seeding import clock

from .conftest import price

pytestmark = pytest.mark.django_db


def test_local_day_and_later_list_replace_every_price_without_repricing(
    clerk, tech, specimen, add, titre, chem, settings
):
    settings.TIME_ZONE = "America/New_York"
    day = laboratory_today() + timedelta(days=2)
    earlier = price(clerk, tests={titre.pk: D("7.22"), chem.pk: D("1.22")}, accession_fee=D("2"))
    price(clerk, effective_on=day, tests={titre.pk: D("5")})
    latest = price(clerk, effective_on=day, tests={titre.pk: D("0")})
    when = day_start(day)
    # The request's active time zone must not move the billing day.
    with timezone.override("Asia/Tokyo"), clock(when - timedelta(minutes=10)):
        (original,) = place(tech, specimen, titre)
    with timezone.override("Pacific/Honolulu"), clock(when + timedelta(minutes=10)):
        more = add(decision="accepted")
        new = place(tech, more, chem, titre)
    first = Charge.objects.get(members__order=original)
    current = Charge.objects.get(members__order=next(order for order in new if order.test == titre))
    missing = Charge.objects.get(members__order=next(order for order in new if order.test == chem))
    assert (first.price_list, first.amount, first.recorded_at) == (
        earlier,
        D("7.22"),
        original.ordered_at,
    )
    assert (current.price_list, current.amount) == (latest, D("0.00"))
    assert (missing.price_list, missing.amount, missing.price_id) == (latest, None, None)
    assert charges(clerk).get(state="missing") == missing
    assert Charge.objects.get(kind=Item.ACCESSION).amount == D("2")
    assert PriceList.objects.count() == 3


def test_rejects_nonmonetary_values_before_the_database_can_round(clerk, titre):
    for value in (
        D("1.001"),
        D("1.230"),
        D("NaN"),
        D("sNaN"),
        D("-Infinity"),
        D("Infinity"),
        D("-0.01"),
        D("10000000000"),
        1.18,
        1,
        "2.70",
        True,
    ):
        with pytest.raises(ValidationError):
            price(clerk, tests={titre.pk: value})
    for fields in (
        {"currency": "US"},
        {"currency": "usd"},
        {"currency": "ÄBC"},
        {"tests": {True: D("2.00")}},
        {"panels": {0: D("1")}},
        {"fees": {"Courier": D("0"), "courier": D("1")}},
        {"effective_on": timezone.now()},
    ):
        with pytest.raises(ValidationError):
            price(clerk, **fields)
    assert not PriceList.objects.exists()
    row = price(clerk, fees={"Example": D("9999999999.99")})
    assert row.prices.get().amount == D("9999999999.99")
    assert (
        not AuditEvent.objects.filter(object_type__startswith="billing.")
        .exclude(action="billing.published")
        .exists()
    )


def test_publish_refuses_a_stale_catalog_or_list_and_a_currency_switch(
    clerk, titre, make_test, serum, clinpath
):
    catalog_claim = publication(clerk)[2]
    make_test("ADDED", "New catalog entry", clinpath, [], [serum])
    with pytest.raises(ValidationError, match="catalog"):
        price(clerk, shown=catalog_claim)
    original = publication(clerk)[2]
    first = price(clerk, currency="EUR", fees={"Example": D("0")}, reason="")
    for fields in (
        {"currency": "USD"},
        {"currency": "EUR", "reason": "\u2003"},
        {"shown": original, "currency": "EUR"},
    ):
        with pytest.raises(ValidationError):
            price(clerk, **fields)
    assert price_lists(clerk).get() == first


def test_monthly_publication_is_atomic_and_forbidden_to_non_billing(
    clerk, cs, tech, sup, make_user, clinic, titre
):
    root = make_user("owner", is_superuser=True, is_staff=True)
    portal = make_user("portal", client=clinic)
    suspended = make_user("suspended", "billing", is_active=False)
    for actor in (root, portal, suspended, cs, tech, sup, None):
        for reader in (publication, charges, price_lists):
            with pytest.raises(PermissionDenied):
                reader(actor)
        with pytest.raises(PermissionDenied):
            price(actor, tests={titre.pk: D("1")})
    with (
        patch("billing.pricing.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        price(clerk, tests={titre.pk: D("2")})
    assert not PriceList.objects.exists() and not Price.objects.exists()


def test_order_rollback_retains_no_financial_or_order_rows(tech, specimen, titre, chem):
    with (
        patch("billing.charges.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        place(tech, specimen, titre, chem)
    assert not OrderedTest.objects.exists()
    assert not Charge.objects.exists() and not ChargeOrder.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


def test_database_guards_complete_lists_and_exact_values(clerk, tech, specimen, titre):
    source = price(clerk, tests={titre.pk: D("3.87")})
    (order,) = place(tech, specimen, titre)
    line = Charge.objects.get()
    assert line.price_id == source.prices.get().pk
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for change in (
        lambda: PriceList.objects.update(currency="CAD"),
        lambda: Price.objects.update(amount=D("0")),
        lambda: Charge.objects.update(amount=D("0")),
        lambda: ChargeOrder.objects.filter(order=order).delete(),
        lambda: Price.objects.create(
            price_list=source, kind=Item.FEE, amount=D("3"), description="Extra"
        ),
        lambda: AssignedPrice.objects.create(
            charge=line,
            recorded_by=clerk,
            recorded_at=timezone.now(),
            amount=D("3"),
            currency="USD",
            reason="Second amount",
        ),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            change()
    for value in ("9.001", "NaN", "Infinity", "-Infinity", "10000000000.00"):
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                """INSERT INTO billing_price (kind, description, amount, price_list_id)
                    VALUES ('fee', 'Invalid', %s::numeric, %s)""",
                [value, source.pk],
            )


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Pacific/Honolulu"])
def test_named_fee_claim_crosses_midnight_only_if_the_same_list_applies(
    clerk, accession, settings, zone
):
    from .conftest import claim
    from .test_charges import _adjust

    settings.TIME_ZONE = zone
    tomorrow = laboratory_today() + timedelta(days=1)
    change = tomorrow + timedelta(days=1)
    first = price(clerk, fees={"Transport": D("0.01")})
    old_fee = first.prices.get()
    next_list = price(clerk, effective_on=change, fees={"Transport": D("0.47")})
    shown = claim(clerk, accession)
    with timezone.override("UTC"), clock(day_start(tomorrow)):
        earlier = _adjust(clerk, accession, kind=Item.FEE, fee_id=old_fee.pk, shown=shown)
        shown = claim(clerk, accession)
    with timezone.override("UTC"), clock(day_start(change)):
        with pytest.raises(ValidationError, match="changed"):
            _adjust(clerk, accession, kind=Item.FEE, fee_id=old_fee.pk, shown=shown)
        later = _adjust(clerk, accession, kind=Item.FEE, fee_id=next_list.prices.get().pk)
    earlier.refresh_from_db()
    assert (earlier.amount, earlier.price_list) == (D("0.01"), first)
    assert (later.amount, later.price_list) == (D("0.47"), next_list)
