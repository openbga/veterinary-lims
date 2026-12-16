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

import datetime
from typing import NamedTuple

from django.db.models import CharField, Count, Exists, Min, OuterRef, Q
from django.db.models.functions import Cast

from accessions.days import laboratory_today, laboratory_zone
from accessions.models import Accession, Status
from accounts.grant_ends import in_force
from accounts.models import User
from clients.models import ClientSite, PortalAccess
from clients.portal import client_scope, current_access
from core.models import AccessKind, AccessRecord

from .models import ReportVersion

NO_ACCESS = object()  # portal_accessions: read the account's access now


def portal_accessions(user, access=NO_ACCESS):
    """The accessions `user` (a portal account, as read for the page) may see. `access`, when
    given, is the account's access as current_access read it in this reading (None: none in
    force), so a page reads it once."""
    if access is NO_ACCESS:
        access = current_access(user)
    if access is None:
        return Accession.objects.none()
    accessions = client_scope(Accession.objects.all(), user, field="submitter_id")
    if access.whole_organization:
        return accessions
    sites = client_scope(ClientSite.objects.filter(is_active=True), user).filter(
        pk__in=access.sites.values("pk")
    )
    return accessions.filter(submitter_site__in=sites)


def portal_readers(accession):
    """The inverse of portal_accessions, for a release with many potential readers.
    Match current_access in one query, using the same database clock for grant expiry.
    A grant narrowed to sites needs this accession's active submitting site."""
    scope = Q(whole_organization=True)
    if accession.submitter_site_id:
        scope |= Q(
            sites__pk=accession.submitter_site_id,
            sites__client_id=accession.submitter_id,
            sites__is_active=True,
        )
    grants = PortalAccess.objects.filter(in_force(), scope, client_id=accession.submitter_id)
    return User.objects.filter(
        is_active=True, client_id=accession.submitter_id, pk__in=grants.values("user_id")
    )


def portal_versions(user):
    """The released report versions of the accessions `user` may see (without copy or PDF)."""
    return ReportVersion.objects.filter(accession__in=portal_accessions(user))


def has_access(user):
    """Whether `user` has a portal access in force (it may see some of its organization's work)."""
    return current_access(user) is not None


# --- What the portal home counts, and the Reports list filters for --------------------------------

NEW_DAYS = 30  # New reports: released on one of the laboratory's last 30 days, today included


def _since(today):
    """The instant the laboratory's day NEW_DAYS - 1 days before `today` began."""
    first = today - datetime.timedelta(days=NEW_DAYS - 1)
    return datetime.datetime.combine(first, datetime.time(), tzinfo=laboratory_zone())


def _downloaded_by(user):
    """Whether the version (OuterRef pk) has an access record of `user` downloading it."""
    return Exists(
        AccessRecord.objects.filter(
            account_id=user.pk,
            kind=AccessKind.FILE,
            object_type=ReportVersion._meta.label_lower,
            object_id=Cast(OuterRef("pk"), CharField()),
        )
    )


def only_new(accessions, user, today=None):
    """`accessions` narrowed to New reports: the current version (the latest released; a
    replaced one counts no more) released on one of the laboratory's last NEW_DAYS days
    (accessions.days, the laboratory's zone) and not downloaded by `user`, by its access records
    (core.access, kind File)."""
    today = today or laboratory_today()
    later = ReportVersion.objects.filter(
        accession_id=OuterRef("accession_id"), number__gt=OuterRef("number")
    )
    fresh = (
        ReportVersion.objects.filter(accession_id=OuterRef("pk"), released_at__gte=_since(today))
        .filter(~Exists(later))
        .exclude(_downloaded_by(user))
    )
    return accessions.filter(Exists(fresh))


def only_at_laboratory(accessions):
    """`accessions` narrowed to At the laboratory, by the accession's status (which the release
    sets: accessions.orders.follow_orders): neither Cancelled nor Final. An accession reopened
    after a final version (a test ordered since) is at the laboratory again."""
    return accessions.exclude(status__in=(Status.CANCELLED, Status.FINAL))


def only_preliminary(accessions):
    """At the laboratory with status Preliminary (a version released, work still to report): the
    part the home names."""
    return accessions.filter(status=Status.PRELIMINARY)


class HomeFigures(NamedTuple):
    access: bool  # an access in force: without one, neither count is shown
    new: int
    at_laboratory: int
    preliminary: int  # the part of at_laboratory with a preliminary version
    oldest: object  # the earliest receipt among at_laboratory, or None


def home_figures(user, today=None):
    """The portal home's counts for `user`: its access read once, then two aggregate queries,
    each over the accessions it may see (portal_accessions) as the Reports list filters them."""
    access = current_access(user)
    if access is None:
        return HomeFigures(False, 0, 0, 0, None)
    accessions = portal_accessions(user, access)
    new = only_new(accessions, user, today).aggregate(count=Count("pk"))["count"]
    waiting = only_at_laboratory(accessions).aggregate(
        count=Count("pk"),
        preliminary=Count("pk", filter=Q(status=Status.PRELIMINARY)),
        oldest=Min("received_at"),
    )
    return HomeFigures(True, new, waiting["count"], waiting["preliminary"], waiting["oldest"])
