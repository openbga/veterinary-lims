from django.db.models import Count, Min
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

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
        label=_("Specimens due for disposal"),
        definition=_(
            "One per specimen with a current review, a first due day on or before today "
            "and no recorded disposal. The date is the oldest first due day."
        ),
        roles=("technologist",),
        group="now",
        url="retention:queue",
        query=queue(),
        params=DUE,
        measure=due_totals,
        oldest="due_day",
        oldest_label=pgettext_lazy("dashboard date", "Oldest due"),
        icon="clock-history",
        tone="warning",
        status=pgettext_lazy("dashboard status", "Due"),
        unit="specimen",
        order=150,
    )
)
