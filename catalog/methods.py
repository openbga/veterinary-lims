"""The method register's changes, and the question an order asks of it.

Who does what:

- Supervisors (the catalog's keepers; the admin role does their work too) record a test's
  methods, change one while it is in development, record and withdraw its evidence, correct an
  approved one with a reason, and retire one with a reason.
- A supervisor or a pathologist approves a method in development (APPROVER_ROLES), provided they
  are not one of its authors: whoever recorded it, changed it while it was in development, or
  recorded or withdrew any of its evidence (`authors`). The laboratory's day and the account are
  recorded. A method is approved only with at least one evidence record that is not withdrawn.
  Approving a test's new method retires the method approved before, in the same transaction, and
  writes the test's next revision naming the new one (catalog.revisions.freeze).
- Retiring keeps everything: the method, its evidence and files, and the revisions that name it.
  A test whose approved method is retired has none until another is approved.

Approval records the laboratory's own decision that the method may be used for the test. It does
not make the laboratory accredited, compliant or validated, and nothing here says so.

Ordering (`orderable`): a test may be ordered on a day when its approved method was approved on
or before that day; a test with no approved method is refused, saying why (in development,
retired, or none recorded). Tests that predate the register require approval too.
No migration grants approval, and a reason for ordering outside the catalog cannot replace it.

Lock order: the catalog's one order (catalog.lab_tests; docs/architecture.md), with the register's
steps after the test and before its components:

1. the acting account;
2. the test, FOR UPDATE for a change (FOR SHARE for the ordering question);
2a. that test's methods, ascending id (FOR UPDATE for a change, FOR SHARE for the ordering
    question);
2b. that method's evidence records, ascending id, FOR UPDATE (withdrawing one);
3.-4. components and intervals: never taken here;
5. the reference records the test's next revision freezes, FOR SHARE (approval only, through
   catalog.revisions.References).

Every change to a method, its evidence or its status holds its test FOR UPDATE first, so the
question "which method of this test is approved" changes only under the test's lock: a change to a
component, which freezes a revision under the same lock, reads it without locking a method.
Every change decides from rows read under these locks, never from the caller's objects, and is
refused at an isolation stricter than READ COMMITTED (core.preferences' rule).
"""

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accounts.acting import hold_actor
from accounts.roles import has_role, require_role
from attachments.services import attach
from core.audit import record_event
from core.models import AuditEvent
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from . import method_files
from .intervals import today
from .method_models import (
    EvidenceKind,
    Method,
    MethodCorrection,
    MethodEvidence,
    MethodStatus,
    is_blank,
    stripped,
)
from .models import Test, TestRevision
from .permissions import require_catalog_keeper
from .revisions import References, freeze
from .services import NO_CHANGE

# Who approves a method (the admin role does a supervisor's work, so it approves too).
APPROVER_ROLES = ("supervisor", "pathologist")
METHOD_FIELDS = ("name", "procedure_ref", "summary")
# The fields catalog.methods.answer decides from (and the test page shows beside its answer).
DECISION_FIELDS = ("pk", "test_id", "version", "name", "status", "approved_on", "retired_on")

METHOD_CHANGED = "This method changed. Reload and review the current record."
DEVELOPMENT_ONLY = (
    "Only a method in development can be changed. Correct an approved method with a reason."
)
NOT_APPROVED = "Only an approved method can be corrected."
RETIRED_KEPT = "This method is retired and is kept as it was."
ALREADY_DEVELOPING = (
    "Method {version} of this test is in development. Approve or retire it before recording "
    "another."
)
NEEDS_EVIDENCE = (
    "Record at least one piece of evidence that the method is fit for its intended use before "
    "approving it."
)
NOT_INDEPENDENT = (
    "You recorded or changed this method or its evidence: another supervisor or pathologist "
    "approves it."
)
APPROVAL_TEST_CHANGED = (
    "The test changed while this page was open. Review its current details before approving."
)
APPROVED_ELSEWHERE = (
    "The test's approved method changed while this page was open. Reload and review it."
)
FIRST_RECORDED = (
    "A method was recorded while this page was open. Review it before recording another. "
    "Your typing is kept."
)
SOURCE_CHANGED = (
    "Method {version} of this test, which this form was filled in from, changed while you were "
    "typing. Review what it says now; your typing is kept."
)
EVIDENCE_WITHDRAWN = "This evidence record was already withdrawn."
EVIDENCE_FUTURE = "A report cannot be completed in the future."
REPLACED_REASON = "Replaced by method {version}, approved on {day}."


