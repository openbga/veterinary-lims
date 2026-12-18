"""The runs' figure on the Technologist dashboard (core.dashboards)."""

from core.dashboards import Figure, register

from .forms import AWAITING
from .selectors import RUNS

register(
    Figure(
        key="runs.awaiting_acceptance",
        label="Runs waiting for acceptance",
        definition="Runs not accepted or rejected yet that hold a result or a control value, "
        "whose operator is someone else, the oldest set up first.",
        group="now",
        roles=("technologist",),
        url="runs:list",
        query=RUNS,
        params={"decision": AWAITING},
        oldest="created_at",
        oldest_label="Oldest set up",
        icon="check2",
        unit="run",
        tone="hold",
        status="Waiting for acceptance",
        order=140,
    )
)
