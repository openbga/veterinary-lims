"""The portal home's panel of work and reports (core.panels names it for "portal.home"): New
reports and At the laboratory, each a count that opens the portal's Reports list filtered to it
(reports.portal.home_figures counts with the list's own filters). No animal name, owner name or
result is shown: only counts and the oldest date received."""

from urllib.parse import urlencode

from django.urls import reverse

from .portal import home_figures


def _list(show):
    return f"{reverse('portal_reports:accessions')}?{urlencode({'show': show})}"


def home_panel(user, roles):
    return {
        "portal_work": home_figures(user),
        "portal_work_urls": {
            "new": _list("new"),
            "laboratory": _list("laboratory"),
            "preliminary": _list("preliminary"),
        },
    }
