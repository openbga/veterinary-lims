from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from core.dashboards import Figure, Part, register

from .permissions import ROLES
from .selectors import MATCHES

register(
    Figure(
        key="conditions.pending",
        label=_("Matches without a notification"),
        definition=_(
            "Current matches without a recorded notification. Overdue means past the "
            "laboratory's target, measured from the first matching review."
        ),
        group="risk",
        roles=ROLES,
        url="conditions:match-list",
        query=MATCHES,
        params={"status": "pending"},
        parts=(Part("overdue", _("Overdue"), {"status": "overdue"}),),
        oldest="review__reviewed_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest review"),
        icon="clock-history",
        unit="match",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Pending"),
        order=200,
    )
)