# Reading, holding and checking -------------------------------------------------------------------


class _Unset:
    def __repr__(self):
        return "UNSET"


UNSET = _Unset()


def _reason(reason, *, required=True):
    reason = stripped(reason)
    if required and not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _require_read_committed():
    """Refuse at an isolation stricter than READ COMMITTED: the decisions here read under row
    locks, which show a writer what the previous holder committed only at READ COMMITTED."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        level = cursor.fetchone()[0]
    if level not in WRITABLE_ISOLATION:
        raise ValidationError(
            f"The method register is changed only at READ COMMITTED isolation, not {level.upper()}."
        )


def _moment():
    """The instant of an act and the laboratory's day of that same instant (one reading of the
    clock), so an approval or retirement just before midnight is not dated the next day."""
    now = timezone.now()
    return now, now.astimezone(ZoneInfo(settings.TIME_ZONE)).date()


def _held_actor(actor, *roles):
    """The acting account held until the transaction ends (step 1), its role checked before and
    again on the reading under lock: a role taken away while the change waited refuses it."""
    require_role(actor, *roles)
    current = hold_actor(actor)
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require_role(current, *roles)
    return current


def _keeper(actor):
    require_catalog_keeper(actor)
    return _held_actor(actor, "supervisor")


def _id(value, model):
    """The primary key of `value`: an instance of `model` or an integer id (never a bool or text,
    which a caller must turn into an id first, through core.ids or a form field)."""
    if isinstance(value, model):
        value = value.pk
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"Pass a {model.__name__} or its integer id.")
    return value


def _revision(value):
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("expected_revision is the integer revision the form showed.")
    return value


def _held_test(test_id, *, share=False):
    """Step 2: the test, read under its lock (FOR UPDATE, or FOR SHARE for the ordering
    question)."""
    if share:
        share_lock(Test, [test_id])
        return Test.objects.get(pk=test_id)
    return Test.objects.select_for_update().get(pk=test_id)


def _held_methods(test_id, *, share=False):
    """Step 2a: every method of the test, ascending id, read under their locks. The caller holds
    the test, so no method of it is recorded meanwhile (recording one holds the test FOR
    UPDATE)."""
    query = Method.objects.filter(test_id=test_id).order_by("pk")
    if share:
        share_lock(Method, query.values_list("pk", flat=True))
        # Only what the ordering decision reads: an imported row may hold an instant Python has
        # no value for ('-infinity'), which must not keep the question from being answered.
        return list(query.only(*DECISION_FIELDS))
    return list(query.select_for_update())


def _held_method(method_id, expected_revision=None):
    """Steps 2 and 2a for a change to one method: its test (whose id never changes, so this first
    reading names the right one), then the test's methods. Returns (test, method, methods) as read
    under the locks."""
    test_id = Method.objects.filter(pk=method_id).values_list("test_id", flat=True).get()
    test = _held_test(test_id)
    methods = _held_methods(test_id)
    method = next(item for item in methods if item.pk == method_id)
    if expected_revision is not None and method.revision != expected_revision:
        raise ValidationError(METHOD_CHANGED)
    return test, method, methods


def _state(method):
    """What the audit records of a method: its own fields, ids for accounts, full-precision
    instants. A method holds no person's name or contact details."""
    instant = lambda value: value.isoformat() if value else None  # noqa: E731
    day = lambda value: value.isoformat() if value else None  # noqa: E731
    return {
        "test": method.test_id,
        "version": method.version,
        "name": method.name,
        "procedure_ref": method.procedure_ref,
        "summary": method.summary,
        "status": method.status,
        "is_demo": method.is_demo,
        "approved_on": day(method.approved_on),
        "approved_at": instant(method.approved_at),
        "approved_by": method.approved_by_id,
        "retired_on": day(method.retired_on),
        "retired_at": instant(method.retired_at),
        "retired_by": method.retired_by_id,
        "retired_reason": method.retired_reason,
        "revision": method.revision,
    }


def _evidence_state(evidence):
    return {
        "method": evidence.method_id,
        "kind": evidence.kind,
        "title": evidence.title,
        "report_ref": evidence.report_ref,
        "completed_on": evidence.completed_on.isoformat(),
        "statement": evidence.statement,
        "recorded_at": evidence.recorded_at.isoformat(),
        "withdrawn": evidence.withdrawn_at is not None,
        "withdrawn_at": evidence.withdrawn_at.isoformat() if evidence.withdrawn_at else None,
    }


