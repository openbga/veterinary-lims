"""Releasing a report version.

Who releases. A person with a staff role who holds the capability Can review and release results
(reports.permissions.require_releaser), decided on the acting account as this change holds it
(accounts.acting.holding: its roles and grants are held until the change commits, so a removal
waits for it).

Lock order, fitted after the one results.services and results.reviews document (the acting
account, the accession FOR UPDATE, then what belongs to it), never going back up:

1. the acting account (accounts.acting.holding), then the shared result hold lock;
2. the additional recipient organizations, sites and contacts FOR SHARE, in the order
   used by accession changes (reports.recipients). Compare this set again at step 3.
3. the accession and any earlier accessions named by the preview FOR UPDATE, together in
   ascending id order. Every writer of the accession's specimens (accessions.specimens),
   orders (accessions.orders), results, comments and reviews (results.services, results.reviews)
   and its cancellation (accessions.services) takes this row first, so none runs while a version
   is released, and the release reads every one of them as committed. Two releases of one
   accession take turns here, so its versions are numbered one after the other.
4. registered release effects (RELEASED), after the version and reported orders are saved. The
   export outbox holds the target list, then the code map keys in terminology's lock order.
The laboratory's profile, other organizations, sites, people's names and the
catalog's wording a version copies are read as committed: each is a copy of what that record said
when the version was released; their writers lock them before any accession, so locking them here
could wait in a cycle. Whatever the page showed is compared with the copy made under the lock (the
claim, below), so a version is never released with anything other than what the page showed.

What the page showed. The release page draws the copy a version would hold (reports.content.
read_accession, in one snapshot) and carries a claim of it: the copy's SHA-256 and how many
versions the accession had. An opt-in copy also binds the source versions, checksums and
accepting reviews of its earlier values. A separate digest binds its additional recipients
without ever putting an address in the report. Compare them all under lock. Any difference
(a review, a return, a cancelled order, a specimen decided or corrected, a name changed, another
release) refuses the release and saves nothing.

What may be released is said by one function, refusals(), which the release page, the release and
the accession's Reports panel all ask: a version of an accession that is not cancelled, with a
specimen, that reports something (a reviewed order, a cancelled order or a rejected specimen). The
first version, if preliminary, needs a reviewed order. Every version after the first, whatever the
kind of the latest, needs new laboratory work since the latest version (new_work): an order
reviewed that it does not report as reviewed, an order it reports as pending now cancelled, or a
specimen it lists as not decided decided now so that the accession meets the conditions of a final.
Changing details alone requires an amendment. Its kind is decided from the copy alone
(reports.content.kind_of), and the database checks the same against the accession's rows (migration
0002). A PDF that cannot be made refuses the release with a message; no number is taken.

The version holds the copy, the release's details and the PDF made from both (reports.pdf), with
their SHA-256 checksums, and a ReportedOrder for each order of the accession. Its number is the
accession's next (`26-000123-R2`), issued when the transaction commits: a refused or rolled-back
release takes none. Its audit event names the version, its kind, number, checksums, size and the
versions it replaces, never a person's name or contact details (the copy holds those; the audit
trail does not). In the same transaction the accession's status follows (accessions.orders.
follow_orders, the one status rule): Preliminary or Final, with its own audit event. The
outbox records report-ready notices here too, for a first attempt only after commit.

Arguments are typed at this boundary: the actor an account, the accession its whole-number id or
the record, and `shown` a ReleaseClaim.
"""

import hashlib
import json
import logging
from typing import NamedTuple

from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.days import laboratory_zone
from accessions.models import Accession, Status
from accessions.orders import follow_orders
from accessions.registry import Registry
from accessions.specimen_models import Decision
from accounts.acting import holding
from core.audit import record_event
from core.blank_text import is_blank
from core.preferences import WRITABLE_ISOLATION
from results.reviews import guard_results, on_hold

from . import case_records, earlier, notices, pdf, recipients
from .add_ons import FINAL_REQUIRED, new_add_ons
from .content import DECIDED, canonical, content_sha256, kind_of, person, read_accession
from .models import CODE_SEPARATOR, Kind, ReportedOrder, ReportedState, ReportVersion
from .permissions import require_releaser

logger = logging.getLogger(__name__)

# Later apps may record the effects of a release under the accession lock. They see
# the version and every ReportedOrder in the same transaction, including amendments.
RELEASED = Registry()

