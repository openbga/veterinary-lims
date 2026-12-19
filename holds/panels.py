"""The Holds panel on a run's page (core.panels), for supervisors: the holds placed on the run and
the ways to place one or to find the reports released with its orders."""

from .models import Hold
from .selectors import with_state


def run_panel(run, roles):
    # The page read the roles in its own reading; only a supervisor reads holds.
    if "supervisor" not in roles["user_roles"]:
        return {"run_holds": None}
    return {"run_holds": list(with_state(Hold.objects.filter(run=run).order_by("-pk")))}