def _clean_fields(data):
    """The method's text fields as stored, refusing unknown names, text that is not text and blank
    required fields."""
    unknown = set(data) - set(METHOD_FIELDS)
    if unknown:
        raise TypeError(f"Unknown method fields: {', '.join(sorted(unknown))}.")
    cleaned, errors = {}, {}
    for name, value in data.items():
        if value is not None and not isinstance(value, str):
            raise TypeError(f"{name} is text.")
        cleaned[name] = stripped(value)
    for name, message in (
        ("name", "Give the method's name."),
        ("procedure_ref", "Name the procedure document that describes the method."),
    ):
        if name in cleaned and is_blank(cleaned[name]):
            errors[name] = message
    if errors:
        raise ValidationError(errors)
    return cleaned


def _full_clean(obj):
    """The model's own field checks (lengths, choices); the constraints are the database's."""
    obj.full_clean(validate_constraints=False, validate_unique=False)


def _save(obj, update_fields=None):
    """Save `obj` in a savepoint. A refusal of the database's rules (migration 0022: a date more
    than a day from its UTC date, a status moving back) or of a unique rule (two approved methods
    of one test) is turned into a ValidationError carrying the database's own sentence, never a
    server error (the service is the exact rule and answers every database refusal)."""
    try:
        with transaction.atomic():
            obj.save(update_fields=update_fields)
    except IntegrityError as error:
        diag = getattr(error.__cause__, "diag", None)
        message = getattr(diag, "message_primary", None) or METHOD_CHANGED
        raise ValidationError(message) from error


def authors(method):
    """The method's authors, who may not approve it: whoever recorded it, changed it while it was
    in development, recorded or withdrew any of its evidence, or corrected it once approved (a
    corrected method is approved already; a corrector is still one of those who wrote what it
    says). Read under the method's lock, which every one of those changes takes."""
    changed = AuditEvent.objects.filter(
        object_type=Method._meta.label_lower,
        object_id=str(method.pk),
        action="method.updated",
    ).values_list("actor_id", flat=True)
    evidence = MethodEvidence.objects.filter(method_id=method.pk)
    recorded = evidence.values_list("recorded_by_id", flat=True)
    withdrawn = evidence.exclude(withdrawn_by=None).values_list("withdrawn_by_id", flat=True)
    corrected = MethodCorrection.objects.filter(method_id=method.pk).values_list(
        "corrected_by_id", flat=True
    )
    return {method.created_by_id, *changed, *recorded, *withdrawn, *corrected}


def may_approve(user, method):
    """For the pages: whether `user` holds an approver's role and is not one of the method's
    authors. approve_method decides again under lock."""
    return (
        method.status == MethodStatus.DEVELOPMENT
        and has_role(user, *APPROVER_ROLES)
        and user.pk not in authors(method)
    )


def current_evidence(method):
    return MethodEvidence.objects.filter(method_id=method.pk, withdrawn_at__isnull=True)


# Recording and changing a method ------------------------------------------------------------------


@transaction.atomic
def record_method(
    *,
    actor,
    test_id,
    name,
    procedure_ref,
    summary="",
    reason="",
    is_demo=False,
    copied_from=UNSET,
):
    """Record a method for a test, in development, numbered after the test's others. Refused while
    another method of the test is in development. The form passes `copied_from` as either
    (method id, revision) for a prefilled form or None for an empty register. Both expectations
    are checked under the test lock. A caller without a form omits the argument."""
    test_id = _id(test_id, Test)
    if not isinstance(is_demo, bool):
        raise TypeError("is_demo is a boolean.")
    if copied_from is not UNSET and copied_from is not None:
        if not isinstance(copied_from, tuple) or len(copied_from) != 2:
            raise TypeError("copied_from is (method id, revision).")
        copied_from = (_id(copied_from[0], Method), _revision(copied_from[1]))
    require_catalog_keeper(actor)  # who asks, before anything typed is judged
    fields = _clean_fields({"name": name, "procedure_ref": procedure_ref, "summary": summary})
    reason = _reason(reason, required=False)
    _require_read_committed()
    actor = _keeper(actor)  # step 1
    test = _held_test(test_id)  # step 2
    methods = _held_methods(test.pk)  # step 2a
    for other in methods:
        if other.status == MethodStatus.DEVELOPMENT:
            raise ValidationError(ALREADY_DEVELOPING.format(version=other.version))
    if copied_from is None and methods:
        raise ValidationError(FIRST_RECORDED)
    if copied_from is not UNSET and copied_from is not None:
        source_id, source_revision = copied_from
        source = next((other for other in methods if other.pk == source_id), None)
        newest = max(methods, key=lambda other: other.version, default=None)
        # The form was filled in from the test's newest method: it must still be that one, at the
        # revision shown; another method recorded since is a change too.
        if source is None or source.revision != source_revision or newest is not source:
            raise ValidationError(
                SOURCE_CHANGED.format(version=source.version if source else "it was copied from")
            )
    method = Method(
        test=test,
        version=max((other.version for other in methods), default=0) + 1,
        created_by=actor,
        created_at=timezone.now(),
        is_demo=is_demo,
        **fields,
    )
    _full_clean(method)
    _save(method)
    record_event(
        actor=actor, action="method.recorded", obj=method, after=_state(method), reason=reason
    )
    return method


