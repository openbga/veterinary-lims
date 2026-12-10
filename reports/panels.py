"""The Reports panel of an accession's page (core.panels names it): the accession's released
versions, the current one marked and the others marked as replaced, each to read and to download,
and for a holder of Can review and release results a link to release the next version (after a
final version, only once a test ordered since is reviewed). Called
inside the page's one reading, so the panel agrees with the rest of the page."""

from django.urls import reverse

from .permissions import can_release
from .selectors import accession_versions, unreported_orders


def accession_panel(accession, roles):
    versions = accession_versions(accession)
    latest = versions[-1] if versions else None
    may = can_release(None, roles=roles["user_roles"], capabilities=roles["user_capabilities"])
    # After a final version the link comes back only once a test ordered since is reviewed; before
    # it, the release page says why a release is refused, if it is.
    offered = may and not accession.is_cancelled
    if offered and latest is not None and latest.is_final:
        offered = unreported_orders().filter(accession_id=accession.pk).exists()
    return {
        "report_versions": list(reversed(versions)),  # the current one first
        "report_release_url": (
            reverse("reports:release", kwargs={"pk": accession.pk}) if offered else ""
        ),
    }
