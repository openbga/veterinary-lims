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

from django.db.models import (
    Case,
    CharField,
    Count,
    DateField,
    DateTimeField,
    Exists,
    Func,
    JSONField,
    Min,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    TextField,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce
from django.db.models.lookups import Exact

from accessions.days import laboratory_today, laboratory_zone
from accessions.models import Accession, Status, Subject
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


def _released(*path, outer="pk"):
    """The latest public copy in this reading, including after a change to current records.

    Select only the public scalar. The content includes results and never belongs in a
    portal page's context. The correspondence of subjects and positions is permanent.
    """
    value = Func(
        Cast("content", JSONField()),
        *(Value(part) if isinstance(part, str) else part for part in path),
        function="jsonb_extract_path_text",
        output_field=TextField(),
    )
    return Subquery(
        ReportVersion.objects.filter(accession_id=OuterRef(outer))
        .order_by("-number")
        .annotate(public_value=value)
        .values("public_value")[:1]
    )


def public_subjects():
    """Use the same labels for display and search, including during an amendment."""
    index = Cast(OuterRef("sequence") - 1, TextField())
    return (
        Subject.objects.select_related("animal", "species")
        .annotate(
            public_name=Coalesce(
                _released("animals", index, "name", outer="accession_id"),
                "amended_name",
                "animal__name",
                output_field=TextField(),
            ),
            public_species=Coalesce(
                _released("animals", index, "species", outer="accession_id"),
                "species__common_name",
                output_field=TextField(),
            ),
        )
        .order_by("sequence")
    )


def _public_received():
    # Released copies keep the timestamp to the second. Preserve the original receipt's
    # precise position among simultaneous receipts while it agrees with the released one.
    released = Cast(_released("accession", "received_at"), DateTimeField())
    received = Func(
        Value("second"), "received_at", function="date_trunc", output_field=DateTimeField()
    )
    return Case(
        When(Exact(received, released), then="received_at"),
        default=Coalesce(released, "received_at"),
    )


def public_details(accessions):
    """Use released details for display, sorting and search. Before the first release
    a submission has no amendment and the portal shows its receipt details as before.
    """
    return accessions.annotate(
        public_received=_public_received(),
        public_collected=Coalesce(
            Cast(_released("accession", "collected_on"), DateField()), "collected_on"
        ),
        public_reference=Coalesce(
            _released("accession", "client_reference"),
            "client_reference",
            output_field=TextField(),
        ),
    ).prefetch_related(Prefetch("subjects", queryset=public_subjects(), to_attr="listed_subjects"))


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
    sets through accessions.orders.follow_orders). Exclude Cancelled, Final and Amended.
    An accession reopened by another order is at the laboratory again."""
    return accessions.exclude(status__in=(Status.CANCELLED, Status.FINAL, Status.AMENDED))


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
        oldest=Min(_public_received()),
    )
    return HomeFigures(True, new, waiting["count"], waiting["preliminary"], waiting["oldest"])
