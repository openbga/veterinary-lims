"""Two administrative examples on orders created in this seed run only."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.days import laboratory_date
from accessions.order_models import OrderedTest, OrderStatus
from accounts.models import User

from .models import Laboratory
from .services import order_state, record_shipment, refer_order, save_laboratory


def seed_setup(ctx):
    """No register is created without fresh orders."""


def seed_records(ctx):
    example = (ctx.created.get("accessions") or {}).get("herd")
    if not example or Laboratory.objects.exists():
        return
    accounts = {
        user.username: user
        for user in User.objects.filter(username__in=("demo_supervisor", "demo_client_services"))
    }
    orders = list(
        OrderedTest.objects.filter(accession=example, status=OrderStatus.ORDERED)
        .select_related("accession", "specimen")
        .order_by("pk")[:2]
    )
    if not orders or len(accounts) != 2:
        return
    desk = accounts["demo_client_services"]
    try:
        with transaction.atomic():
            laboratory = save_laboratory(
                actor=accounts["demo_supervisor"],
                code="DEMO-REF",
                name="Example Harbor Reference Laboratory",
                deadline_days=1,
            )
            for index, order in enumerate(orders):
                entry = refer_order(
                    actor=desk,
                    order_id=order.pk,
                    shown=order_state(order),
                    laboratory_id=laboratory.pk,
                    laboratory_revision=laboratory.revision,
                )
                if index:
                    record_shipment(
                        actor=desk,
                        order_id=order.pk,
                        shown=order_state(entry.order),
                        shipped_on=laboratory_date(order.accession.received_at),
                        tracking_number="DEMO-TRACK-001",
                    )
    except PermissionDenied, ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("The demonstration referral examples could not be recorded.")
