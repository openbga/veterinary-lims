"""Offer payers, including organizations with earlier work that are now inactive."""

from clients.models import Client
from core.lookups import CLIENT_SEARCH, Lookup, register

from .models import account_reference
from .permissions import require_billing


def _payers(request):
    require_billing(request.user)
    return Client.objects.all()


def payer_label(payer):
    reference = account_reference(payer.account_number, payer.pk)
    status = "" if payer.is_active else " · Inactive"
    return f"{payer.name} · {reference}{status}"


register(
    Lookup(
        "billing-payers",
        _payers,
        (*CLIENT_SEARCH, "pk"),
        ("name", "pk"),
        label=payer_label,
    )
)
