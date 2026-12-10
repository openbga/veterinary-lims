"""The Reports panel of an accession's page (core.panels names it): the accession's released
versions, the current one marked and the others marked as replaced, each to read and to download,
and for a holder of Can review and release results a link to release the next version. Called
inside the page's one reading, so the panel agrees with the rest of the page."""

from django.urls import reverse

from .permissions import can_release
from .selectors import accession_versions


def accession_panel(accession, roles):
    versions = accession_versions(accession)
    final = any(version.is_final for version in versions)
    releases = (
        can_release(None, roles=roles["user_roles"], capabilities=roles["user_capabilities"])
        and not accession.is_cancelled
        and not final
    )
    return {
        "report_versions": list(reversed(versions)),  # the current one first
        "report_release_url": (
            reverse("reports:release", kwargs={"pk": accession.pk}) if releases else ""
        ),
        "report_final": final,
    }
