"""Show an order's referral and the action available at its current stage."""

from accessions.order_models import OrderStatus
from accessions.permissions import RECEIVE_ROLES

from .models import Laboratory
from .selectors import with_withdrawals
from .services import replacement_refusal


def actions(order, previous, roles):
    if order.is_cancelled or order.accession.is_cancelled or order.status == OrderStatus.REVIEWED:
        return set()
    if not roles.intersection(RECEIVE_ROLES) or not order.specimen.is_testable:
        return set()
    if not previous:
        return {"refer"} if order.status == OrderStatus.ORDERED else set()
    if not previous.received_on:
        return {"refer", "ship", "receive"} if previous.shipped_on else {"refer", "ship"}
    if replacement_refusal(order):
        return set()
    if "supervisor" in roles and not previous.withdrawn:
        return {"receive", "withdraw"}
    return {"receive"}


def order_panel(order, roles):
    referral = with_withdrawals().filter(order=order).first()
    offered = actions(order, referral, roles["user_roles"])
    return {
        "referral": referral,
        "can_refer": "refer" in offered,
        "has_laboratory": not referral
        and "refer" in offered
        and Laboratory.objects.filter(is_active=True).exists(),
    }
