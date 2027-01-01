"""Recording an accession's specimens, deciding each on receipt, correcting them, and keeping the
laboratory's rejection reasons. Each change holds the acting account, checks its role on that
reading, refuses an isolation stricter than READ COMMITTED, locks what it decides from, rechecks
the record's revision and records an attributed audit event in the same transaction.

Lock order, fitted after the one accessions.services documents (the acting account, then the
accession FOR UPDATE, then what belongs to it) and before the catalog's reference records:

1. the acting account (accounts.acting.holding);
2. the accession FOR UPDATE: a cancellation and a correction of the accession take it too, so
   neither runs while a specimen is recorded, decided or corrected, and two specimens of one
   accession take their places in turn;
3. the specimen FOR UPDATE (deciding or correcting one); for a derivation, its parent first
   (accessions.derived);
4. the reference records the change names, FOR SHARE: the specimen type (catalog's step 5), then
   the rejection reason. Retiring or rewording either waits for the change, or the change reads it
   retired or reworded.

The accession's animals (its subjects) are read under the accession's lock: they are fixed at
receipt and changed only under that lock. A change to one rejection reason takes only that reason
FOR UPDATE, and adding one takes nothing but the acting account.

A correction of the accession (accessions.services.correct_accession) calls
follow_accession_correction under the accession's lock it already holds: it refuses a day of
receipt earlier than a specimen's own collection date, and clears an own date the corrected
collection date now equals, taking those specimens FOR UPDATE after the accession, by id.

A specimen's place on its accession is the next after the highest given, read under the
accession's lock in the saving transaction: a place is issued when that transaction commits, and,
since a specimen is never deleted and keeps its place, never given again.

A form carries a claim of what it showed whose meaning the save depends on: the name of the
specimen type and the wording of the rejection reason chosen (`type_shown`, `reason_shown`), and
the accession's collection date beside a collection date given (`collected_shown`), since a date
equal to the accession's means "as the accession". The claim is required whenever a type, a reason
or a date is given, and the change compares it under the record's lock and saves nothing if it
differs.

Arguments are typed at this boundary: a flag is a bool, a number a whole number, a record its
whole-number id or the record, a date a date, text a string, and an iterable is read once. The
deviation, the statement for the report and the notes are narrative: the history keeps them as
written, and their help asks staff not to repeat a person's details there.
"""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from accounts.acting import holding
from animals.services import normalise_code
from catalog.models import SpecimenType
from core.audit import record_event
from core.blank_text import is_blank
from core.constraints import save_unique
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .days import laboratory_date, laboratory_today
from .models import Accession, Status, Subject
from .numbering import format_specimen_code
from .official import check_correction, mark_correction
from .orders import (
    refuse_change_with_orders,
    refuse_changing_what_was_reviewed,
    reviewed_facts,
)
from .pool_rules import IDENTITY, RELEASED, check_edit
from .receipt_checks import RECEIPT_CHECKS
from .specimen_models import (
    MAX_CONTAINERS,
    NARRATIVE_MAX,
    ContainerProblem,
    CoolantState,
    Decision,
    RejectionReason,
    Specimen,
)
from .specimen_permissions import (
    require_reason_keeper,
    require_specimen_corrector,
    require_specimen_recorder,
)

