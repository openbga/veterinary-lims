"""Releasing a report version, and recording a download of one.

Who releases. A person with a staff role who holds the capability Can review and release results
(reports.permissions.require_releaser), decided on the acting account as this change holds it
(accounts.acting.holding: its roles and grants are held until the change commits, so a removal
waits for it).

Lock order, fitted after the one results.services and results.reviews document (the acting
account, the accession FOR UPDATE, then what belongs to it), never going back up:

1. the acting account (accounts.acting.holding);
2. the accession FOR UPDATE. Every writer of the accession's specimens (accessions.specimens),
   orders (accessions.orders), results, comments and reviews (results.services, results.reviews)
   and its cancellation (accessions.services) takes this row first, so none runs while a version
   is released, and the release reads every one of them as committed. Two releases of one
   accession take turns here, so its versions are numbered one after the other.
Nothing else is locked. The laboratory's profile, the organizations, sites, people's names and the
catalog's wording a version copies are read as committed: each is a copy of what that record said
when the version was released; their writers lock them before any accession, so locking them here
could wait in a cycle. Whatever the page showed is compared with the copy made under the lock (the
claim, below), so a version is never released with anything other than what the page showed.

What the page showed. The release page draws the copy a version would hold (reports.content.
read_accession, in one snapshot) and carries a claim of it: the copy's SHA-256 and how many
versions the accession had. Both are compared with the copy read under the lock; any difference
(a review, a return, a cancelled order, a specimen decided or corrected, a name changed, another
release) refuses the release and saves nothing.

What may be released. A version of an accession that is not cancelled, with at least one specimen;
a preliminary one only when at least one order is reviewed (it would report nothing otherwise);
never one whose copy reads exactly as the latest version's (nothing new since). A version may
follow a final one: a test ordered after the final version reopens the accession, and the next
version reports it (preliminary while it is pending, final once it is reviewed or cancelled),
replacing the final one. A reviewed result changes only through an amendment (a later item), so a
version after a final one never reports a changed value. Its kind is decided from the copy alone
(reports.content.kind_of), and the database checks the same against the accession's rows (migration
0002).

The version holds the copy, the release's details and the PDF made from both (reports.pdf), with
their SHA-256 checksums, and a ReportedOrder for each order of the accession. Its number is the
accession's next (`26-000123-R2`), issued when the transaction commits: a refused or rolled-back
release takes none. Its audit event names the version, its kind, number, checksums, size and the
versions it replaces, never a person's name or contact details (the copy holds those; the audit
trail does not). In the same transaction the accession's status follows (accessions.orders.
follow_orders, the one status rule): Preliminary or Final, with its own audit event.

Arguments are typed at this boundary: the actor an account, the accession its whole-number id or
the record, and `shown` a ReleaseClaim.
"""

import hashlib
from typing import NamedTuple

from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.days import laboratory_zone
from accessions.models import Accession, Status
from accessions.orders import follow_orders
from accounts.acting import holding
from core.audit import record_event
from core.blank_text import is_blank
from core.preferences import WRITABLE_ISOLATION

from . import pdf
from .content import canonical, content_sha256, kind_of, person, read_accession
from .models import CODE_SEPARATOR, Download, Kind, ReportedOrder, ReportedState, ReportVersion
from .permissions import require_reader, require_releaser

ISOLATION = (
    "Reports are released only at READ COMMITTED isolation: at a stricter level a reading under "
    "the accession's lock could come from before the lock."
)
NO_ACCESSION = "This accession is not available."
CANCELLED = "This accession is cancelled: no report is released for it."
NO_SPECIMEN = "This accession has no specimen yet: there is nothing to report."
NOTHING_REVIEWED = (
    "No test of this accession is reviewed yet: a preliminary report is released once at least "
    "one is."
)
NOTHING_NEW = (
    "Nothing changed since {code} was released: it reports the accession as it stands. A new "
    "version is released once something more is reviewed, cancelled or decided."
)
NO_LABORATORY = (
    "Record the laboratory's name and address in Setup, Laboratory profile: every report prints "
    "them. Nothing was released."
)
CHANGED = (
    "The accession changed since the page was shown: a test was reviewed or returned, an order "
    "cancelled, a specimen decided or corrected, or a detail the report prints changed. Check the "
    "report as it reads now and release it again; nothing was released."
)
RELEASED_SINCE = (
    "Another version of this report was released since the page was shown. Check the report as "
    "it reads now and release it again; nothing was released."
)
SHOWN_MISSING = "Reload the page: it did not say what it showed."
TOO_LARGE = (
    "The report's PDF would be larger than the laboratory keeps. Nothing was released; ask an "
    "administrator."
)


class ReleaseClaim(NamedTuple):
    """What a release page showed: the SHA-256 of the copy it drew and how many versions the
    accession had."""

    content_sha256: str
    versions: int


class Released(NamedTuple):
    version: ReportVersion
    replaced: list  # the codes of the versions it replaces


def _held(actor):
    if not isinstance(actor, get_user_model()):
        raise PermissionDenied("Your role does not permit this action.")
    require_releaser(actor)
    return actor


def _key(value):
    if isinstance(value, Accession):
        value = value.pk
    if type(value) is not int:
        raise ValidationError({"accession": "Choose a record from the list."})
    return value


