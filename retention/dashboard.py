from django.db.models import Count, Min

from core.dashboards import Figure, register

from .lists import queue

DUE = {"state": "due"}


def due_totals(user, today):
    return (
        queue(today)
        .filtered(user, DUE)
        .order_by()
        .aggregate(count=Count("pk", distinct=True), oldest=Min("due_day"))
    )


register(
    Figure(
        key="retention.due",
        label="Specimens due for disposal",
        definition="One per specimen with a current review, a first due day on or before today "
        "and no recorded disposal. The date is the oldest first due day.",
        roles=("technologist",),
        group="now",
        url="retention:queue",
        query=queue(),
        params=DUE,
        measure=due_totals,
        oldest="due_day",
        oldest_label="Oldest due",
        icon="clock-history",
        tone="warning",
        status="Due",
        unit="specimen",
        order=150,
    )
)