# Each refusal a translated form shows is marked; the form words it (core.language), with what it
# names, which is why those are params.
ISOLATION = (
    "Specimens are saved only at READ COMMITTED isolation: at a stricter level a reading under "
    "the accession's lock could come from before the lock."
)
SPECIMEN_CHANGED = gettext_noop("This specimen changed. Reload and review the current record.")
REASON_CHANGED = "This rejection reason changed. Reload and review the current record."
NO_ACCESSION = "This accession is not available."
CANCELLED = gettext_noop(
    "This accession is cancelled. It takes no new specimen, and its specimens are kept as they "
    "were."
)
NO_CHANGE = gettext_noop("Change at least one detail before saving.")
ALREADY_DECIDED = gettext_noop(
    "This specimen is already decided. Correct it with a reason instead."
)
NOT_UNDECIDED = "A decided specimen is not put back to undecided."
SUBJECT_NOT_ON_ACCESSION = gettext_noop("Choose an animal or group on this accession.")
TYPE_NOT_OFFERED = gettext_noop("Choose an active specimen type.")
TYPE_RENAMED = gettext_noop(
    "This specimen type is now called %(name)s. Check the choice and save again; nothing was saved."
)
REASON_NOT_OFFERED = gettext_noop("Choose an active rejection reason.")
REASON_REWORDED = gettext_noop(
    "This rejection reason now reads: %(label)s. Check the choice and save again; nothing was "
    "saved."
)
SHOWN_MISSING = "Reload the page: it did not say what it showed for this choice."
COLLECTED_IN_FUTURE = gettext_noop("This day has not come yet.")
COLLECTED_AFTER_RECEIPT = gettext_noop(
    "The collection date cannot follow the day the accession was received."
)
ACCESSION_DATE_CHANGED = gettext_noop(
    "The accession's collection date is now %(day)s. Check this specimen's collection date "
    "and save again; nothing was saved."
)
RECEIPT_BEFORE_SPECIMEN = (
    "Specimen {code} was collected on {day:%Y-%m-%d}, after this day of receipt. Correct the "
    "specimen's collection date first; nothing was saved."
)
FOLLOWS_ACCESSION = (
    "The accession's collection date was corrected to this specimen's own date, so the specimen "
    "now follows the accession. The accession's reason: {reason}"
)
BORN_AFTER = gettext_noop("%(animal)s was born on %(day)s, after this collection date.")
CONTAINERS_RANGE = f"Give between 1 and {MAX_CONTAINERS} containers."
ONLY_DEVIATION = "Only for a specimen accepted with a deviation."
ONLY_REJECTED = "Only for a rejected specimen."
REQUIRED = gettext_noop("Required for this decision.")
ASKED_NOT_CONSULTED = gettext_noop("Record that the client was consulted when they asked.")
HAS_CHILDREN = gettext_noop(
    "Other specimens were made from this one. It cannot be rejected or moved to another animal or "
    "group."
)
CODE_FIXED = "A code never changes once saved."
CONFLICT = gettext_noop(
    "Another change to these records was being saved at the same moment. Nothing was saved; "
    "what you typed is kept. Save again."
)

# What a correction may change. The accession, the place and the identifier never change.
DETAIL_FIELDS = (
    "subject",
    "specimen_type",
    "containers",
    "collected_on",
    "coolant_state",
    "container_problems",
)
DECISION_FIELDS = (
    "decision",
    "deviation",
    "client_consulted",
    "client_asked",
    "report_statement",
    "rejection_reason",
    "rejection_note",
)
DEVIATION_FIELDS = ("deviation", "client_consulted", "client_asked", "report_statement")
REJECTION_FIELDS = ("rejection_reason", "rejection_note")
NARRATIVE_FIELDS = ("deviation", "report_statement", "rejection_note")
CORRECTABLE = DETAIL_FIELDS + DECISION_FIELDS
REASON_FIELDS = ("label", "is_active")


# --- Typed arguments ----------------------------------------------------------------------------


def _reason(reason):
    if reason is not None and not isinstance(reason, str):
        raise ValidationError({"reason": "Write the reason as text."})
    reason = (reason or "").strip()
    if is_blank(reason):
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _flag(value, name):
    """`value` when it is a bool: a truthy value of another kind is refused, never taken as yes."""
    if type(value) is not bool:
        raise ValidationError({name: "Give yes or no."})
    return value


def _whole(value, name):
    if type(value) is not int:
        raise ValidationError({name: "Give a whole number."})
    return value


def _key(value, name, model=None):
    """The id of `value`: an instance of `model` or its whole-number id; None stays None."""
    if value is None:
        return None
    if model is not None and isinstance(value, model):
        value = value.pk
    if type(value) is not int:
        raise ValidationError({name: "Choose a record from the list."})
    return value


def _text(value, name, limit=None):
    if value is not None and not isinstance(value, str):
        raise ValidationError({name: "Write this as text."})
    value = (value or "").strip()
    if limit is not None and len(value) > limit:
        raise ValidationError({name: f"Keep this to {limit} characters."})
    return value


def _date(value, name):
    if value is not None and (
        not isinstance(value, datetime.date) or isinstance(value, datetime.datetime)
    ):
        raise ValidationError({name: "Give a date."})
    return value