@transaction.atomic
def update_method(*, actor, method_id, expected_revision, reason, **data):
    """Change a method's name, procedure document or summary while it is in development."""
    method_id, expected_revision = _id(method_id, Method), _revision(expected_revision)
    require_catalog_keeper(actor)
    reason = _reason(reason)
    fields = _clean_fields(data)
    _require_read_committed()
    actor = _keeper(actor)
    _test, method, _methods = _held_method(method_id, expected_revision)
    if method.status != MethodStatus.DEVELOPMENT:
        raise ValidationError(RETIRED_KEPT if method.is_retired else DEVELOPMENT_ONLY)
    before = _state(method)
    if all(getattr(method, name) == value for name, value in fields.items()):
        raise ValidationError(NO_CHANGE)
    for name, value in fields.items():
        setattr(method, name, value)
    method.revision += 1
    _full_clean(method)
    _save(method)
    record_event(
        actor=actor,
        action="method.updated",
        obj=method,
        before=before,
        after=_state(method),
        reason=reason,
    )
    return method


@transaction.atomic
def correct_method(*, actor, method_id, expected_revision, reason, **data):
    """Correct an approved method's name, procedure document or summary, with a reason. The values
    before and after are kept (MethodCorrection) and the approval stays as it was. A change to how
    the test is performed is a new method, not a correction."""
    method_id, expected_revision = _id(method_id, Method), _revision(expected_revision)
    require_catalog_keeper(actor)
    reason = _reason(reason)
    fields = _clean_fields(data)
    _require_read_committed()
    actor = _keeper(actor)
    _test, method, _methods = _held_method(method_id, expected_revision)
    if method.status != MethodStatus.APPROVED:
        raise ValidationError(RETIRED_KEPT if method.is_retired else NOT_APPROVED)
    changed = {name: value for name, value in fields.items() if getattr(method, name) != value}
    if not changed:
        raise ValidationError(NO_CHANGE)
    before = _state(method)
    correction = MethodCorrection(
        method=method,
        revision=method.revision + 1,
        before={name: getattr(method, name) for name in changed},
        after=changed,
        reason=reason,
        corrected_by=actor,
    )
    _full_clean(correction)
    _save(correction)
    for name, value in changed.items():
        setattr(method, name, value)
    method.revision += 1
    _full_clean(method)
    _save(method)
    record_event(
        actor=actor,
        action="method.corrected",
        obj=method,
        before=before,
        after={**_state(method), "correction": correction.pk},
        reason=reason,
    )
    return method


# Evidence ----------------------------------------------------------------------------------------


