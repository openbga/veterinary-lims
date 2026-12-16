from django.db.models import Exists

from core.dashboards import Figure, register

from .models import Laboratory
from .selectors import SEND_OUTS


def deadlines_enabled():
    return Exists(Laboratory.objects.filter(deadline_days__isnull=False))


register(
    Figure(
        key="referrals.unshipped",
        label="Referred, not shipped",
        definition="Orders with no shipping date. Excludes cancelled orders and accessions.",
        group="now",
        roles=("client_services",),
        url="referrals:list",
        query=SEND_OUTS,
        params={"state": "unshipped"},
        oldest="referred_at",
        oldest_label="Oldest referral",
        icon="inbox",
        unit="order",
        tone="warning",
        status="Not shipped",
        order=450,  # after the submissions item's requests waiting for receipt
    )
)
register(
    Figure(
        key="referrals.overdue",
        label="Referrals without results",
        definition="Shipped orders without a current returned report after the referral "
        "laboratory’s deadline in calendar days. Excludes cancelled orders and accessions.",
        group="risk",
        roles=("client_services",),
        url="referrals:list",
        query=SEND_OUTS,
        params={"state": "overdue"},
        oldest="overdue_since",
        oldest_label="Longest overdue",
        icon="clock-history",
        unit="order",
        tone="danger",
        enabled=deadlines_enabled,
        order=400,
    )
)