def _choice(value, choices, name, message):
    if not isinstance(value, str) or value not in choices.values:
        raise ValidationError({name: message})
    return value


def _problems(values):
    """The container problems given, read once: each a value of ContainerProblem, each once, in
    the list's order."""
    if isinstance(values, str):
        raise ValidationError({"container_problems": "Choose container problems from the list."})
    given = set()
    for value in values or ():
        _choice(value, ContainerProblem, "container_problems", "Choose from the list.")
        given.add(value)
    return [value for value in ContainerProblem.values if value in given]


def _shown(value, name):
    """A claim of what the form showed: text, or None for none given."""
    if value is not None and not isinstance(value, str):
        raise ValidationError({name: SHOWN_MISSING})
    return value


def _require_read_committed():
    """Refuse the change at an isolation stricter than READ COMMITTED (core.preferences' rule):
    the next place, the accession's status and the chosen records are read under locks, which is
    sound only when each statement sees what the previous holder committed. The database refuses
    the same (migration 0004)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


def _held(actor, require):
    """The acting account's reading, its role checked on it (inside accounts.acting.holding)."""
    if actor is None:
        raise PermissionDenied("Your role does not permit this action.")
    require(actor)
    return actor


def is_conflict(exc):
    """True for a deadlock, a serialization failure or a lock not available raised by
    PostgreSQL: the view answers it as a stale form and keeps what was typed."""
    if not isinstance(exc, OperationalError):
        return False
    code = getattr(exc.__cause__, "sqlstate", None) or getattr(exc.__cause__, "pgcode", None)
    return code in ("40P01", "40001", "55P03")


# --- Reading under lock -------------------------------------------------------------------------


def _locked_accession(accession_id):
    accession = Accession.objects.select_for_update().filter(pk=accession_id).first()
    if accession is None:
        raise ValidationError(NO_ACCESSION)
    if accession.status == Status.CANCELLED:
        raise ValidationError(CANCELLED)
    return accession


def _locked_specimen(specimen_id, expected_revision):
    """The specimen's accession FOR UPDATE, then the specimen FOR UPDATE, each read under its
    lock; the revision rechecked."""
    accession_id = Specimen.objects.filter(pk=specimen_id).values_list("accession_id", flat=True)
    accession_id = accession_id.first()
    if accession_id is None:
        raise ValidationError(SPECIMEN_CHANGED)
    accession = _locked_accession(accession_id)
    specimen = (
        Specimen.objects.select_for_update(of=("self",))
        .select_related("rejection_reason", "specimen_type", "subject__animal")
        .get(pk=specimen_id)
    )
    specimen.accession = accession
    if specimen.revision != expected_revision:
        raise ValidationError(SPECIMEN_CHANGED)
    return accession, specimen


def type_renamed(specimen_type):
    return ValidationError(TYPE_RENAMED, params={"name": specimen_type.name})


def _held_type(pk, *, shown, stored=None):
    """The specimen type `pk`, held FOR SHARE and read under that lock. A newly chosen type must
    be active and still have the name the form showed; the type a specimen holds stays."""
    share_lock(SpecimenType, [pk])
    found = SpecimenType.objects.filter(pk=pk).first()
    if found is None:
        raise ValidationError({"specimen_type": TYPE_NOT_OFFERED})
    if pk != stored:
        if shown is None:
            raise ValidationError({"specimen_type": SHOWN_MISSING})
        if not found.is_active:
            raise ValidationError({"specimen_type": TYPE_NOT_OFFERED})
        if shown != found.name:
            raise ValidationError({"specimen_type": type_renamed(found)})
    return found


def _held_reason(pk, *, shown, stored=None):
    """The rejection reason `pk`, held FOR SHARE and read under that lock. A newly chosen reason
    must be active; any chosen reason must still read as the form showed it, since the report
    prints its wording."""
    share_lock(RejectionReason, [pk])
    found = RejectionReason.objects.filter(pk=pk).first()
    if found is None:
        raise ValidationError({"rejection_reason": REASON_NOT_OFFERED})
    if pk != stored and not found.is_active:
        raise ValidationError({"rejection_reason": REASON_NOT_OFFERED})
    if shown is None:
        raise ValidationError({"rejection_reason": SHOWN_MISSING})
    if shown != found.label:
        reworded = ValidationError(REASON_REWORDED, params={"label": found.label})
        raise ValidationError({"rejection_reason": reworded})
    return found


