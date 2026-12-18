from core.dashboards import Figure, Part, register

from .selectors import IN_FORCE, REGISTER, totals


def _listed(response, part):
    if part == "orders":
        return response.context["orders_on_hold"]
    return response.context["page_obj"].paginator.count


register(
    Figure(
        key="holds.active",
        label="Holds in force",
        definition="Holds covering today that have not been lifted. Each order counts once "
        "across overlapping holds. Cancelled orders and accessions are excluded.",
        group="risk",
        roles=("supervisor",),
        url="holds:register",
        query=REGISTER,
        params=IN_FORCE,
        parts=(Part("orders", "Orders on hold", {}),),
        measure=totals,
        listed=_listed,
        icon="x-octagon",
        unit="hold",
        tone="warning",
        status="In force",
        order=350,
    )
)
