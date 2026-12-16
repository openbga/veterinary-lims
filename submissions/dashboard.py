from core.dashboards import Figure, register

from .selectors import STAFF_LIST, WAITING

register(
    Figure(
        key="submissions.waiting",
        label="Requests waiting for receipt",
        definition="Portal requests that have no receipt, with the earliest submission time.",
        group="now",
        roles=("client_services",),
        url="submissions:list",
        query=STAFF_LIST,
        params=WAITING,
        oldest="submitted_at",
        oldest_label="Oldest submission",
        unit="request",
        order=400,
    )
)
