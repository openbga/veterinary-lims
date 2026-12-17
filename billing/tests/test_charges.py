from decimal import Decimal as D
from decimal import localcontext

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from accessions.services import cancel_accession, correct_accession
from accessions.tests.order_fixtures import cancel, place
from accessions.tests.test_order_panels import order_from
from billing.charges import add_charge, assign_price
from billing.models import AssignedPrice, Charge, Item, PayerChange, Readiness, Reversal
from billing.selectors import charges, priced_total, ready_charges
from core.models import AuditEvent
from reports.tests.conftest import finish, release

from .conftest import claim, price

pytestmark = pytest.mark.django_db


def test_panel_and_stat(clerk, specimen, screen, cs, tech, titre, chem):
    source = price(
        clerk,
        panels={screen.pk: D("3.20")},
        tests={titre.pk: D("7.01"), chem.pk: D("2.28")},
        accession_fee=D("2.78"),
        stat=D("0.05"),
    )
    rows = order_from(tech, specimen, screen, priority="stat")
    line = Charge.objects.get(kind=Item.PANEL)
    assert line.source_order_id == rows[0].pk and set(line.orders.all()) == set(rows)
    assert line.price_list == source and line.amount == D("3.20")
    assert Charge.objects.count() == 3
    cancel(cs, rows[0])
    assert not Reversal.objects.exists()
    second = place(tech, specimen, rows[0].test)[0]
    assert Charge.objects.count() == 4
    cancel(cs, rows[1])
    assert set(Reversal.objects.values_list("charge__kind", flat=True)) == {Item.PANEL, Item.STAT}
    cancel(cs, second)
    assert Reversal.objects.count() == 4


def test_final(clerk, titre, tech, specimen, releaser, accession):
    price(clerk, tests={titre.pk: D("0.00")})
    order = place(tech, specimen, titre)[0]
    finish(order, tech, releaser)
    version = release(releaser, accession).version
    ready = Readiness.objects.get()
    assert ready.version == version
    assert ready.charge.amount == D("0.00")


def _adjust(clerk, accession, **fields):
    options = dict(
        actor=clerk,
        accession_id=accession.pk,
        shown=claim(clerk, accession),
        kind=Item.MANUAL,
        reason="Approved additional service",
    )
    return add_charge(**(options | fields))


def _resolve(clerk, accession, line, **fields):
    options = dict(
        actor=clerk,
        accession_id=accession.pk,
        charge_id=line.pk,
        shown=claim(clerk, accession, line.pk),
        reason="Confirmed at intake",
        amount=D("0.00"),
    )
    return assign_price(**(options | fields))


def test_ordered_without_a_list_then_published_and_decided_line_by_line(
    clerk, tech, accession, specimen, titre, chem
):
    place(tech, specimen, titre, chem)
    assert charges(clerk).filter(state="missing").count() == 2
    first, second = Charge.objects.order_by("pk")
    assert first.price_list is None and not first.currency
    with pytest.raises(ValidationError, match="currency"):
        _resolve(clerk, accession, first)
    price(clerk, tests={titre.pk: D("85.32"), chem.pk: D("35.16")})
    assert not charges(clerk).exclude(state="missing").exists()
    shown = claim(clerk, accession, first.pk)
    for bad in (
        {"shown": shown},
        {"shown": claim(clerk, accession)},
        {"reason": " "},
        {"amount": D("7.295")},
        {"amount": D("-0.01")},
    ):
        with pytest.raises(ValidationError):
            _resolve(clerk, accession, second, **bad)
    with pytest.raises(ValidationError, match="changed"):
        _adjust(clerk, accession, shown=shown, description="Example", amount=D("0.01"))
    assigned = _resolve(clerk, accession, first, shown=shown)
    assert assigned.recorded_by == clerk and assigned.amount == D("0.00")
    with pytest.raises(ValidationError, match="changed"):
        _resolve(clerk, accession, first)
    assert charges(clerk).get(state="missing") == second
    current = charges(clerk).get(state="waiting")
    assert (current.pk, current.amount, current.signed_amount, current.currency_code) == (
        first.pk,
        None,
        D("0.00"),
        "USD",
    )
    assert not ready_charges(clerk).exists()