ISOLATION = (
    "Reports are released only at READ COMMITTED isolation: at a stricter level a reading under "
    "the accession's lock could come from before the lock."
)
ON_HOLD = "This report includes results on hold. Ask a laboratory supervisor before releasing it."
NO_ACCESSION = "This accession is not available."
CANCELLED = "This accession is cancelled: no report is released for it."
NO_SPECIMEN = "This accession has no specimen yet: there is nothing to report."
NOTHING_REVIEWED = (
    "No test of this accession is reviewed yet: a preliminary report is released once at least "
    "one is."
)
NOTHING_NEW = (
    "Nothing new to report since {code}: a next version is released once a test is reviewed or "
    "a case summary is signed, a pending order is cancelled, or a decision lets it be "
    "final. Ask a supervisor to open an amendment for other corrections to {code}. "
    "Only amended reports can correct released results."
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
NOTHING_TO_REPORT = (
    "This accession has nothing to report yet: a report is released once a test is reviewed, an "
    "order is cancelled or a specimen is rejected."
)
TOO_LARGE = (
    "The report's PDF would be larger than the laboratory keeps. Nothing was released; ask an "
    "administrator."
)
PDF_FAILED = (
    "The report's PDF could not be made from what it reports. Nothing was released and no number "
    "was taken; ask an administrator."
)


class ReleaseClaim(NamedTuple):
    """What a release page showed: the SHA-256 of the copy it drew and how many versions the
    accession had."""

    content_sha256: str
    versions: int
    recipients: str = ""  # No grant on a previously drawn page.
    earlier_accessions: tuple[int, ...] = ()  # No earlier values unless expressly previewed.


class Released(NamedTuple):
    version: ReportVersion
    replaced: list  # the codes of the versions it replaces
    skipped: list = []  # (label, why) of each additional recipient left without a copy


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
        or type(shown.recipients) is not str
        or type(shown.earlier_accessions) is not tuple
        or any(type(pk) is not int or not 0 < pk < 2**63 for pk in shown.earlier_accessions)
        or tuple(sorted(set(shown.earlier_accessions))) != shown.earlier_accessions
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


def new_work(reading, latest):
    """Whether the accession of `reading` has new laboratory work to report since `latest` (its
    latest version, with its pk and kind): (a) an order reviewed that `latest` does not report as
    reviewed; (b) an order `latest` reports as pending, now cancelled; or (c) `latest` is
    preliminary, a specimen it lists as not decided is decided now, and the accession meets the
    conditions of a final. An order placed after `latest` and pending, or placed after it and
    cancelled, is not new work; nor is any other change to what a version prints (references,
    names, addresses, dates, premises). A correction alone needs an amendment."""
    approved = case_records.approval_ids(reading.content)
    if approved and set(approved.values()) - set(
        ReportedOrder.objects.filter(version_id=latest.pk).values_list(
            "case_approval_id", flat=True
        )
    ):
        return True
    reported = dict(
        ReportedOrder.objects.filter(version_id=latest.pk).values_list("order_id", "state")
    )
    for order_id, state, _review in reading.orders:
        was = reported.get(order_id)
        if state == ReportedState.REVIEWED and was != ReportedState.REVIEWED:
            return True  # (a)
        if state == ReportedState.CANCELLED and was == ReportedState.PENDING:
            return True  # (b)
    if latest.kind != Kind.PRELIMINARY or reading.kind != Kind.FINAL:
        return False
    copied = ReportVersion.objects.filter(pk=latest.pk).values_list("content", flat=True).first()
    undecided = {
        specimen["code"]
        for specimen in json.loads(copied)["specimens"]
        if specimen["decision"] == Decision.PENDING
    }
    return any(
        specimen["code"] in undecided and specimen["decision"] in DECIDED
        for specimen in reading.content["specimens"]
    )  # (c)


def refusals(reading, versions, *, locked=False):
    """Why the accession of `reading` (reports.content.Reading) takes no release now, given its
    `versions` (each with its pk, code and kind, oldest first): a list of messages. The one rule of
    whether a version can be released: the release page, the release (under the accession's lock)
    and the accession's Reports panel all ask it, and the accession's status reads the same facts.

    - A cancelled accession, or one with no specimen, takes none.
    - A version reports something: a reviewed order, a cancelled order or a rejected specimen.
    - The first version: a preliminary one needs a reviewed order.
    - Every version after the first needs new laboratory work (new_work) or an amendment.
      An open amendment takes precedence and requires a new review of each reopened order.
    - A new add-on after a final version waits for the next final.
    - No reviewed result in the copy is on hold, even if already reported. Under the release
      locks, check the time now rather than at the start of the transaction.
    - The kind follows the roadmap's definition alone (reports.content.kind_of).
    - The laboratory's name and address are recorded."""
    found = []
    accession, content = reading.accession, reading.content
    states = [state for _order, state, _review in reading.orders]
    rejected = any(specimen["decision"] == "rejected" for specimen in content["specimens"])
    if accession.status == Status.CANCELLED:
        found.append(CANCELLED)
    latest = versions[-1] if versions else None
    if reading.kind is None:
        found.append(NO_SPECIMEN)
    elif amendment := content.get("amendment"):
        from .amendments import SUMMARY_WAITING, WAITING

        if not reading.amendment_ready or not latest or latest.code != amendment["base"]:
            if amendment["results"] or not amendment.get("case_summaries"):
                found.append(WAITING)
            if amendment.get("case_summaries"):
                found.append(SUMMARY_WAITING)
    elif not (ReportedState.REVIEWED in states or ReportedState.CANCELLED in states or rejected):
        found.append(NOTHING_TO_REPORT)
    elif latest is None:
        if reading.kind == Kind.PRELIMINARY and not reading.reviewed:
            found.append(NOTHING_REVIEWED)
    elif latest.kind == Kind.FINAL and reading.kind != Kind.FINAL and new_add_ons(latest):
        found.append(FINAL_REQUIRED.format(code=latest.code))
    elif not new_work(reading, latest):
        found.append(NOTHING_NEW.format(code=latest.code))
    reviewed = [pk for pk, state, _ in reading.orders if state == ReportedState.REVIEWED]
    if reviewed and on_hold(reviewed, locked=locked):
        found.append(ON_HOLD)
    laboratory = content["laboratory"]
    if is_blank(laboratory["name"]) or not laboratory["address"]:
        found.append(NO_LABORATORY)
    return found


def _versions(accession_id):
    """The versions of the accession with this id, oldest first (without their copy or PDF)."""
    return list(ReportVersion.objects.filter(accession_id=accession_id).order_by("number"))


@transaction.atomic
def release_report(*, actor, accession_id, shown):
    """Release the accession's next report version, preliminary while a test, specimen decision
    or identification is pending. It replaces every earlier version. Refused, with nothing saved,
    when the actor may not release, the accession takes no release now (refusals), or it reads
    otherwise than the page showed (`shown`). Returns Released."""
    _held(actor)  # who asks, before anything is locked
    accession_id = _key(accession_id)
    shown = _claim(shown)
    with holding(actor) as current, guard_results(ON_HOLD):
        current = _held(current)
        _require_read_committed()
        held = recipients.hold_parties(accession_id)
        # Never go back for a new source lock after taking the target. A changed set
        # of winning accessions requires a new preview, even when the text agrees.
        locked = {
            row.pk: row
            for row in Accession.objects.select_for_update()
            .filter(pk__in=(accession_id, *shown.earlier_accessions))
            .order_by("pk")
        }.get(accession_id)
        if locked is None:
            raise ValidationError(NO_ACCESSION)
        delivery = recipients.preview(accession_id)
        reading = read_accession(accession_id)
        versions = _versions(accession_id)
        errors = {}
        for message in refusals(reading, versions, locked=True):
            _add(errors, message)
        if delivery.ids != held or shown.recipients != delivery.digest:
            _add(errors, recipients.CHANGED)
        sources = {}
        if shown.earlier_accessions:
            if delivery.rows:
                _add(errors, earlier.RECIPIENTS)
            else:
                sources = earlier.attach(reading)
                if tuple(sorted(sources)) != shown.earlier_accessions:
                    _add(errors, earlier.CHANGED)
        digest = content_sha256(reading.content)
        if shown.versions != len(versions):
            _add(errors, RELEASED_SINCE)
        elif shown.content_sha256 != digest:
            _add(errors, earlier.CHANGED if shown.earlier_accessions else CHANGED)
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
        except Exception as exc:  # noqa: BLE001 - any layout failure is a refusal, never a 500
            # Only the kind of failure is logged: the copy holds names a log does not keep.
            logger.error("A report PDF could not be made: %s", type(exc).__name__)
            raise ValidationError(PDF_FAILED) from None
        content_text = canonical(reading.content)
        amendment_id = reading.content.get("amendment", {}).get("id")
        version = ReportVersion.objects.create(
            accession=locked,
            amendment_id=amendment_id,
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
        approvals = case_records.approval_ids(reading.content)
        ReportedOrder.objects.bulk_create(
            ReportedOrder(
                version=version,
                order_id=order_id,
                state=state,
                review_id=review_id,
                case_approval_id=approvals.get(order_id),
            )
            for order_id, state, review_id in reading.orders
        )
        counts = {
            state: sum(1 for _order, found, _review in reading.orders if found == state)
            for state in ReportedState.values
        }
        recipients.freeze(version, delivery)
        notice_count = notices.record(
            version,
            has_demonstration_specimen=reading.has_demonstration_specimen
            or any(
                line.get("demo") or any(source["demo"] for source in line.get("earlier", ()))
                for specimen in reading.content["specimens"]
                for test in specimen["tests"]
                for line in test.get("lines", ())
            ),
        )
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
                "report_ready": notice_count,
                **({"deliveries": len(delivery.copies)} if delivery.copies else {}),
                **({"skipped": [row.pk for row in delivery.skipped]} if delivery.skipped else {}),
                **({"earlier_versions": sorted(sources.values())} if sources else {}),
                **({"amendment": amendment_id} if amendment_id else {}),
            },
        )
        # The accession's status follows: Preliminary or Final (accessions.orders.follow_orders,
        # with reports.selectors.reported_status).
        follow_orders(locked, actor=current, cause=f"Report {code} released", released=True)
        for record in RELEASED.values():
            record(version)
        skipped = [(row.label, row.skipped_because) for row in delivery.skipped]
        return Released(version, replaced, skipped)


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()
