"""Synthetic holds through the supervisor workflow."""

from accessions.days import laboratory_date
from accessions.order_models import OrderedTest
from accounts.models import User
from holds import rules, services


def place(actor, *orders, **values):
    today = laboratory_date(rules.clock())
    if orders:
        values["order_ids"] = [order.pk for order in orders]
    return services.place_hold(
        actor=actor,
        starts_on=values.pop("starts_on", today),
        ends_on=values.pop("ends_on", today),
        reason=values.pop("reason", "Check the recorded order number."),
        **values,
    )


def example_hold():
    order = OrderedTest.objects.filter(status="ordered").order_by("pk").first()
    return place(User.objects.get(username="demo_supervisor"), order)