# --- Details and decision -----------------------------------------------------------------------


def _clean_details(values):
    """The detail arguments given (a subset of DETAIL_FIELDS), typed."""
    out = {}
    if "subject" in values:
        out["subject"] = _key(values["subject"], "subject", Subject)
        if out["subject"] is None:
            raise ValidationError({"subject": SUBJECT_NOT_ON_ACCESSION})
    if "specimen_type" in values:
        out["specimen_type"] = _key(values["specimen_type"], "specimen_type", SpecimenType)
        if out["specimen_type"] is None:
            raise ValidationError({"specimen_type": TYPE_NOT_OFFERED})
    if "containers" in values:
        containers = _whole(values["containers"], "containers")
        if not 1 <= containers <= MAX_CONTAINERS:
            raise ValidationError({"containers": CONTAINERS_RANGE})
        out["containers"] = containers
    if "collected_on" in values:
        out["collected_on"] = _date(values["collected_on"], "collected_on")
    if "coolant_state" in values:
        out["coolant_state"] = _choice(
            values["coolant_state"],
            CoolantState,
            "coolant_state",
            "Choose the coolant as found from the list.",
        )
    if "container_problems" in values:
        out["container_problems"] = _problems(values["container_problems"])
    return out


def _clean_decision(values):
    """The decision arguments given (a subset of DECISION_FIELDS), typed and stripped."""
    out = {}
    if "decision" in values:
        out["decision"] = _choice(
            values["decision"], Decision, "decision", "Choose a decision from the list."
        )
    for name in NARRATIVE_FIELDS:
        if name in values:
            out[name] = _text(values[name], name, NARRATIVE_MAX)
    for name in ("client_consulted", "client_asked"):
        if name in values:
            out[name] = _flag(values[name], name)
    if "rejection_reason" in values:
        out["rejection_reason"] = _key(
            values["rejection_reason"], "rejection_reason", RejectionReason
        )
    return out


EMPTY = {
    "deviation": "",
    "client_consulted": False,
    "client_asked": False,
    "report_statement": "",
    "rejection_reason": None,
    "rejection_note": "",
}


def _given(value):
    return value not in ("", None, False)


def _apply_decision(specimen, given, *, reason_shown, stored_reason=None, stored_decision=None):
    """Set the specimen's decision fields from `given` (typed, a subset of DECISION_FIELDS) on top
    of what it holds: the fields of the chosen decision come from `given` or stay as stored; those
    of another decision are cleared, and refused when given. Holds a chosen rejection reason FOR
    SHARE (lock step 4). Raises ValidationError with every problem found."""
    decision = given.get("decision", specimen.decision)
    errors = {}
    mine = {
        Decision.DEVIATION: DEVIATION_FIELDS,
        Decision.REJECTED: REJECTION_FIELDS,
    }.get(decision, ())
    for name, empty in EMPTY.items():
        if name in mine:
            if name in given:
                setattr(specimen, field_attname(name), given[name])
        else:
            if name in given and _given(given[name]):
                errors[name] = ONLY_DEVIATION if name in DEVIATION_FIELDS else ONLY_REJECTED
            setattr(specimen, field_attname(name), empty)
    specimen.decision = decision
    if decision == Decision.DEVIATION:
        for name in ("deviation", "report_statement"):
            if not getattr(specimen, name):
                errors.setdefault(name, REQUIRED)
        if specimen.client_asked and not specimen.client_consulted:
            errors.setdefault("client_asked", ASKED_NOT_CONSULTED)
    if decision == Decision.REJECTED:
        if not specimen.rejection_note:
            errors.setdefault("rejection_note", REQUIRED)
        if specimen.rejection_reason_id is None:
            errors.setdefault("rejection_reason", REQUIRED)
    if errors:
        raise ValidationError(errors)
    if decision == Decision.REJECTED and (
        "rejection_reason" in given or stored_decision != Decision.REJECTED
    ):
        specimen.rejection_reason = _held_reason(
            specimen.rejection_reason_id, shown=reason_shown, stored=stored_reason
        )


def field_attname(name):
    return "rejection_reason_id" if name == "rejection_reason" else name


