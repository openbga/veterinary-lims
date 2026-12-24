from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from core.dashboards import Figure, register

from .selectors import STAFF_LIST, WAITING

register(
    Figure(
        key="submissions.waiting",
        label=_("Requests waiting for receipt"),
        definition=_("Portal requests that have no receipt, with the earliest submission time."),
        group="now",
        roles=("client_services",),
        url="submissions:list",
        query=STAFF_LIST,
        params=WAITING,
        oldest="submitted_at",
        oldest_label=pgettext_lazy("dashboard date", "Oldest submission"),
        unit="request",
        order=400,
    )
)