def test_adjustments_exact_totals_bill_to_corrections_and_cancellation(
    clerk, accession, cs, clinic, farm, tech, specimen, titre, chem
):
    original = price(clerk, tests={titre.pk: D("26.03")}, fees={"After hours": D("11.87")})
    fee = original.prices.get(kind=Item.FEE)
    place(tech, specimen, titre, chem)
    line = _adjust(clerk, accession, kind=Item.FEE, fee_id=fee.pk)
    assert (line.price, line.price_list, line.description, line.amount) == (
        fee,
        original,
        "After hours",
        D("11.87"),
    )
    shown = claim(clerk, accession)
    price(clerk, fees={"After hours": D("34.55")})
    for invalid in (
        {"kind": Item.FEE, "fee_id": fee.pk},
        {"kind": Item.CREDIT, "description": "Extra", "amount": D("0")},
        {"kind": Item.CREDIT, "description": "Extra", "amount": D("-0.01")},
        {"amount": D("2.00"), "description": "Extra", "reason": " "},
        {"amount": D("2.00"), "description": "Extra", "shown": shown},
        {"amount": 1.01, "description": "Extra"},
        {"amount": D("0.01"), "description": ""},
    ):
        with pytest.raises(ValidationError):
            _adjust(clerk, accession, **invalid)
    _adjust(clerk, accession, description="Large service", amount=D("9999999999.99"))
    submitted = claim(clerk, accession)
    credit = _adjust(
        clerk,
        accession,
        kind=Item.CREDIT,
        amount=D("0.27"),
        description="Allowance",
        shown=submitted,
        reason="Corrected delivery fee",
    )
    assert credit.amount == D("-0.27")
    with pytest.raises(ValidationError, match="changed"):
        _adjust(
            clerk,
            accession,
            kind=Item.CREDIT,
            amount=D("0.27"),
            description="Allowance",
            shown=submitted,
        )
    with localcontext() as ctx:
        ctx.prec = 5
        assert priced_total(charges(clerk)) == D("10000000037.62")
    before = claim(clerk, accession)
    updated = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Producer accepted costs",
        bill_to=farm.pk,
    )
    assert updated.bill_to_id == farm.pk and PayerChange.objects.count() == 5
    assert not Charge.objects.exclude(payer=clinic).exists()
    assert not charges(clerk).exclude(bill_to_id=farm.pk, bill_to_name=farm.name).exists()
    assert PayerChange.objects.get(charge=credit).reason == "Producer accepted costs"
    with pytest.raises(ValidationError, match="changed"):
        _adjust(clerk, accession, amount=D("1"), description="Extra", shown=before)
    last = _adjust(clerk, accession, amount=D("1.00"), description="Final item")
    assert last.payer == farm
    cancel_accession(
        actor=cs,
        accession_id=updated.pk,
        expected_revision=updated.revision,
        reason="Duplicate submission",
    )
    assert Reversal.objects.filter(order=None, recorded_by=cs).count() == 6
    assert not charges(clerk).exclude(state="reversed").exists()
    assert priced_total(charges(clerk)) == D("0")
    assert not ready_charges(clerk).exists()
    with pytest.raises(ValidationError, match="cancelled"):
        _adjust(clerk, accession, amount=D("1"), description="Closed")
    assert AuditEvent.objects.filter(action="billing.payer_changed", actor=cs).count() == 5
    assert AuditEvent.objects.filter(action="billing.reversed", actor=cs).count() == 6


def test_only_billing_may_adjust_even_after_claim_is_issued(clerk, cs, accession, second):
    price(clerk)
    line = Charge.objects.get()
    old_add = claim(clerk, accession)
    old_resolve = claim(clerk, accession, line.pk)
    clerk.groups.clear()
    for actor in (cs, clerk):
        with pytest.raises(PermissionDenied):
            add_charge(
                actor=actor,
                accession_id=accession.pk,
                shown=old_add,
                kind=Item.MANUAL,
                amount=D("0"),
                description="Extra",
                reason="Approved",
            )
        with pytest.raises(PermissionDenied):
            assign_price(
                actor=actor,
                accession_id=accession.pk,
                charge_id=line.pk,
                shown=old_resolve,
                amount=D("0"),
                reason="Approved",
            )
    assert not AssignedPrice.objects.exists()
    assert Charge.objects.count() == 1


def test_panel_price_is_required_even_if_every_test_has_a_price(
    clerk, screen, tech, cs, specimen, titre, chem, releaser, accession
):
    price(
        clerk,
        tests={titre.pk: D("1.03"), chem.pk: D("7.80")},
        accession_fee=D("1.00"),
        stat=D("2.00"),
    )
    panel = {o.test_id: o for o in order_from(tech, specimen, screen, priority="stat")}
    line = charges(clerk).get(state="missing")
    assert line.kind == Item.PANEL
    cancel(cs, panel[chem.pk])
    assert not Reversal.objects.exists()
    finish(panel[titre.pk], tech, releaser)
    version = release(releaser, accession).version
    assert set(ready_charges(clerk).values_list("kind", flat=True)) == {Item.ACCESSION, Item.STAT}
    assigned = _resolve(clerk, accession, line, amount=D("0"))
    assert Readiness.objects.get(charge=line).version == version
    assert ready_charges(clerk).get(kind=Item.PANEL).ready_at == assigned.recorded_at


def test_panel_amount_claim_does_not_survive_one_cancelled_member(
    clerk, tech, cs, accession, specimen, screen
):
    price(clerk)
    orders = order_from(tech, specimen, screen)
    line = Charge.objects.get()
    old = claim(clerk, accession, line.pk)
    cancel(cs, orders[0])
    assert not Reversal.objects.exists()
    with pytest.raises(ValidationError, match="changed"):
        _resolve(clerk, accession, line, amount=D("3.14"), shown=old)
    assigned = _resolve(clerk, accession, line, amount=D("3.32"))
    assert assigned.amount == D("3.32")


def test_a_credit_is_capped_at_the_priced_total(clerk, titre, chem, tech, specimen, accession):
    price(clerk, tests={titre.pk: D("4.00")})
    place(tech, specimen, titre, chem)  # the chemistry order waits for a price
    with pytest.raises(ValidationError, match="priced total of 4.00 USD"):
        _adjust(clerk, accession, kind=Item.CREDIT, amount=D("4.01"), description="Allowance")
    _adjust(clerk, accession, kind=Item.CREDIT, amount=D("1.50"), description="Allowance")
    with pytest.raises(ValidationError, match="priced total of 2.50 USD"):
        _adjust(clerk, accession, kind=Item.CREDIT, amount=D("2.51"), description="Allowance")
    decision = _resolve(clerk, accession, Charge.objects.get(amount__isnull=True), amount=D("1"))
    last = _adjust(clerk, accession, kind=Item.CREDIT, amount=D("3.50"), description="Allowance")
    assert priced_total(charges(clerk)) == D("0.00")
    # Each manual decision's audit event carries the reason recorded with it.
    events = AuditEvent.objects.filter(object_id__in=[str(last.pk), str(decision.pk)])
    assert dict(events.values_list("action", "reason")) == {
        "billing.charged": "Approved additional service",
        "billing.price_assigned": "Confirmed at intake",
    }