def _check_collection_shown(accession, given, shown):
    """A collection date given is read against the accession's collection date the form showed
    (`shown`), compared with the accession read under its lock: a date equal to the accession's
    means "as the accession", so a form drawn before the accession's date changed saves nothing."""
    if given is None:
        return
    if shown is None:
        raise ValidationError({"collected_on": SHOWN_MISSING})
    if shown != accession.collected_on:
        changed = ValidationError(ACCESSION_DATE_CHANGED, params={"day": accession.collected_on})
        raise ValidationError({"collected_on": changed})


def _check_collection(specimen, accession, subject):
    """A specimen's own collection date, kept only when it differs from the accession's: not
    after the laboratory's day of receipt, not in the future, not before the animal's birth as
    copied at receipt."""
    if specimen.collected_on == accession.collected_on:
        specimen.collected_on = None
    day = specimen.collected_on
    if day is None:
        return
    errors = {}
    if day > laboratory_today():
        errors["collected_on"] = COLLECTED_IN_FUTURE
    elif day > laboratory_date(accession.received_at):
        errors["collected_on"] = COLLECTED_AFTER_RECEIPT
    elif subject.birth_date is not None and day < subject.birth_date:
        label = subject.animal_name or subject.animal.number
        named = {"animal": label, "day": subject.birth_date}
        errors["collected_on"] = ValidationError(BORN_AFTER, params=named)
    if errors:
        raise ValidationError(errors)


def _subject_of(accession, subject_id):
    subject = (
        Subject.objects.select_related("animal")
        .filter(pk=subject_id, accession_id=accession.pk)
        .first()
    )
    if subject is None:
        raise ValidationError({"subject": SUBJECT_NOT_ON_ACCESSION})
    if subject.is_pool and subject.specimens.exists():
        raise ValidationError({"subject": IDENTITY})
    return subject


def _instant(moment):
    return moment.isoformat() if moment is not None else None


def audited(specimen):
    """What the history keeps of a specimen: every detail and the decision, the narrative fields
    as written, the type and reason by id, code and wording, and the decision's time to the
    microsecond."""
    reason = specimen.rejection_reason if specimen.rejection_reason_id else None
    return {
        "code": specimen.code,
        "accession": specimen.accession.number,
        "subject": specimen.subject_id,
        specimen.subject.kind: specimen.subject.number,
        "specimen_type": specimen.specimen_type_id,
        "specimen_type_code": specimen.specimen_type.code,
        "specimen_type_name": specimen.specimen_type.name,
        "containers": specimen.containers,
        "collected_on": specimen.collected_on.isoformat() if specimen.collected_on else None,
        "coolant_state": specimen.coolant_state,
        "container_problems": list(specimen.container_problems),
        "decision": specimen.decision,
        "deviation": specimen.deviation,
        "client_consulted": specimen.client_consulted,
        "client_asked": specimen.client_asked,
        "report_statement": specimen.report_statement,
        "rejection_reason": specimen.rejection_reason_id,
        "rejection_reason_code": reason.code if reason else None,
        "rejection_reason_label": reason.label if reason else None,
        "rejection_note": specimen.rejection_note,
        "decided_at": _instant(specimen.decided_at),
        "decided_by": specimen.decided_by_id,
    }


def _compared(specimen):
    state = audited(specimen)
    state.pop(specimen.subject.kind)
    for name in ("decided_at", "decided_by", "specimen_type_code", "specimen_type_name"):
        state.pop(name)
    state.pop("rejection_reason_code")
    state.pop("rejection_reason_label")
    return state


def _decided(specimen, current):
    specimen.decided_at = None if specimen.is_pending else timezone.now()
    specimen.decided_by = None if specimen.is_pending else current


# --- Specimens ----------------------------------------------------------------------------------


