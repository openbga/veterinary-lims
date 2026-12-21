"""A submitter sees its submissions. Others see just the versions currently shared with them.

Every portal read in one page uses the same account, access and snapshot. In particular a
recipient's access to an accession never authorizes a query over all its report versions.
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
    F,
    Func,
    JSONField,
    Max,
    Min,
    OuterRef,
    Prefetch,
    Q,
    Subquery,
    TextField,
    Value,
    When,
)
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce, Concat, JSONObject, NullIf
from django.db.models.lookups import Exact
from django.utils.translation import pgettext_lazy

from accessions.days import laboratory_today, laboratory_zone
from accessions.models import Accession, Status, Subject, SubjectKind
from accounts.grant_ends import in_force
from accounts.models import User
from animals.vocabulary import Sex
from clients.models import ClientSite, PortalAccess
from clients.portal import client_scope, current_access
from core.models import AccessKind, AccessRecord

from .models import DeliveryMethod, Kind, ReportDelivery, ReportVersion
from .recipients import eligible_recipients

# An accession's status as the portal names it in the person's language (core.language), in its
# filter and in reports/portal/_status.html. Staff pages keep the model's English labels.
STATUS_NAMES = {
    Status.RECEIVED: pgettext_lazy("accession status", "Received"),
    Status.IN_PROGRESS: pgettext_lazy("accession status", "In progress"),
    Status.PRELIMINARY: pgettext_lazy("accession status", "Preliminary"),
    Status.FINAL: pgettext_lazy("accession status", "Final"),
    Status.AMENDED: pgettext_lazy("accession status", "Amended"),
    Status.CANCELLED: pgettext_lazy("accession status", "Cancelled"),
}

NO_ACCESS = object()  # portal_accessions: read the account's access now


class PortalScope(NamedTuple):
    accessions: object
    versions: object
    client_id: int | None


def portal_scope(user, access=NO_ACCESS):
    if access is NO_ACCESS:
        access = current_access(user)
    if access is None or not access.applies_to(user) or not user.is_active:
        return PortalScope(
            Accession.objects.none().annotate(
                own_submission=Value(False), public_status=F("status")
            ),
            ReportVersion.objects.none(),
            None,
        )

    submitted = client_scope(Accession.objects.all(), user, field="submitter_id")
    recipients = eligible_recipients().filter(
        Q(contact=None) | Q(contact_id=access.contact_id),
        organization_id=user.client_id,
        method=DeliveryMethod.PORTAL,
    )
    if not access.whole_organization:
        sites = client_scope(ClientSite.objects.filter(is_active=True), user).filter(
            pk__in=access.sites.values("pk")
        )
        submitted = submitted.filter(submitter_site__in=sites)
        recipients = recipients.filter(site__in=sites)
    shared = ReportDelivery.objects.filter(recipient__in=recipients)
    versions = ReportVersion.objects.filter(
        Q(accession__in=submitted) | Q(pk__in=shared.values("version_id"))
    )
    accessions = Accession.objects.filter(
        Q(pk__in=submitted) | Q(pk__in=shared.values("version__accession_id"))
    )
    # The submitter may follow work as it happens. Additional recipients see the state
    # of their last released copy, including while an amendment or new order is open.
    state = Case(
        When(kind=Kind.PRELIMINARY, then=Value(Status.PRELIMINARY)),
        When(amendment__isnull=False, then=Value(Status.AMENDED)),
        default=Value(Status.FINAL),
        output_field=CharField(),
    )
    latest = versions.filter(accession_id=OuterRef("pk")).order_by("-number")
    return PortalScope(
        accessions.annotate(
            own_submission=Q(submitter_id=user.client_id),
            public_status=Case(
                When(submitter_id=user.client_id, then=F("status")),
                default=Subquery(latest.annotate(state=state).values("state")[:1]),
                output_field=CharField(),
            ),
        ),
        versions,
        user.client_id,
    )


def portal_accessions(user, access=NO_ACCESS):
    return portal_scope(user, access).accessions


def portal_versions(user):
    return portal_scope(user).versions


def _released(versions, *path, outer="pk"):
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
        versions.filter(accession_id=OuterRef(outer))
        .order_by("-number")
        .annotate(public_value=value)
        .values("public_value")[:1]
    )


def public_subjects(scope):
    """Use the same labels for display and search, including during an amendment."""
    index = Cast(OuterRef("sequence") - 1, TextField())
    versions = scope.versions

    def submission(field):
        return Case(When(accession__submitter_id=scope.client_id, then=F(field)))

    return (
        # A group's copy is fixed at receipt, so pages show it from the subject.
        Subject.objects.only("pk", "accession", "sequence", "kind", "group", "group_snapshot")
        .annotate(
            public_number=Coalesce(
                _released(versions, "animals", index, "number", outer="accession_id"),
                submission("animal__number"),
                output_field=TextField(),
            ),
            public_name=Coalesce(
                _released(versions, "animals", index, "name", outer="accession_id"),
                submission("amended_name"),
                submission("animal__name"),
                output_field=TextField(),
            ),
            public_species=Coalesce(
                _released(versions, "animals", index, "species", outer="accession_id"),
                submission("species__common_name"),
                output_field=TextField(),
            ),
            # Released copies list a group apart from the animals; an accession has one group.
            public_group=_released(versions, "groups", "0", "number", outer="accession_id"),
        )
        .filter(
            Q(accession__submitter_id=scope.client_id)
            | Q(public_number__isnull=False)
            | Q(group__isnull=False, public_group__isnull=False)
        )
        # A pool mixes specimens of animals the list already names.
        .exclude(kind=SubjectKind.POOL)
        .order_by("sequence")
    )


def _public_received(versions):
    # Released copies keep the timestamp to the second. Preserve the original receipt's
    # precise position among simultaneous receipts while it agrees with the released one.
    released = Cast(_released(versions, "accession", "received_at"), DateTimeField())
    received = Func(
        Value("second"), "received_at", function="date_trunc", output_field=DateTimeField()
    )
    return Case(
        When(own_submission=False, then=released),
        When(Exact(received, released), then="received_at"),
        default=Coalesce(released, "received_at"),
    )


def public_details(scope):
    """Use released details for display, sorting and search. Before the first release
    a submission has no amendment and the portal shows its receipt details as before.
    """
    versions = scope.versions
    return (
        scope.accessions.only("number", "status")
        .annotate(
            public_site=Coalesce(
                _released(versions, "submitter", "site"),
                Case(When(own_submission=True, then=F("submitter_site__name"))),
                output_field=TextField(),
            ),
            public_received=_public_received(versions),
            public_collected=Coalesce(
                Cast(_released(versions, "accession", "collected_on"), DateField()),
                Case(When(own_submission=True, then=F("collected_on"))),
            ),
            public_reference=Coalesce(
                _released(versions, "accession", "client_reference"),
                Case(When(own_submission=True, then=F("client_reference"))),
                output_field=TextField(),
            ),
        )
        .prefetch_related(
            Prefetch("subjects", queryset=public_subjects(scope), to_attr="listed_subjects")
        )
    )


def portal_readers(accession):
    """The submitting organization's portal readers for a release.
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


