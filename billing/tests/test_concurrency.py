"""Competing financial and clinical changes use the same PostgreSQL snapshot boundaries."""

from decimal import Decimal as D
from functools import partial

import pytest
from django.core.exceptions import ValidationError

from accessions.services import correct_accession
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from billing.charges import add_charge, assign_price
from billing.models import AssignedPrice, Charge, Item, PayerChange, PriceList
from billing.pricing import publication
from billing.selectors import charges
from core.models import AuditEvent

from .conftest import claim, price

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("publish_first", [True, False])
@pytest.mark.parametrize("initial", [True, False])
def test_the_whole_placement_precedes_or_follows_publication(
    clerk, tech, specimen, titre, chem, publish_first, initial
):
    old = price(clerk, tests={titre.pk: D("2.31"), chem.pk: D("4.40")}) if initial else None
    writer = partial(
        price, clerk, tests={titre.pk: D("3.12"), chem.pk: D("4.45")}, accession_fee=D("0.44")
    )
    order = partial(place, tech, specimen, titre, chem)
    if publish_first:
        published, orders = race(writer, order)
        expected = {Item.TEST: [D("3.12"), D("4.45")], Item.ACCESSION: [D("0.44")]}
    else:
        orders, published = race(order, writer)
        expected = {Item.TEST: [D("2.31"), D("4.40")] if old else [None, None]}
    assert len(orders) == 2
    observed = {}
    for line in Charge.objects.order_by("pk"):
        assert line.price_list == (published if publish_first else old)
        observed.setdefault(line.kind, []).append(line.amount)
    assert observed == expected


def test_competing_publications_and_price_decisions_accept_one_claim(clerk, second, accession):
    shown = publication(clerk)[2]
    publish = partial(price, clerk, shown=shown)
    first, refused = race(publish, publish)
    assert isinstance(refused, ValidationError) and PriceList.objects.get() == first
    target = Charge.objects.get()
    assign = partial(
        assign_price,
        actor=clerk,
        accession_id=accession.pk,
        charge_id=target.pk,
        shown=claim(clerk, accession, target.pk),
        amount=D("7.23"),
        reason="Checked agreed amount",
    )
    saved, refused = race(assign, assign)
    assert isinstance(refused, ValidationError) and AssignedPrice.objects.get() == saved
    extra = partial(
        add_charge,
        actor=clerk,
        accession_id=accession.pk,
        kind=Item.MANUAL,
        shown=claim(clerk, accession),
        description="Courier",
        amount=D("12.32"),
        reason="Requested delivery",
    )
    saved, refused = race(extra, extra)
    assert isinstance(refused, ValidationError) and Charge.objects.get(kind=Item.MANUAL) == saved
    assert AuditEvent.objects.filter(action="billing.price_assigned").count() == 1
    assert AuditEvent.objects.filter(action="billing.charged").count() == 1


@pytest.mark.parametrize("correct_first", [True, False])
def test_correct_bill_to_and_placement_serialize(
    cs, clerk, tech, accession, specimen, clinic, farm, titre, correct_first
):
    price(clerk, tests={titre.pk: D("2")})
    change = partial(
        correct_accession,
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Requested billing change",
    )
    order = partial(place, tech, specimen, titre)
    placed, updated = race(order, change) if not correct_first else race(change, order)[::-1]
    line = charges(clerk).get()
    assert line.bill_to_id == updated.bill_to_id == farm.pk
    assert line.source_order == placed[0]
    assert line.payer == (farm if correct_first else clinic)
    assert PayerChange.objects.count() == int(not correct_first)