@transaction.atomic
def add_specimen(
    *,
    actor,
    accession_id,
    subject,
    specimen_type,
    coolant_state,
    type_shown=None,
    reason_shown=None,
    collected_shown=None,
    containers=1,
    collected_on=None,
    container_problems=(),
    is_demonstration=False,
    **decision,
):
    """Record a specimen of one of the accession's animals (`subject`, a Subject of the accession
    or its id) on an open accession, and its condition on arrival; decide it now (`decision`
    and its fields, DECISION_FIELDS) or leave it pending. `collected_on` is kept only when it
    differs from the accession's collection date. `type_shown` is the name of the specimen type
    the form showed, `reason_shown` the wording of the rejection reason and `collected_shown` the
    accession's collection date (each required when the type, the reason or a date is given).
    The identifier is the accession number, a hyphen and the
    next place on the accession. Returns the specimen."""
    require_specimen_recorder(actor)  # who asks, before anything is locked
    unknown = set(decision) - set(DECISION_FIELDS)
    if unknown:
        raise TypeError(f"Unknown arguments: {', '.join(sorted(unknown))}")
    accession_id = _key(accession_id, "accession", Accession)
    details = _clean_details(
        {
            "subject": subject,
            "specimen_type": specimen_type,
            "containers": containers,
            "collected_on": collected_on,
            "coolant_state": coolant_state,
            "container_problems": container_problems,
        }
    )
    given = _clean_decision(decision)
    type_shown = _shown(type_shown, "specimen_type")
    reason_shown = _shown(reason_shown, "rejection_reason")
    collected_shown = _date(collected_shown, "collected_on")
    with holding(actor) as current:
        current = _held(current, require_specimen_recorder)
        _require_read_committed()
        accession = _locked_accession(accession_id)
        _check_collection_shown(accession, details["collected_on"], collected_shown)
        subject = _subject_of(accession, details["subject"])
        specimen = Specimen(
            is_demonstration=_flag(is_demonstration, "is_demonstration"),
            accession=accession,
            subject=subject,
            containers=details["containers"],
            collected_on=details["collected_on"],
            coolant_state=details["coolant_state"],
            container_problems=details["container_problems"],
            created_by=current,
        )
        _check_collection(specimen, accession, subject)
        specimen.specimen_type = _held_type(details["specimen_type"], shown=type_shown)
        _apply_decision(specimen, given, reason_shown=reason_shown)
        _decided(specimen, current)
        last = (
            Specimen.objects.filter(accession_id=accession.pk, parent__isnull=True)
            .order_by("-sequence")
            .values_list("sequence", flat=True)
            .first()
        )
        specimen.sequence = (last or 0) + 1
        specimen.code = format_specimen_code(accession.number, specimen.sequence)
        save_unique(specimen)
        record_event(
            actor=current,
            action="specimen.added",
            obj=specimen,
            after={**audited(specimen), "is_demonstration": specimen.is_demonstration},
        )
        return specimen


@transaction.atomic
def decide_specimen(
    *, actor, specimen_id, expected_revision, decision, reason_shown=None, **fields
):
    """Decide a pending specimen on receipt: accepted, accepted with a deviation (its text,
    whether the client was consulted and asked for testing to go ahead, and the statement for the
    report) or rejected (a reason from the laboratory's list, with `reason_shown`, the wording the
    form showed, and a note)."""
    require_specimen_recorder(actor)
    unknown = set(fields) - set(DECISION_FIELDS)
    if unknown:
        raise TypeError(f"Unknown arguments: {', '.join(sorted(unknown))}")
    expected_revision = _whole(expected_revision, "expected_revision")
    specimen_id = _key(specimen_id, "specimen", Specimen)
    given = _clean_decision({**fields, "decision": decision})
    reason_shown = _shown(reason_shown, "rejection_reason")
    if given["decision"] == Decision.PENDING:
        raise ValidationError({"decision": "Choose a decision."})
    with holding(actor) as current:
        current = _held(current, require_specimen_recorder)
        _require_read_committed()
        _accession, specimen = _locked_specimen(specimen_id, expected_revision)
        if specimen.parent_id is not None:
            raise ValidationError("A laboratory-made specimen has no receipt decision.")
        if not specimen.is_pending:
            raise ValidationError(ALREADY_DECIDED)
        before = audited(specimen)
        _apply_decision(specimen, given, reason_shown=reason_shown)
        _decided(specimen, current)
        specimen.revision += 1
        save_unique(specimen)
        record_event(
            actor=current,
            action="specimen.decided",
            obj=specimen,
            before=before,
            after=audited(specimen),
        )
        return specimen


