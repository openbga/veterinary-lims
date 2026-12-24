"""The frame's own figure on the Administrator dashboard (core.dashboards): announcements showing
now, counted from the Announcements list (core.announcement_views.ANNOUNCEMENT_LIST) filtered to
Showing, which the count opens."""

from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from .announcement_views import ANNOUNCEMENT_LIST
from .dashboards import Figure, register

register(
    Figure(
        key="core.announcements_showing",
        label=_("Announcements showing now"),
        definition=_(
            "Announcements showing now to staff, clients or on the sign-in page: started "
            "and not yet ended or withdrawn."
        ),
        group="now",
        roles=("admin",),
        url="announcement-list",
        query=ANNOUNCEMENT_LIST,
        params={"state": "showing"},
        icon="megaphone",
        unit="announcement",
        tone="info",
        status=pgettext_lazy("dashboard status", "Showing"),
        order=300,
    )
)
