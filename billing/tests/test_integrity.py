"""PostgreSQL enforces the order's full membership, price source and financial history."""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.days import laboratory_today
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_panels import order_from
from billing.models import Charge, ChargeOrder, Item, PriceList
from core.models import AuditEvent

from .conftest import price

pytestmark = pytest.mark.django_db


def attempt_line(orders, source, kind):
    first = orders[0]
    item = source.prices.get()
    line = Charge.objects.create(
        accession=first.accession,
        payer_id=first.accession.bill_to_id,
        recorded_at=first.ordered_at,
        recorded_by=first.ordered_by,
        source_order=first,
        member_count=len(orders),
        kind=kind,
        price=item,
        price_list=source,
        currency=source.currency,
        amount=item.amount,
        description=item.description,
    )
    ChargeOrder.objects.bulk_create(ChargeOrder(charge=line, order=o) for o in orders)
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_partial_panel_cannot_be_charged_even_when_declared_count_matches(
    clerk, tech, specimen, screen
):
    source = price(clerk, panels={screen.pk: D("8.40")})
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        orders = order_from(tech, specimen, screen)
    assert len(orders) == 2
    with (
        pytest.raises(IntegrityError, match="complete price list or ordered item"),
        transaction.atomic(),
    ):
        attempt_line(orders[:1], source, Item.PANEL)
    assert not Charge.objects.exists()


def test_later_and_superseded_lists_cannot_supply_the_placement_price(clerk, tech, specimen, titre):
    old = price(clerk, tests={titre.pk: D("7.31")})
    price(clerk, tests={titre.pk: D("8.19")})
    future = price(
        clerk, tests={titre.pk: D("9.85")}, effective_on=laboratory_today() + timedelta(days=3)
    )
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        orders = place(tech, specimen, titre)
    for invalid in (old, future):
        with (
            pytest.raises(IntegrityError, match="effective on the laboratory day"),
            transaction.atomic(),
        ):
            attempt_line(orders, invalid, Item.TEST)
    assert not Charge.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_additive_install_keeps_original_order_and_guards_current_charges(
    clerk, tech, specimen, titre, chem
):
    graph = MigrationExecutor(connection).loader.graph
    assert graph.leaf_nodes("billing") == [("billing", "0002_invoices")]
    assert ("billing", "0001_price_lists_and_charges") in graph.forwards_plan(
        ("billing", "0002_invoices")
    )
    targets = graph.leaf_nodes()
    MigrationExecutor(connection).migrate([("billing", None)])
    assert "billing_charge" not in connection.introspection.table_names()
    # A current writer on an unmigrated database must never silently skip accounting.
    with pytest.raises(ProgrammingError, match="billing_pricelist"):
        place(tech, specimen, titre)
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        (original,) = place(tech, specimen, titre)
    frozen = OrderedTest.objects.values().get()
    events = list(AuditEvent.objects.order_by("id").values())
    MigrationExecutor(connection).migrate(targets)
    assert OrderedTest.objects.values().get() == frozen
    assert list(AuditEvent.objects.order_by("id").values()) == events
    assert not PriceList.objects.exists() and not Charge.objects.exists()
    (current,) = place(tech, specimen, chem)
    line = Charge.objects.get()
    assert line.source_order == current and line.source_order != original and line.amount is None
    with pytest.raises(IntegrityError, match="Keep the price lists, charges and history"):
        MigrationExecutor(connection).migrate([("billing", None)])
    assert Charge.objects.get() == line


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("audit_only", [False, True])
def test_list_or_billing_history_alone_prevents_rollback(clerk, audit_only):
    if audit_only:
        AuditEvent.objects.create(
            actor=clerk, action="billing.published", object_type="billing.pricelist", object_id="15"
        )
    else:
        price(clerk, fees={"Express": D("19.23")})
    assert not Charge.objects.exists()
    with pytest.raises(IntegrityError, match="Keep the price lists, charges and history"):
        MigrationExecutor(connection).migrate([("billing", None)])
    assert PriceList.objects.exists() != audit_only