@transaction.atomic
def correct_specimen(
    *,
    actor,
    specimen_id,
    expected_revision,
    reason,
    type_shown=None,
    reason_shown=None,
    collected_shown=None,
    **changes,
):
    """Correct a specimen after it was recorded, with a reason: its animal, type, containers,
    collection date, condition on arrival or decision (CORRECTABLE). A decided specimen is not
    put back to pending. A collection date given needs `collected_shown`, the accession's
    collection date the form showed. The history keeps every earlier value with the reason."""
    require_specimen_corrector(actor)  # who asks, before the reason and before anything is locked
    unknown = set(changes) - set(CORRECTABLE)
    if unknown:
        raise TypeError(f"Unknown arguments: {', '.join(sorted(unknown))}")
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    specimen_id = _key(specimen_id, "specimen", Specimen)
    details = _clean_details({name: changes[name] for name in DETAIL_FIELDS if name in changes})
    given = _clean_decision({name: changes[name] for name in DECISION_FIELDS if name in changes})
    type_shown = _shown(type_shown, "specimen_type")
    reason_shown = _shown(reason_shown, "rejection_reason")
    collected_shown = _date(collected_shown, "collected_on")
    with holding(actor) as current:
        current = _held(current, require_specimen_corrector)
        _require_read_committed()
        accession, specimen = _locked_specimen(specimen_id, expected_revision)
        if specimen.parent_id is not None:
            raise ValidationError("Use the derived specimen correction for this specimen.")
        # The independent review item: what reviewed results were judged against, read under the
        # accession's lock before the change.
        reviewed = reviewed_facts(accession.pk)
        if "collected_on" in details:
            _check_collection_shown(accession, details["collected_on"], collected_shown)
        before = audited(specimen)
        compared = _compared(specimen)
        stored_decision = specimen.decision
        if given.get("decision") == Decision.PENDING and stored_decision != Decision.PENDING:
            raise ValidationError({"decision": NOT_UNDECIDED})
        subject = specimen.subject
        if "subject" in details and details["subject"] != specimen.subject_id:
            subject = _subject_of(accession, details["subject"])
            specimen.subject = subject
        for name in ("containers", "coolant_state", "container_problems"):
            if name in details:
                setattr(specimen, name, details[name])
        if "collected_on" in details:
            specimen.collected_on = details["collected_on"]
        if "collected_on" in details or specimen.subject_id != before["subject"]:
            _check_collection(specimen, accession, subject)
        if "specimen_type" in details:
            specimen.specimen_type = _held_type(
                details["specimen_type"], shown=type_shown, stored=before["specimen_type"]
            )
        stored_reason = specimen.rejection_reason_id
        _apply_decision(
            specimen,
            given,
            reason_shown=reason_shown,
            stored_reason=stored_reason,
            stored_decision=stored_decision,
        )
        check_edit(specimen, before)
        if _compared(specimen) == compared:
            raise ValidationError(NO_CHANGE)
        if (
            specimen.subject_id != before["subject"] or specimen.decision == Decision.REJECTED
        ) and Specimen.objects.filter(parent=specimen).exists():
            raise ValidationError(HAS_CHILDREN)
        # The order tests item: no rejecting, retyping or moving a specimen with open orders.
        refuse_change_with_orders(
            specimen, stored_subject=before["subject"], stored_type=before["specimen_type"]
        )
        if specimen.decision != stored_decision:
            _decided(specimen, current)
        specimen.revision += 1
        if "collected_on" in details:
            mark_correction(specimen)
        save_unique(specimen)
        if "collected_on" in details:
            check_correction(accession, accession_changed=False)
        refuse_changing_what_was_reviewed(reviewed, accession.pk)
        record_event(
            actor=current,
            action="specimen.corrected",
            obj=specimen,
            before=before,
            after=audited(specimen),
            reason=reason,
        )
        return specimen