def _claim(shown):
    if (
        not isinstance(shown, ReleaseClaim)
        or type(shown.content_sha256) is not str
        or type(shown.versions) is not int
    ):
        raise ValidationError(SHOWN_MISSING)
    return shown


def _require_read_committed():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


def _add(errors, message):
    errors.setdefault(NON_FIELD_ERRORS, [])
    if message not in errors[NON_FIELD_ERRORS]:
        errors[NON_FIELD_ERRORS].append(message)


def refusals(reading, versions):
    """Why the accession of `reading` (reports.content.Reading) takes no release now, given its
    `versions` (each with its code, kind and content_sha256, oldest first): a list of messages,
    decided the same way under the service's lock and in a page's reading."""
    found = []
    accession, content = reading.accession, reading.content
    if accession.status == Status.CANCELLED:
        found.append(CANCELLED)
    if reading.kind is None:
        found.append(NO_SPECIMEN)
    elif reading.kind == Kind.PRELIMINARY and not reading.reviewed:
        found.append(NOTHING_REVIEWED)
    if versions and versions[-1].content_sha256 == content_sha256(content):
        found.append(NOTHING_NEW.format(code=versions[-1].code))
    laboratory = content["laboratory"]
    if is_blank(laboratory["name"]) or not laboratory["address"]:
        found.append(NO_LABORATORY)
    return found


def _versions(accession_id):
    """The versions of the accession with this id, oldest first (without their copy or PDF)."""
    return list(ReportVersion.objects.filter(accession_id=accession_id).order_by("number"))


@transaction.atomic
def release_report(*, actor, accession_id, shown):
    """Release the accession's next report version: preliminary while a test ordered is not
    reviewed or a specimen not decided, final once every order is reviewed or cancelled and
    every specimen decided. It replaces every earlier version. Refused, with nothing saved, when
    the actor may not release, the accession takes no release now (refusals), or it reads
    otherwise than the page showed (`shown`). Returns Released."""
    _held(actor)  # who asks, before anything is locked
    accession_id = _key(accession_id)
    shown = _claim(shown)
    with holding(actor) as current:
        current = _held(current)
        _require_read_committed()
        locked = Accession.objects.select_for_update().filter(pk=accession_id).first()  # step 2
        if locked is None:
            raise ValidationError(NO_ACCESSION)
        reading = read_accession(accession_id)
        versions = _versions(accession_id)
        errors = {}
        for message in refusals(reading, versions):
            _add(errors, message)
        digest = content_sha256(reading.content)
        if shown.versions != len(versions):
            _add(errors, RELEASED_SINCE)
        elif shown.content_sha256 != digest:
            _add(errors, CHANGED)
        if errors:
            raise ValidationError(errors)

        kind = kind_of(reading.content)
        number = len(versions) + 1
        code = f"{locked.number}{CODE_SEPARATOR}{number}"
        now = timezone.now()
        replaced = [version.code for version in versions]
        release = {
            "code": code,
            "number": number,
            "kind": kind,
            "released_at": now.astimezone(laboratory_zone()).isoformat(),
            "released_by": person(current),
            "replaces": replaced,
            "replaced_kinds": [version.kind for version in versions],
        }
        try:
            document = pdf.render(reading.content, release)
        except pdf.ReportTooLarge:
            raise ValidationError(TOO_LARGE) from None
        content_text = canonical(reading.content)
        version = ReportVersion.objects.create(
            accession=locked,
            number=number,
            code=code,
            kind=kind,
            released_at=now,
            released_by=current,
            content=content_text,
            content_sha256=digest,
            release=canonical(release),
            pdf=document,
            pdf_sha256=_sha256_bytes(document),
            pdf_size=len(document),
            orders_count=len(reading.orders),
        )
        ReportedOrder.objects.bulk_create(
            ReportedOrder(version=version, order_id=order_id, state=state, review_id=review_id)
            for order_id, state, review_id in reading.orders
        )
        counts = {
            state: sum(1 for _order, found, _review in reading.orders if found == state)
            for state in ReportedState.values
        }
        record_event(
            actor=current,
            action="reportversion.released",
            obj=version,
            after={
                "code": code,
                "accession": locked.number,
                "number": number,
                "kind": kind,
                "released_at": now.isoformat(),
                "replaces": replaced,
                "content_sha256": digest,
                "pdf_sha256": version.pdf_sha256,
                "pdf_size": version.pdf_size,
                "orders": counts,
            },
        )
        # The accession's status follows: Preliminary or Final (accessions.orders.follow_orders,
        # with reports.selectors.reported_status).
        follow_orders(locked, actor=current, cause=f"Report {code} released", released=True)
        return Released(version, replaced)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


@transaction.atomic
def record_download(*, actor, version_id):
    """Record that `actor` (an account with a staff role) downloads the version with this id;
    returns the Download. The PDF itself is read by the caller (reports.selectors.version_file)."""
    require_reader(actor)
    if isinstance(version_id, ReportVersion):
        version_id = version_id.pk
    if type(version_id) is not int:
        raise ValidationError({"version": "Choose a record from the list."})
    version = ReportVersion.objects.filter(pk=version_id).only("pk").first()
    if version is None:
        raise ValidationError("This report version is not available.")
    return Download.objects.create(version=version, account=actor, downloaded_at=timezone.now())
