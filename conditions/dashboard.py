from core.dashboards import Figure, Part, register

from .permissions import ROLES
from .selectors import MATCHES

register(
    Figure(
        key="conditions.pending",
        label="Matches without a notification",
        definition="Current matches without a recorded notification. Overdue means past the "
        "laboratory's target, measured from the first matching review.",
        group="risk",
        roles=ROLES,
        url="conditions:match-list",
        query=MATCHES,
        params={"status": "pending"},
        parts=(Part("overdue", "Overdue", {"status": "overdue"}),),
        oldest="review__reviewed_at",
        oldest_label="Oldest review",
        icon="clock-history",
        unit="match",
        tone="warning",
        status="Pending",
        order=200,
    )
)
