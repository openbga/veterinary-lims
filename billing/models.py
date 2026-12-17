"""Financial history. No updates, including to the outstanding lines of an accession.

A missing test or panel price is a line with no amount. A later decision about that
line, its payer or readiness has its own record. The source order and list never move.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from core.blank_text import NOT_BLANK_PATTERN

MAX_AMOUNT = Decimal("9999999999.99")


class Item(models.TextChoices):
    TEST = "test", "Test"
    PANEL = "panel", "Panel"
    ACCESSION = "accession", "Accession fee"
    STAT = "stat", "STAT surcharge"
    FEE = "fee", "Named fee"
    MANUAL = "manual", "Manual charge"
    CREDIT = "credit", "Credit"


AUTOMATIC = (Item.TEST, Item.PANEL, Item.ACCESSION, Item.STAT)
MANUAL = (Item.FEE, Item.MANUAL, Item.CREDIT)
CURRENCY = "^[A-Z]{3}$"


class Record(models.Model):
    recorded_at = models.DateTimeField(editable=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )

    class Meta:
        abstract = True


class PriceList(Record):
    number = models.PositiveIntegerField(unique=True)
    effective_on = models.DateField()
    currency = models.CharField(max_length=3)
    reason = models.TextField(blank=True)
    entry_count = models.PositiveIntegerField()

    class Meta:
        ordering = ["-effective_on", "-number"]
        constraints = [
            models.CheckConstraint(
                condition=Q(currency__regex=CURRENCY, number__gte=1),
                name="billing_list_currency_number",
            ),
            models.CheckConstraint(
                condition=Q(number=1) | Q(reason__regex=NOT_BLANK_PATTERN),
                name="billing_list_revision_reason",
            ),
        ]

    def __str__(self):
        return f"Price list {self.number}"


class Price(models.Model):
    price_list = models.ForeignKey(PriceList, on_delete=models.PROTECT, related_name="prices")
    kind = models.CharField(max_length=12, choices=Item.choices)
    test = models.ForeignKey("catalog.Test", on_delete=models.PROTECT, null=True, related_name="+")
    panel = models.ForeignKey(
        "catalog.Panel", on_delete=models.PROTECT, null=True, related_name="+"
    )
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    amount__gte=0, amount__lte=MAX_AMOUNT, description__regex=NOT_BLANK_PATTERN
                ),
                name="billing_price_amount_name",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind=Item.TEST, test__isnull=False, panel__isnull=True)
                    | Q(kind=Item.PANEL, panel__isnull=False, test__isnull=True)
                    | Q(
                        kind__in=(Item.ACCESSION, Item.STAT, Item.FEE),
                        test__isnull=True,
                        panel__isnull=True,
                    )
                ),
                name="billing_price_item",
            ),
            models.UniqueConstraint(fields=["price_list", "test"], name="billing_test_once"),
            models.UniqueConstraint(fields=["price_list", "panel"], name="billing_panel_once"),
            models.UniqueConstraint(
                fields=["price_list", "kind"],
                condition=Q(kind__in=(Item.ACCESSION, Item.STAT)),
                name="billing_surcharge_once",
            ),
            models.UniqueConstraint(
                "price_list",
                Lower("description"),
                condition=Q(kind=Item.FEE),
                name="billing_named_fee_once",
            ),
        ]


class Charge(Record):
    accession = models.ForeignKey(
        "accessions.Accession", on_delete=models.PROTECT, related_name="+"
    )
    payer = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    price_list = models.ForeignKey(PriceList, on_delete=models.PROTECT, null=True, related_name="+")
    price = models.ForeignKey(Price, on_delete=models.PROTECT, null=True, related_name="+")
    kind = models.CharField(max_length=12, choices=Item.choices)
    description = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    currency = models.CharField(max_length=3, blank=True)
    reason = models.TextField(blank=True)
    # The first order that triggered an automatic charge, including each optional surcharge.
    source_order = models.ForeignKey(
        "accessions.OrderedTest", on_delete=models.PROTECT, null=True, related_name="+"
    )
    member_count = models.PositiveIntegerField(default=0)
    orders = models.ManyToManyField(
        "accessions.OrderedTest", through="ChargeOrder", related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(description__regex=NOT_BLANK_PATTERN)
                & (
                    Q(kind__in=AUTOMATIC, source_order__isnull=False, reason="")
                    | Q(kind__in=MANUAL, source_order__isnull=True, reason__regex=NOT_BLANK_PATTERN)
                ),
                name="billing_charge_source",
            ),
            models.CheckConstraint(
                condition=(
                    Q(amount__isnull=True, price__isnull=True, kind__in=(Item.TEST, Item.PANEL))
                    | (
                        Q(amount__isnull=False, currency__regex=CURRENCY)
                        & (
                            Q(kind=Item.CREDIT, amount__lt=0, amount__gte=-MAX_AMOUNT)
                            | (~Q(kind=Item.CREDIT) & Q(amount__gte=0, amount__lte=MAX_AMOUNT))
                        )
                    )
                ),
                name="billing_charge_amount",
            ),
            models.CheckConstraint(
                condition=Q(kind=Item.TEST, member_count=1)
                | Q(kind=Item.PANEL, member_count__gte=1)
                | (~Q(kind__in=(Item.TEST, Item.PANEL)) & Q(member_count=0)),
                name="billing_charge_members",
            ),
            models.UniqueConstraint(
                fields=["kind", "source_order"], name="billing_order_charge_once"
            ),
        ]


class ChargeOrder(models.Model):
    """Only the priced item owns its members. Surcharges do not duplicate them."""

    charge = models.ForeignKey(Charge, on_delete=models.PROTECT, related_name="members")
    order = models.OneToOneField(
        "accessions.OrderedTest", on_delete=models.PROTECT, related_name="+", primary_key=True
    )


class AssignedPrice(Record):
    """Billing supplied a price that was missing when work was ordered."""

    charge = models.OneToOneField(Charge, on_delete=models.PROTECT, related_name="assigned")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    reason = models.TextField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    reason__regex=NOT_BLANK_PATTERN,
                    amount__gte=0,
                    amount__lte=MAX_AMOUNT,
                    currency__regex=CURRENCY,
                ),
                name="billing_assigned_price",
            )
        ]


class PayerChange(Record):
    charge = models.ForeignKey(Charge, on_delete=models.PROTECT, related_name="payer_changes")
    payer = models.ForeignKey("clients.Client", on_delete=models.PROTECT, related_name="+")
    accession_revision = models.PositiveIntegerField()
    reason = models.TextField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["charge", "accession_revision"], name="billing_payer_change_once"
            ),
            models.CheckConstraint(
                condition=Q(reason__regex=NOT_BLANK_PATTERN), name="billing_reassignment_reason"
            ),
        ]


class Reversal(Record):
    charge = models.OneToOneField(Charge, on_delete=models.PROTECT, related_name="reversal")
    # No order means cancellation of the whole accession.
    order = models.ForeignKey(
        "accessions.OrderedTest", on_delete=models.PROTECT, null=True, related_name="+"
    )


class Readiness(Record):
    charge = models.OneToOneField(Charge, on_delete=models.PROTECT, related_name="readiness")
    version = models.ForeignKey("reports.ReportVersion", on_delete=models.PROTECT, related_name="+")
