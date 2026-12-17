"""The group form chooses a premises and its owning client together."""

from core.ids import whole_number
from core.lookups import Lookup, register

from .group_selectors import group_premises, premises_option
from .permissions import require_animal_keeper


def _premises(request):
    require_animal_keeper(request.user)
    if "client" in request.GET:
        return group_premises(whole_number(request.GET["client"]) or 0)
    return group_premises()


register(
    Lookup(
        "group-premises",
        _premises,
        (
            "client__name",
            "client__account_number",
            "name",
            "code",
            "premises_number",
            "location_identifier",
        ),
        ("client__name", "name", "pk"),
        label=premises_option,
    )
)