def recipient_readers(version):
    """One original notice route per delivery and eligible account, including overlaps.

    The single join through the account's organization names a particular delivery.
    A whole-organization grant still needs the exact link for a named contact.
    """
    valid = ReportDelivery.objects.filter(
        version=version,
        recipient__in=eligible_recipients().filter(method=DeliveryMethod.PORTAL),
    )
    return (
        User.objects.annotate(
            delivery_id=F("client__report_recipients__deliveries__pk"),
        )
        .alias(
            named_contact_id=F("client__report_recipients__contact_id"),
            named_site_id=F("client__report_recipients__site_id"),
        )
        .filter(
            in_force("portal_access__ends_at"),
            Q(named_contact_id=None) | Q(named_contact_id=F("portal_access__contact_id")),
            Q(portal_access__whole_organization=True) | Q(portal_access__sites=F("named_site_id")),
            is_active=True,
            portal_access__client_id=F("client_id"),
            delivery_id__in=valid.values("pk"),
        )
        .distinct()
    )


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


def only_new(accessions, user, versions, today=None):
    """`accessions` narrowed to New reports: the current version (the latest released; a
    replaced one counts no more) released on one of the laboratory's last NEW_DAYS days
    (accessions.days, the laboratory's zone) and not downloaded by `user`, by its access records
    (core.access, kind File)."""
    today = today or laboratory_today()
    later = versions.filter(accession_id=OuterRef("accession_id"), number__gt=OuterRef("number"))
    fresh = (
        versions.filter(accession_id=OuterRef("pk"), released_at__gte=_since(today))
        .filter(~Exists(later))
        .exclude(_downloaded_by(user))
    )
    return accessions.filter(Exists(fresh))


