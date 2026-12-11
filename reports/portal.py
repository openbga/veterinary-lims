"""What a client portal account may see of accessions and their released reports.

Every query starts from the signed-in account's access (clients.portal.current_access): under the
roadmap's open decision 4 at its default, an account sees the accessions its own organization
submitted, all of them with a whole-organization grant, and only those submitted from one of the
sites it may see (clients.portal.portal_sites, by the accession's submitting site) with a site
grant. An account with no access in force (none set, ended, or granting nothing) sees none: it
has sent no accession itself. Another organization's accession, version or file is
indistinguishable from a missing one (the views answer 404).

Only released versions exist in reports.models (nothing unreleased can be read from them), and no
page of the portal shows a result: the client reads them in the released report.

These read; they decide the scope themselves (they are the portal's authorization) and are called
in the page's one reading with the account read in it.
"""

from accessions.models import Accession
from clients.portal import client_scope, current_access, portal_sites

from .models import ReportVersion


def portal_accessions(user):
    """The accessions `user` (a portal account, as read for the page) may see."""
    access = current_access(user)
    if access is None:
        return Accession.objects.none()
    accessions = client_scope(Accession.objects.all(), user, field="submitter_id")
    if access.whole_organization:
        return accessions
    return accessions.filter(submitter_site__in=portal_sites(user))


def portal_versions(user):
    """The released report versions of the accessions `user` may see (without copy or PDF)."""
    return ReportVersion.objects.filter(accession__in=portal_accessions(user))


def has_access(user):
    """Whether `user` has a portal access in force (it may see some of its organization's work)."""
    return current_access(user) is not None