@transaction.atomic
def record_evidence(
    *,
    actor,
    method_id,
    expected_revision,
    kind,
    title,
    report_ref,
    completed_on,
    statement,
    files=(),
    reason="",
):
    """Record a piece of evidence for a method that is not retired, with its files (from
    attachments.inspection, stored by the attachments app in this transaction). Evidence added to
    an approved method (a verification repeated, say) is kept with it; the approval stays."""
    method_id, expected_revision = _id(method_id, Method), _revision(expected_revision)
    files = list(files or ())  # read once
    require_catalog_keeper(actor)  # who asks, before anything typed is judged
    if kind not in EvidenceKind.values:
        raise ValidationError({"kind": "Choose what the evidence is."})
    if not isinstance(completed_on, date) or isinstance(completed_on, datetime):
        raise TypeError("completed_on is a date.")
    texts = {}
    for name, value in (("title", title), ("report_ref", report_ref), ("statement", statement)):
        if value is not None and not isinstance(value, str):
            raise TypeError(f"{name} is text.")
        texts[name] = stripped(value)
    errors = {
        name: message
        for name, message in (
            ("title", "Give the evidence a title."),
            ("report_ref", "Name the report and where it is kept."),
            ("statement", "Say what the evidence shows about the method."),
        )
        if is_blank(texts[name])
    }
    if completed_on > today():
        errors["completed_on"] = EVIDENCE_FUTURE
    if errors:
        raise ValidationError(errors)
    reason = _reason(reason, required=False)
    _require_read_committed()
    actor = _keeper(actor)
    _test, method, _methods = _held_method(method_id, expected_revision)
    if method.is_retired:
        raise ValidationError(RETIRED_KEPT)
    evidence = MethodEvidence(
        method=method,
        kind=kind,
        completed_on=completed_on,
        recorded_by=actor,
        recorded_at=timezone.now(),
        **texts,
    )
    _full_clean(evidence)
    _save(evidence)
    method.revision += 1
    _save(method, update_fields=["revision"])
    record_event(
        actor=actor,
        action="methodevidence.recorded",
        obj=evidence,
        after={**_evidence_state(evidence), "method_revision": method.revision},
        reason=reason,
    )
    with method_files.recording(evidence):
        attach(actor=actor, owner=evidence, files=files)
    return evidence


@transaction.atomic
def withdraw_evidence(*, actor, evidence_id, expected_revision, reason):
    """Withdraw an evidence record of a method in development, with a reason. It stays listed,
    marked withdrawn, with its files. `expected_revision` is the method's revision the page
    showed."""
    evidence_id, expected_revision = _id(evidence_id, MethodEvidence), _revision(expected_revision)
    require_catalog_keeper(actor)
    reason = _reason(reason)
    _require_read_committed()
    actor = _keeper(actor)
    method_id = (
        MethodEvidence.objects.filter(pk=evidence_id).values_list("method_id", flat=True).get()
    )
    _test, method, _methods = _held_method(method_id, expected_revision)
    evidence = MethodEvidence.objects.select_for_update().get(pk=evidence_id)  # step 2b
    if method.status != MethodStatus.DEVELOPMENT:
        raise ValidationError(
            RETIRED_KEPT
            if method.is_retired
            else "The evidence of an approved method is kept as it was approved."
        )
    if evidence.withdrawn_at is not None:
        raise ValidationError(EVIDENCE_WITHDRAWN)
    before = _evidence_state(evidence)
    evidence.withdrawn_at = timezone.now()
    evidence.withdrawn_by = actor
    evidence.withdrawal_reason = reason
    _save(evidence, update_fields=["withdrawn_at", "withdrawn_by", "withdrawal_reason"])
    method.revision += 1
    _save(method, update_fields=["revision"])
    record_event(
        actor=actor,
        action="methodevidence.withdrawn",
        obj=evidence,
        before=before,
        after={**_evidence_state(evidence), "method_revision": method.revision},
        reason=reason,
    )
    return evidence


# Approval and retirement -------------------------------------------------------------------------


def _retire(method, *, actor, reason, now, day):
    before = _state(method)
    method.status = MethodStatus.RETIRED
    method.retired_on = day
    method.retired_at = now
    method.retired_by = actor
    method.retired_reason = reason
    method.revision += 1
    _full_clean(method)
    _save(method)
    record_event(
        actor=actor,
        action="method.retired",
        obj=method,
        before=before,
        after=_state(method),
        reason=reason,
    )


