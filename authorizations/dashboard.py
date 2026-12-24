"""Counts on the supervisor's register and priority on the open-order bench."""

from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from accessions.dashboard.sections import SectionRowProvider, register_provider
from core.dashboards import Figure, register

from .permissions import MANAGERS, covered
from .selectors import REGISTER

register_provider(
    SectionRowProvider(
        app="authorizations",
        prepare=lambda rows, today: rows,
        parts=(),
        preferred=lambda user: covered(user, "entry"),
    )
)

register(
    Figure(
        key="authorizations.ending",
        label=_("Authorizations ending"),
        definition=_(
            "Personal authorizations and proficiency certifications ending today or "
            "within the notice period, including upcoming records and excluding withdrawals."
        ),
        group="risk",
        roles=MANAGERS,
        url="authorizations:register",
        query=REGISTER,
        params={"status": "ending"},
        oldest="ends_on",
        oldest_label=pgettext_lazy("dashboard date", "Soonest end"),
        status=pgettext_lazy("dashboard status", "Ending soon"),
        tone="warning",
        icon="calendar3",
        order=150,
    )
)
