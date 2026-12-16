"""Current receipt shares. A decision counts even on a subsequently cancelled accession.
The full comparison, including counts and reasons, lives on Laboratory indicators.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Q
from django.urls import reverse

from ..days import day_start
from ..specimen_models import Decision
from ..specimen_selectors import received_specimens


def share(part, whole):
    if not whole:
        return None
    return (Decimal(part) * 100 / Decimal(whole)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def receipt_outcomes(user, today):
    first = today.replace(day=1)
    current = (
        received_specimens()
        .exclude(decision=Decision.PENDING)
        .filter(
            decided_at__gte=day_start(first), decided_at__lt=day_start(today + timedelta(days=1))
        )
        .aggregate(
            decided=Count("pk"),
            rejected=Count("pk", filter=Q(decision=Decision.REJECTED)),
            deviation=Count("pk", filter=Q(decision=Decision.DEVIATION)),
        )
    )
    for key in ("rejected", "deviation"):
        current[f"{key}_share"] = share(current[key], current["decided"])
    return {
        "current": current,
        "count": current["decided"],
        "today": today,
        "url": reverse("indicators:overview"),
    }