@transaction.atomic
def approve_method(
    *,
    actor,
    method_id,
    expected_revision,
    replaces_shown=UNSET,
    replaces_revision=None,
    test_revision_shown=UNSET,
    frozen_revision_shown=UNSET,
    note="",
):
    """Approve a method in development, as a supervisor or pathologist who is not one of its
    authors, on the laboratory's day. `replaces_shown` is the id of the test's approved method the
    page showed (None when it showed none): it is compared under lock, and the save is refused if
    it differs. The approval form supplies the test record's revision and the frozen revision
    number displayed, so a change to the test or its components requires another review.
    Approval retires the prior method and the test's next revision names the new one. Returns
    the approved method with the new revision in `revision_made`."""
    method_id, expected_revision = _id(method_id, Method), _revision(expected_revision)
    if replaces_shown is UNSET:
        raise TypeError("Pass replaces_shown: the approved method the page showed, or None.")
    if replaces_shown is not None:
        replaces_shown = _id(replaces_shown, Method)
    if replaces_revision is not None:
        replaces_revision = _revision(replaces_revision)
    if test_revision_shown is not UNSET:
        test_revision_shown = _revision(test_revision_shown)
    if frozen_revision_shown is not UNSET:
        frozen_revision_shown = _revision(frozen_revision_shown)
    if not isinstance(note, str):  # optional: leave it out; None is not a note either
        raise TypeError("note is text.")
    note = _reason(note, required=False)
    require_role(actor, *APPROVER_ROLES)
    _require_read_committed()
    actor = _held_actor(actor, *APPROVER_ROLES)  # step 1
    test, method, methods = _held_method(method_id, expected_revision)  # steps 2, 2a
    # A component edit can write a test revision without changing the test record's revision.
    if (test_revision_shown is not UNSET and test.revision != test_revision_shown) or (
        frozen_revision_shown is not UNSET and test.current_revision_number != frozen_revision_shown
    ):
        raise ValidationError(APPROVAL_TEST_CHANGED)
    if method.status != MethodStatus.DEVELOPMENT:
        raise ValidationError(
            RETIRED_KEPT if method.is_retired else "This method is approved already."
        )
    if actor.pk in authors(method):
        raise PermissionDenied(NOT_INDEPENDENT)
    if not current_evidence(method).exists():
        raise ValidationError(NEEDS_EVIDENCE)
    previous = next((item for item in methods if item.status == MethodStatus.APPROVED), None)
    if (previous.pk if previous else None) != replaces_shown:
        raise ValidationError(APPROVED_ELSEWHERE)
    if previous is not None and replaces_revision is not None:
        if previous.revision != replaces_revision:  # what the page showed of it changed since
            raise ValidationError(APPROVED_ELSEWHERE)
    now, day = _moment()
    if previous is not None:
        _retire(
            previous,
            actor=actor,
            reason=REPLACED_REASON.format(version=method.version, day=day.isoformat()),
            now=now,
            day=day,
        )
    before = _state(method)
    method.status = MethodStatus.APPROVED
    method.approved_on = day
    method.approved_at = now
    method.approved_by = actor
    method.revision += 1
    _full_clean(method)
    _save(method)
    revision = freeze(
        test, actor=actor, reason=note or f"Method {method.version} approved", held=References()
    )
    method.revision_made = revision
    record_event(
        actor=actor,
        action="method.approved",
        obj=method,
        before=before,
        after={
            **_state(method),
            "replaces": previous.pk if previous else None,
            "test_revision": revision.number if revision else None,
        },
        reason=note,
    )
    return method


@transaction.atomic
def retire_method(*, actor, method_id, expected_revision, reason):
    """Retire a method in development or approved, with a reason, on the laboratory's day. Nothing
    is deleted; a test whose approved method is retired cannot be ordered until another method is
    approved."""
    method_id, expected_revision = _id(method_id, Method), _revision(expected_revision)
    require_catalog_keeper(actor)
    reason = _reason(reason)
    _require_read_committed()
    actor = _keeper(actor)
    _test, method, _methods = _held_method(method_id, expected_revision)
    if method.is_retired:
        raise ValidationError(RETIRED_KEPT)
    now, day = _moment()
    _retire(method, actor=actor, reason=reason, now=now, day=day)
    return method


# The ordering question ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Orderability:
    """The answer to "may this test be ordered on this day": `allowed`, and when refused `reason`,
    a sentence for the person ordering. `method` is the method an order made now would be produced
    under (None for none); `revision` the test revision it would be made against."""

    allowed: bool
    reason: str
    method: Method | None
    revision_id: int | None


NO_METHOD = (
    "{test} has no approved method: none has been recorded. A supervisor records its method and "
    "another supervisor or a pathologist approves it before it can be ordered."
)
IN_DEVELOPMENT = (
    "{test} has no approved method: method {version} is in development and not approved yet."
)
RETIRED = "{test} has no approved method: method {version} was retired on {day}."
NOT_YET = (
    "{test}'s method {version} is approved from {day}; it cannot be ordered for an earlier day."
)


