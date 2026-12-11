"""Client organization figures on the staff dashboard (core.dashboards). Each counts the Client
organizations list (clients.views.CLIENT_LIST) for the filters its link carries."""

from core.dashboards import Figure, register

from .views import CLIENT_LIST

register(
    Figure(
        key="clients.no_contact",
        label="Active organizations without an active contact",
        definition="Active client organizations with no active contact: add the people the "
        "laboratory deals with there.",
        group="now",
        roles=("client_services",),
        url="clients:client-list",
        query=CLIENT_LIST,
        params={"active": "yes", "contacts": "none"},
        icon="building",
        unit="organization",
        tone="warning",
        status="Incomplete",
        order=300,
    )
)