def follow_accession_correction(*, actor, accession, before, reason):
    """The accession's specimens after a correction of `accession` (saved, its lock held by
    accessions.services.correct_accession; `before` its row as read under that lock, `actor` the
    held account). A day of receipt earlier than a specimen's own collection date is refused,
    naming the specimen. A specimen's own date that the corrected collection date now equals is
    cleared, so the specimen follows the accession again, each such specimen taken FOR UPDATE by
    id after the accession and its change recorded on it with the accession's reason."""
    received = laboratory_date(accession.received_at)
    late = (
        Specimen.objects.filter(accession_id=accession.pk, collected_on__gt=received)
        .order_by("sequence")
        .only("code", "collected_on")
        .first()
    )
    if late is not None:
        raise ValidationError(
            {
                "received_at": RECEIPT_BEFORE_SPECIMEN.format(
                    code=late.display_code, day=late.collected_on
                )
            }
        )
    if received > laboratory_date(before.received_at):
        for check in RECEIPT_CHECKS.values():
            check(accession, before)
        earlier = (
            Specimen.objects.filter(accession=accession, made_on__lt=received)
            .order_by("made_on", "pk")
            .first()
        )
        if earlier is not None:
            raise ValidationError(
                {
                    "received_at": f"{earlier.display_code} was made on {earlier.made_on}, "
                    "before this day of receipt. Correct the date first."
                }
            )
    if accession.collected_on == before.collected_on:
        return
    equal = list(
        Specimen.objects.select_for_update(of=("self",))
        .select_related("rejection_reason", "specimen_type", "subject__animal")
        .filter(accession_id=accession.pk, collected_on=accession.collected_on)
        .order_by("pk")
    )
    for specimen in equal:
        specimen.accession = accession
        if specimen.subject.is_pool and accession.is_reported:
            raise ValidationError(RELEASED)
        stored = audited(specimen)
        specimen.collected_on = None
        specimen.revision += 1
        mark_correction(specimen)
        save_unique(specimen)
        record_event(
            actor=actor,
            action="specimen.corrected",
            obj=specimen,
            before=stored,
            after=audited(specimen),
            reason=FOLLOWS_ACCESSION.format(reason=reason),
        )


# --- Rejection reasons --------------------------------------------------------------------------


def _reason_state(row):
    return {"code": row.code, "label": row.label, "is_active": row.is_active}


@transaction.atomic
def create_rejection_reason(*, actor, code, label, reason=""):
    """Add a reason for rejecting a specimen to the laboratory's list."""
    require_reason_keeper(actor)
    if not isinstance(code, str):
        raise ValidationError({"code": "Write the code as text."})
    label = _text(label, "label")
    note = _text(reason, "reason")
    with holding(actor) as current:
        current = _held(current, require_reason_keeper)
        _require_read_committed()
        row = RejectionReason(code=normalise_code(code), label=label)
        row.full_clean(validate_constraints=False)
        save_unique(row)
        record_event(
            actor=current,
            action="rejectionreason.created",
            obj=row,
            after=_reason_state(row),
            reason=note,
        )
        return row


@transaction.atomic
def update_rejection_reason(*, actor, reason_id, expected_revision, reason, **data):
    """Reword a rejection reason or retire it (is_active), with a reason. Its code never changes;
    specimens rejected with it keep it, and the history keeps the earlier wording."""
    require_reason_keeper(actor)
    note = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    reason_id = _key(reason_id, "reason_id", RejectionReason)
    if "code" in data:
        code = data.pop("code")
        if not isinstance(code, str):
            raise ValidationError({"code": CODE_FIXED})
    else:
        code = None
    unknown = set(data) - set(REASON_FIELDS)
    if unknown:
        raise TypeError(f"Unknown arguments: {', '.join(sorted(unknown))}")
    values = {}
    if "label" in data:
        values["label"] = _text(data["label"], "label")
    if "is_active" in data:
        values["is_active"] = _flag(data["is_active"], "is_active")
    with holding(actor) as current:
        current = _held(current, require_reason_keeper)
        _require_read_committed()
        row = RejectionReason.objects.select_for_update().filter(pk=reason_id).first()
        if row is None or row.revision != expected_revision:
            raise ValidationError(REASON_CHANGED)
        if code is not None and normalise_code(code) != row.code:
            raise ValidationError({"code": CODE_FIXED})
        before = _reason_state(row)
        for name, value in values.items():
            setattr(row, name, value)
        row.full_clean(validate_constraints=False)
        if _reason_state(row) == before:
            raise ValidationError(NO_CHANGE)
        row.revision += 1
        save_unique(row)
        record_event(
            actor=current,
            action="rejectionreason.updated",
            obj=row,
            before=before,
            after=_reason_state(row),
            reason=note,
        )
        return row