def only_at_laboratory(accessions):
    """`accessions` narrowed to At the laboratory, by the accession's status (which the release
    sets through accessions.orders.follow_orders). Exclude Cancelled, Final and Amended.
    An accession reopened by another order is at the laboratory again."""
    return accessions.exclude(public_status__in=(Status.CANCELLED, Status.FINAL, Status.AMENDED))


def only_preliminary(accessions):
    """At the laboratory with status Preliminary (a version released, work still to report): the
    part the home names."""
    return accessions.filter(public_status=Status.PRELIMINARY)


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
    scope = portal_scope(user, access)
    accessions, versions = scope.accessions, scope.versions
    new = only_new(accessions, user, versions, today).aggregate(count=Count("pk"))["count"]
    waiting = only_at_laboratory(accessions).aggregate(
        count=Count("pk"),
        preliminary=Count("pk", filter=Q(public_status=Status.PRELIMINARY)),
        oldest=Min(_public_received(versions)),
    )
    return HomeFigures(True, new, waiting["count"], waiting["preliminary"], waiting["oldest"])


# --- Reports by animal ----------------------------------------------------------------------------


def latest_version(versions, field, outer="pk"):
    """`field` of the accession's latest version among `versions` (OuterRef `outer`)."""
    return Subquery(
        versions.filter(accession_id=OuterRef(outer)).order_by("-number").values(field)[:1]
    )


def _released_tests(versions):
    """The names of the tests the latest public copy reports (reviewed) on the subject's (OuterRef
    sequence) specimens, as a JSON list: only the names, never a result. A specimen names its
    subject by kind and place, and a place is one subject's on its accession."""
    names = Func(
        Cast("content", JSONField()),
        Value(
            "$.specimens[*] ? (@.animal == $place || @.group == $place)"
            '.tests[*] ? (@.state == "reviewed").name'
        ),
        JSONObject(place=OuterRef("sequence")),
        function="jsonb_path_query_array",
        output_field=JSONField(),
    )
    return Subquery(
        versions.filter(accession_id=OuterRef("accession_id"))
        .order_by("-number")
        .annotate(names=names)
        .values("names")[:1],
        output_field=JSONField(),
    )


def animal_rows(scope):
    """The animals and groups of the accessions the account may see, one row per subject, with
    the key that brings one animal's submissions together: its number as the public copy (or,
    before a release, the own submission) gives it, a group's number for a group, else the subject
    alone. Each row carries the public owner and client reference of its accession and its
    received time, for search and order, from the released copy as public_details does."""
    versions = scope.versions

    def submission(field):
        return Case(When(accession__submitter_id=scope.client_id, then=F(field)))

    received = scope.accessions.annotate(received_shown=_public_received(versions)).filter(
        pk=OuterRef("accession_id")
    )
    return (
        public_subjects(scope)
        .filter(accession__in=scope.accessions)
        .annotate(
            animal_key=Case(
                When(
                    group__isnull=False,
                    then=Concat(
                        Value("g:"),
                        Coalesce(
                            "public_group",
                            KT("group_snapshot__number"),
                            Cast("pk", TextField()),
                        ),
                    ),
                ),
                When(
                    ~Q(public_number=""),
                    public_number__isnull=False,
                    then=Concat(Value("a:"), "public_number"),
                ),
                default=Concat(Value("s:"), Cast("pk", TextField())),
                output_field=TextField(),
            ),
            public_owner=Coalesce(
                _released(versions, "owner", outer="accession_id"),
                submission("accession__owner__name"),
                submission("accession__owner_name"),
                output_field=TextField(),
            ),
            public_reference=Coalesce(
                _released(versions, "accession", "client_reference", outer="accession_id"),
                submission("accession__client_reference"),
                output_field=TextField(),
            ),
            received_shown=Subquery(received.values("received_shown")[:1]),
        )
    )


