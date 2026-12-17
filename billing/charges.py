"""Order, cancellation, correction and final-release effects.

The registered callbacks run inside the clinical service's authorization and
locks. Billing's own actions take the same accession lock and recheck a claim
before any write. Only financial history records carry amounts or manual text.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accessions.days import laboratory_date
from accessions.models import Accession, Priority, Status
from accessions.order_models import OrderedTest, OrderStatus
from core.audit import record_event
from reports.models import Kind, ReportedState, ReportVersion

from .models import (
    AssignedPrice,
    Charge,
    ChargeOrder,
    InvoiceLine,
    Item,
    PayerChange,
    Price,
    PriceList,
    Readiness,
    Reversal,
)
from .permissions import billing_actor, require_billing
from .pricing import _checked_text, _effective, _money, hold_lists

STALE = "The accession, charges or prices changed. Reopen the form to check the current details."
CANCELLED = "This accession was cancelled. Its charges are closed."
NO_CURRENCY = "Publish a price list to set the laboratory currency first."
CREDIT_LIMIT = (
    "Enter a credit up to the accession’s priced total of {total} {currency}. "
    "Assign missing prices first if they should be credited."
)


def _active(accession):
    return Charge.objects.filter(
        ~Exists(InvoiceLine.issue_of_charge()), accession=accession, reversal__isnull=True
    )


def _audit(action, row, **details):
    record_event(
        actor=row.recorded_by,
        action=f"billing.{action}",
        obj=row,
        after={"charge": row.pk if isinstance(row, Charge) else row.charge_id, **details},
        reason=getattr(row, "reason", ""),
    )


def _create(accession, actor, at, *, members=(), **fields):
    line = Charge.objects.create(
        accession=accession,
        payer_id=accession.bill_to_id,
        recorded_at=at,
        recorded_by=actor,
        member_count=len(members),
        **fields,
    )
    if members:
        ChargeOrder.objects.bulk_create(ChargeOrder(charge=line, order=row) for row in members)
    _audit(
        "charged" if line.amount is not None else "missing_price",
        line,
        accession=accession.pk,
        payer=line.payer_id,
        price=line.price_id,
        price_list=line.price_list_id,
        source_order=line.source_order_id,
        orders=[row.pk for row in members],
    )
    return line


def _placed(accession, orders):
    first = orders[0]
    at = first.ordered_at
    price_list = _effective(laboratory_date(at))
    panel_id = first.panel_revision.panel_id if first.panel_revision_id else None
    prices = {}
    if price_list:
        wanted = Q(kind__in=(Item.ACCESSION, Item.STAT))
        if panel_id:
            wanted |= Q(panel_id=panel_id)
        else:
            wanted |= Q(test_id__in=[order.test_id for order in orders])
        prices = {
            (row.kind, row.test_id or row.panel_id): row for row in price_list.prices.filter(wanted)
        }

    def add(kind, price, members=(), description=""):
        _create(
            accession,
            first.ordered_by,
            at,
            members=members,
            kind=kind,
            price_list=price_list,
            price=price,
            currency=price_list.currency if price_list else "",
            amount=price.amount if price else None,
            description=description or price.description,
            source_order=members[0] if members else first,
        )

    if panel_id:
        add(
            Item.PANEL,
            prices.get((Item.PANEL, panel_id)),
            orders,
            f"{first.panel_code} · {first.panel_name}",
        )
    else:
        for order in orders:
            add(
                Item.TEST,
                prices.get((Item.TEST, order.test_id)),
                [order],
                f"{order.test_code} · {order.test_name}",
            )
    # The first eligible placement decides each optional fee, including its absence.
    other = (
        OrderedTest.objects.filter(accession=accession)
        .exclude(status=OrderStatus.CANCELLED)
        .exclude(pk__in=[order.pk for order in orders])
    )
    if (fee := prices.get((Item.ACCESSION, None))) and not other.exists():
        add(Item.ACCESSION, fee)
    if (
        first.is_stat
        and (fee := prices.get((Item.STAT, None)))
        and not other.filter(priority=Priority.STAT).exists()
    ):
        add(Item.STAT, fee)


def _reverse(lines, actor, at, order=None):
    for line in lines:
        row = Reversal.objects.create(charge=line, recorded_by=actor, recorded_at=at, order=order)
        _audit("reversed", row, order=row.order_id)


def _cancelled_order(order):
    active = _active(order.accession)
    remaining = OrderedTest.objects.filter(accession=order.accession).exclude(
        status=OrderStatus.CANCELLED
    )
    # A panel stays charged for as long as any of its original members remains.
    items = active.filter(members__order=order).exclude(members__order__in=remaining)
    _reverse(items, order.cancelled_by, order.cancelled_at, order)
    fees = []
    if not remaining.exists():
        fees.append(Item.ACCESSION)
    if order.is_stat and not remaining.filter(priority=Priority.STAT).exists():
        fees.append(Item.STAT)
    _reverse(active.filter(kind__in=fees), order.cancelled_by, order.cancelled_at, order)
    # Cancelling the last add-on may restore a final without another release.
    if order.accession.status in (Status.FINAL, Status.AMENDED):
        _after_final(order.accession, order.cancelled_by, order.cancelled_at)


def _cancelled_accession(accession):
    _reverse(_active(accession), accession.cancelled_by, accession.cancelled_at)


def _corrected(*, actor, accession, before, reason):
    if accession.bill_to_id == before.bill_to_id:
        return
    at = timezone.now()
    for line in _active(accession):
        change = PayerChange.objects.create(
            charge=line,
            recorded_at=at,
            recorded_by=actor,
            payer_id=accession.bill_to_id,
            accession_revision=accession.revision,
            reason=reason,
        )
        _audit("payer_changed", change, payer=change.payer_id, revision=accession.revision)


def _ready(version, lines, actor, at):
    """A reviewed member is necessary. Cancelled siblings are allowed if covered too."""
    candidates = list(
        lines.filter(readiness__isnull=True)
        .filter(Q(amount__isnull=False) | Q(assigned__isnull=False))
        .prefetch_related("members")
    )
    if not candidates:
        return
    covered = dict(version.reported_orders.values_list("order_id", "state"))
    for line in candidates:
        if line.member_count:
            states = {covered.get(link.order_id) for link in line.members.all()}
            if ReportedState.REVIEWED not in states or not states.issubset(
                {ReportedState.REVIEWED, ReportedState.CANCELLED}
            ):
                continue
        row = Readiness.objects.create(
            charge=line, version=version, recorded_by=actor, recorded_at=at
        )
        _audit("ready", row, version=version.pk)


def _released(version):
    if version.is_final:
        _ready(version, _active(version.accession), version.released_by, version.released_at)


def _after_final(accession, actor, at, *, resolved=None):
    # A later price decision can refer to an earlier final covering that exact item,
    # even if an unrelated add-on is pending now. New manual lines wait for completion.
    lines = _active(accession)
    if resolved is not None:
        lines = lines.filter(pk=resolved.pk)
    elif accession.status not in (Status.FINAL, Status.AMENDED):
        return
    version = (
        ReportVersion.objects.filter(accession=accession, kind=Kind.FINAL)
        .order_by("-number")
        .first()
    )
    if version:
        _ready(version, lines, actor, at)


def _state(actor, accession, at, charge_id):
    price_list = _effective(laboratory_date(at))
    currency = PriceList.objects.order_by("number").values_list("currency", flat=True).first()
    lines = list(
        Charge.objects.filter(accession=accession)
        .annotate(issue_id=Subquery(InvoiceLine.issue_of_charge().values("document_id")))
        .order_by("pk", "members__order_id")
        .values_list(
            "pk",
            "assigned__pk",
            "reversal__pk",
            "readiness__pk",
            "issue_id",
            "members__order_id",
            "members__order__revision",
            "members__order__status",
        )
    )
    payload = (
        actor.pk,
        "assign" if charge_id is not None else "add",
        charge_id,
        accession.pk,
        accession.revision,
        accession.bill_to_id,
        lines,
        currency,
        price_list.pk if price_list else None,
    )
    return (
        currency,
        price_list,
        salted_hmac("billing.charge", str(payload), algorithm="sha256").hexdigest(),
    )


def charge_form_state(actor, accession, *, charge_id=None):
    require_billing(actor)
    return _state(actor, accession, timezone.now(), charge_id)


def _locked(actor, accession_id, shown, *, charge_id=None):
    current = billing_actor(actor)
    if type(accession_id) is not int or not 0 < accession_id < 2**63:
        raise ValidationError(STALE)
    accession = Accession.objects.select_for_update().filter(pk=accession_id).first()
    if not accession:
        raise ValidationError(STALE)
    if accession.is_cancelled:
        raise ValidationError(CANCELLED)
    hold_lists()
    at = timezone.now()
    currency, price_list, expected = _state(current, accession, at, charge_id)
    if not isinstance(shown, str) or not constant_time_compare(shown, expected):
        raise ValidationError(STALE)
    if not currency:
        raise ValidationError(NO_CURRENCY)
    return current, accession, at, currency, price_list


@transaction.atomic
def add_charge(
    *, actor, accession_id, shown, kind, reason, amount=None, description="", fee_id=None
):
    current, accession, at, currency, price_list = _locked(actor, accession_id, shown)
    price = None
    if kind == Item.FEE:
        if amount is not None or description:
            raise ValidationError("A named fee supplies its own description and price.")
        if not price_list or type(fee_id) is not int or not 0 < fee_id < 2**63:
            raise ValidationError({"fee_id": "Choose a current named fee."})
        price = Price.objects.filter(pk=fee_id, price_list=price_list, kind=Item.FEE).first()
        if not price:
            raise ValidationError({"fee_id": "Choose a current named fee."})
        description, amount = price.description, price.amount
    elif kind in (Item.MANUAL, Item.CREDIT) and fee_id is None:
        description = _checked_text(description, "description", limit=200)
        amount = _money(amount)
        if kind == Item.CREDIT:
            if not amount:
                raise ValidationError({"amount": "Enter a positive credit."})
            # The accession is locked, so its active lines cannot change before this one is saved.
            total = _active(accession).aggregate(
                total=Coalesce(Sum(Coalesce("assigned__amount", "amount")), Decimal("0.00"))
            )["total"]
            if amount > total:
                raise ValidationError(
                    {"amount": CREDIT_LIMIT.format(total=total, currency=currency)}
                )
            amount = amount.copy_negate()
    else:
        raise ValidationError("Choose one named fee, manual charge or credit.")
    line = _create(
        accession,
        current,
        at,
        kind=kind,
        reason=_checked_text(reason, "reason"),
        price=price,
        price_list=price_list if price else None,
        amount=amount,
        currency=currency,
        description=description,
    )
    _after_final(accession, current, at)
    return line


@transaction.atomic
def assign_price(*, actor, accession_id, charge_id, shown, amount, reason):
    current, accession, at, currency, _ = _locked(actor, accession_id, shown, charge_id=charge_id)
    if type(charge_id) is not int or not 0 < charge_id < 2**63:
        raise ValidationError(STALE)
    line = (
        _active(accession).filter(pk=charge_id, amount__isnull=True, assigned__isnull=True).first()
    )
    if not line:
        raise ValidationError(STALE)
    decision = AssignedPrice.objects.create(
        charge=line,
        recorded_by=current,
        recorded_at=at,
        amount=_money(amount),
        currency=currency,
        reason=_checked_text(reason, "reason"),
    )
    _audit("price_assigned", decision)
    _after_final(accession, current, at, resolved=line)
    return decision
