"""Synthetic prices for browser exercises only. No prices ship with the demonstration."""

from decimal import Decimal

from accessions.days import laboratory_today
from accounts.models import User
from billing.models import PriceList
from billing.pricing import publication, publish
from billing.selectors import charges
from catalog.models import Test


def billing_examples():
    actor = User.objects.get(username="demo_billing")
    line = charges(actor).filter(state="missing").order_by("pk").first()
    assert line is not None
    example = PriceList.objects.order_by("number").first()
    if not example:
        example = publish(
            actor=actor,
            shown=publication(actor)[2],
            effective_on=laboratory_today(),
            currency="USD",
            tests={Test.objects.get(code="CBC").pk: Decimal("12.34")},
            panels={},
            fees={"Example courier": Decimal("5.20")},
        )
    return example.pk, line.accession_id, line.pk