def search_animals(rows, text):
    """`rows` (animal_rows) narrowed to the subjects of animals whose name, number, species,
    owner or client reference contains `text`, on any of their submissions."""
    text = (text or "").strip()
    if not text:
        return rows
    matching = rows.filter(
        Q(public_name__icontains=text)
        | Q(public_number__icontains=text)
        | Q(public_species__icontains=text)
        | Q(public_owner__icontains=text)
        | Q(public_reference__icontains=text)
        | Q(group_snapshot__name__icontains=text)
        | Q(group_snapshot__number__icontains=text)
    )
    return rows.filter(animal_key__in=matching.values("animal_key"))


def animal_keys(rows):
    """One row per animal of `rows`: its key, the latest receipt among its submissions and its
    name, for ordering and pagination."""
    return rows.values("animal_key").annotate(
        latest=Max("received_shown"),
        shown_name=Max(
            Coalesce(
                NullIf("public_name", Value("")),
                NullIf("public_number", Value("")),
                KT("group_snapshot__name"),
                output_field=TextField(),
            )
        ),
    )


class PortalAnimal(NamedTuple):
    key: str
    subject: object  # the latest submission's subject: names and signalment
    signalment: object  # what includes/signalment.html reads, from the public copy
    accession: object  # the latest submission (public_details, with its latest report)
    tests: tuple  # the test names of the latest report for this animal
    earlier: tuple  # the animal's other submissions, newest first


class PublicSignalment(NamedTuple):
    """An animal's signalment as its latest public copy names it, in the shape
    includes/signalment.html reads from a Subject."""

    species_name: str
    breed_shown: str
    sex: str
    sex_label: str
    age_text: str
    is_group: bool = False
    is_pool: bool = False

    def get_sex_display(self):
        return self.sex_label


SEXES = {str(label): value for value, label in Sex.choices}


def portal_animals(scope, keys):
    """The animals with these keys (animal_keys), in that order: each one's latest submission with
    its latest report version, the test names that report gives the animal, its signalment as the
    report gives it (before a release, an own submission's subject as received) and its earlier
    submissions."""
    versions = scope.versions
    index = Cast(OuterRef("sequence") - 1, TextField())

    def copied(field):
        return _released(versions, "animals", index, field, outer="accession_id")

    subjects = list(
        animal_rows(scope)
        .filter(animal_key__in=keys)
        .annotate(
            public_breed=copied("breed"),
            public_sex=copied("sex"),
            public_age=copied("age"),
            released_tests=_released_tests(versions),
        )
        .order_by("-received_shown", "-accession_id", "sequence")
    )
    accessions = {
        accession.pk: accession
        for accession in public_details(scope)
        .filter(pk__in={subject.accession_id for subject in subjects})
        .annotate(
            report_pk=latest_version(versions, "pk"),
            report_code=latest_version(versions, "code"),
            report_kind=latest_version(versions, "kind"),
            report_amendment=latest_version(versions, "amendment_id"),
            report_released=latest_version(versions, "released_at"),
        )
    }
    # Before a release only the submitter sees an accession: its subject as received. Never a
    # shared accession's current record.
    unreleased = [
        subject.pk
        for subject in subjects
        if subject.public_sex is None
        and subject.group_id is None
        and accessions[subject.accession_id].own_submission
    ]
    received = (
        Subject.objects.select_related("species", "breed", "animal").in_bulk(unreleased)
        if unreleased
        else {}
    )
    by_key = {}
    for subject in subjects:
        by_key.setdefault(subject.animal_key, []).append(subject)
    animals = []
    for key in keys:
        rows = by_key.get(key)
        if not rows:
            continue
        latest = rows[0]
        if latest.group_id is not None:
            signalment = latest
        elif latest.pk in received:  # an own submission not released yet
            signalment = received[latest.pk]
        else:
            signalment = PublicSignalment(
                latest.public_species or "",
                latest.public_breed or "",
                SEXES.get(latest.public_sex or "", ""),
                latest.public_sex or "",
                latest.public_age or "",
            )
        names = []
        for name in latest.released_tests or ():
            if name not in names:
                names.append(name)
        seen = {latest.accession_id}
        earlier = []
        for row in rows[1:]:
            if row.accession_id not in seen:
                seen.add(row.accession_id)
                earlier.append(accessions[row.accession_id])
        animals.append(
            PortalAnimal(
                key,
                latest,
                signalment,
                accessions[latest.accession_id],
                tuple(names),
                tuple(earlier),
            )
        )
    return animals