NO_TEST = "The catalog has no test {test}: there is nothing to order."
REVISION_ELSEWHERE = (
    "{test}'s current revision does not name its approved method {version}. A supervisor must "
    "review the test and correct its details to write a new revision before ordering."
)


def answer(test, methods, revision_method_id, day):
    """The ordering decision from readings the caller has made: `test`, all its `methods`, the
    method its current revision names (an id or None) and the `day`. orderable() calls it with
    the readings it holds under lock; a page calls it with the readings it drew, so the page says
    what an order would be told. Never raises for a state the data can be in."""
    name, revision_id = test.name, test.current_revision_id
    approved = next((item for item in methods if item.status == MethodStatus.APPROVED), None)
    if approved is None:
        if not methods:
            return Orderability(False, NO_METHOD.format(test=name), None, revision_id)
        newest = max(methods, key=lambda item: item.version)
        if newest.status == MethodStatus.DEVELOPMENT:
            message = IN_DEVELOPMENT.format(test=name, version=newest.version)
        else:
            message = RETIRED.format(
                test=name, version=newest.version, day=newest.retired_on.isoformat()
            )
        return Orderability(False, message, None, revision_id)
    if approved.approved_on > day:
        return Orderability(
            False,
            NOT_YET.format(
                test=name, version=approved.version, day=approved.approved_on.isoformat()
            ),
            approved,
            revision_id,
        )
    if revision_method_id != approved.pk:
        return Orderability(
            False,
            REVISION_ELSEWHERE.format(test=name, version=approved.version),
            approved,
            revision_id,
        )
    return Orderability(True, "", approved, revision_id)


def method_refusals(tests, *, for_order=False):
    """Reasons to refuse tests in the order form's snapshot or in a locked order transaction.
    For an order, the caller holds every test FOR SHARE and has rechecked the current revisions.
    A writer needs the corresponding test FOR UPDATE before touching its methods. Hold the
    methods in ascending id across the whole selection and take one laboratory date after
    the last wait. A form reads these same facts once without holding locks."""
    tests = list(tests)
    by_test = {test.pk: [] for test in tests}
    query = Method.objects.filter(test_id__in=by_test).order_by("pk")
    if for_order:
        share_lock(Method, query.values_list("pk", flat=True))
    for method in query.only(*DECISION_FIELDS):
        by_test[method.test_id].append(method)
    day = today()
    reasons = {}
    for test in tests:
        revision = test.current_revision
        decision = answer(test, by_test[test.pk], revision.method_id if revision else None, day)
        if not decision.allowed:
            reasons[test.pk] = decision.reason
    return reasons


def orderable(test, *, day=None):
    """May `test` (a Test or its integer id) be ordered on `day` (a date; when None, the
    laboratory's day at the moment the decision is made, after the locks are held), and if not,
    why. Call it inside the transaction that makes the order, at READ COMMITTED: it holds the test
    FOR SHARE (step 2 of the catalog's lock order) and the test's methods FOR SHARE (step 2a)
    until that transaction ends, so the method cannot be retired or replaced between the answer
    and the order, and decides from those readings (`answer`). A caller asking about several tests
    holds them first, FOR SHARE in ascending id, then asks about each.

    The answer comes from the method's status only: whether the test is active and offered for the
    subject is the ordering service's own question. Allowed when the test's approved method was
    approved on or before the day and is the one its current revision names. Refused, with the
    reason, when the test has no approved method (its newest is in development or retired, or it
    has none), the method was approved after the day, or the current revision names another
    method. It returns an Orderability for every state the data can be in."""
    test_id = _id(test, Test)
    if day is not None and (not isinstance(day, date) or isinstance(day, datetime)):
        raise TypeError("day is a date.")
    if not connection.in_atomic_block:
        raise RuntimeError("Ask whether a test may be ordered inside the order's transaction.")
    _require_read_committed()
    try:
        held = _held_test(test_id, share=True)  # step 2
    except Test.DoesNotExist:
        return Orderability(False, NO_TEST.format(test=test_id), None, None)
    methods = _held_methods(test_id, share=True)  # step 2a
    revision_method = (
        TestRevision.objects.filter(pk=held.current_revision_id)
        .values_list("method_id", flat=True)
        .first()
        if held.current_revision_id is not None
        else None
    )
    # The default day is the laboratory's day now, after any wait for the locks: an approval
    # committed just after midnight is judged against the day it was recorded on.
    return answer(held, methods, revision_method, today() if day is None else day)
