from django.db.models import Exists
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from core.dashboards import Figure, register

from .models import Laboratory
from .selectors import SEND_OUTS


def deadlines_enabled():
    return Exists(Laboratory.objects.filter(deadline_days__isnull=False))


register(
    Figure(
        key="referrals.unshipped",
        label=_("Referred, not shipped"),
        definition=_("Orders with no shipping date. Excludes cancelled orders and accessions."),
        group="now",
        roles=("client_services",),
        url="referrals:list",
        query=SEND_OUTS,
        params={"state": "unshipped"},
        oldest="referred_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest referral"),
        icon="inbox",
        unit="order",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Not shipped"),
        order=450,  # after the submissions item's requests waiting for receipt
    )
)
register(
    Figure(
        key="referrals.overdue",
        label=_("Referrals without results"),
        definition=_(
            "Shipped orders without a current returned report after the referral "
            "laboratory’s deadline in calendar days. Excludes cancelled orders and accessions."
        ),
        group="risk",
        roles=("client_services",),
        url="referrals:list",
        query=SEND_OUTS,
        params={"state": "overdue"},
        oldest="overdue_since",
        oldest_label=pgettext_lazy("dashboard date", "Longest overdue"),
        icon="clock-history",
        unit="order",
        tone="danger",
        enabled=deadlines_enabled,
        order=400,
    )
)
