"""Who orders tests on specimens and who cancels an order. Views and accessions.orders both check
these. Every staff role reads orders and the sections' worklists; a client portal account reads
none here.

The admin role does this work too (accounts.roles: admin implies the operational roles)."""

from accounts.roles import has_role, require_role

from .permissions import RECEIVE_ROLES

# Staff who order tests on an accepted specimen: client services at receipt, technologists and
# supervisors at the bench.
ORDER_ROLES = ("client_services", "technologist", "supervisor")

# Staff who cancel an order before it has results: those who receive and cancel accessions.
CANCEL_ROLES = RECEIVE_ROLES


def can_order(user):
    return has_role(user, *ORDER_ROLES)


def require_orderer(user):
    require_role(user, *ORDER_ROLES)


def can_cancel_orders(user):
    return has_role(user, *CANCEL_ROLES)


def require_order_canceller(user):
    require_role(user, *CANCEL_ROLES)
