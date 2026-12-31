"""Adding, correcting and ending identifiers of other systems on accessions, animals and
specimens, and keeping the laboratory's list of those systems. Each change holds the acting
account, checks its role on that reading, refuses an isolation stricter than READ COMMITTED, locks
what it decides from, rechecks the record's revision and records an attributed audit event in the
same transaction.

Lock order. The record the identifier is on is locked first, in its own app's documented order,
and this app's rows after it, never the reverse:

1. the acting account (accounts.acting.holding);
2. the record, as its app orders it:
   - an accession: the accession FOR UPDATE (accessions.services and accessions.specimens take it
     FOR UPDATE to cancel, correct or add a specimen, so none of those runs meanwhile);
   - a specimen: its accession FOR UPDATE, then the specimen FOR SHARE (accessions.specimens:
     accession, then specimen);
   - an animal: the animal FOR SHARE (animals.services.add_identifier holds it the same way after
     the account; deactivating the animal takes it FOR UPDATE, so waits);
3. the external system FOR UPDATE: every change that can alter which record holds a value of that
   system (adding, correcting, ending) takes it, so the holders are read under one lock, and
   renaming or retiring the system waits for the change, or the change reads it renamed or
   retired;
4. the identifier FOR UPDATE (correcting or ending one).

A change to a system takes only that system FOR UPDATE.

Uniqueness: among identifiers that have not ended, a system gives a value (by its matching key,
external_ids.identifiers.identifier_key) to at most one record of each kind. It is decided here
under the system's lock, with a message naming the record that holds it, and held by the
database's partial unique index; a value taken by a write that did not wait for the lock is
refused with that index's message (core.constraints.save_unique).

A cancelled accession and its specimens take no new identifier and no correction, and an inactive
animal takes none until it is reactivated; an identifier on any of them may still be ended, so
that its value can be given to the right record. An ended identifier is never changed again.

A form carries a claim of what it showed whose meaning the save depends on. Adding: the name and
scheme of the system chosen (`system_shown`), required whenever a system is chosen. Correcting and
ending: the identifier's shown revision (`expected_revision`, ExternalIdentifier.shown_revision),
which covers the identifier and its system, since the system's name and scheme say which number is
being corrected: a system renamed or reworded since the page was drawn refuses the change as
changed. Each is compared under the system's lock (and the identifier's) and nothing is saved if
it differs. A form given back after a session limit posts the shown revision it was typed against
(accounts.kept, `kept_revision`), so such a save is checked against what the person saw.

What the history keeps: the identifier's value as written, its system by id and code, the kind of
record and the record's number. An identifier of another system may name a person's visit; it is
audited as the accession's client reference is (accessions.services keeps that as written), and
never written to a log, an exception message or a title (ExternalIdentifier.__str__). The reasons
are narrative: kept as written, and their help asks staff not to repeat a person's details there.

The refusals a form can show are marked for the catalogues here (gettext_noop) and worded in the
person's language by the form (external_ids.forms); the history is in English.

Arguments are typed at this boundary: a kind is a RecordKind value, a revision a whole number, a
record its whole-number id or the record, text a string.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from accessions.models import Accession, Status
from accessions.specimen_models import Specimen
from accounts.acting import holding
from animals.models import Animal
from animals.services import normalise_code
from core.audit import record_event
from core.constraints import save_unique
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .identifiers import clean_value
from .models import RECORD_FIELDS, ExternalIdentifier, ExternalSystem, RecordKind
from .permissions import (
    require_any_identifier_changer,
    require_identifier_changer,
    require_system_keeper,
)
from .selectors import identifier_carriers

ISOLATION = (
    "Identifiers of other systems are saved only at READ COMMITTED isolation: at a stricter level "
    "a reading under the record's or the system's lock could come from before the lock."
)
NO_RECORD = "This record is not available."
CANCELLED = gettext_noop(
    "This accession is cancelled. It and its specimens take no new or corrected identifier; an "
    "identifier on them can still be ended."
)
ANIMAL_INACTIVE = gettext_noop(
    "This animal is inactive. Reactivate it before adding or correcting identifiers of other "
    "systems; an identifier on it can still be ended."
)
SYSTEM_NOT_OFFERED = gettext_noop("Choose an active system.")
SYSTEM_RENAMED = gettext_noop(
    "This system now reads %(label)s. Check the choice and save again; nothing was saved."
)
SHOWN_MISSING = "Reload the page: it did not say what it showed for this choice."
HELD_BY = gettext_noop("%(record)s already carries this identifier of this system (%(label)s).")
ALREADY_HERE = gettext_noop("This record already carries this identifier of this system.")
IDENTIFIER_CHANGED = gettext_noop("This identifier changed. Reload and review the current record.")
ENDED = gettext_noop(
    "This identifier has ended and is not changed again. Add the right one instead."
)
SYSTEM_CHANGED = gettext_noop("This system changed. Reload and review the current record.")
NO_CHANGE = gettext_noop("Change at least one detail before saving.")
CODE_FIXED = "A code never changes once saved."
CONFLICT = gettext_noop(
    "Another change to these records was being saved at the same moment. Nothing was saved; "
    "what you typed is kept. Save again."
)

SYSTEM_FIELDS = ("name", "scheme", "is_active")
SYSTEM_TEXT = {"name": "name", "scheme": "scheme"}

KIND_NAMES = {
    RecordKind.ACCESSION: "Accession",
    RecordKind.ANIMAL: "Animal",
    RecordKind.SPECIMEN: "Specimen",
}


# --- Typed arguments ----------------------------------------------------------------------------


def _reason(reason):
    if reason is not None and not isinstance(reason, str):
        raise ValidationError({"reason": "Write the reason as text."})
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _whole(value, name):
    if type(value) is not int:
        raise ValidationError({name: "Give a whole number."})
    return value


def _flag(value, name):
    """`value` when it is a bool: a truthy value of another kind is refused, never taken as yes."""
    if type(value) is not bool:
        raise ValidationError({name: "Give yes or no."})
    return value


# The largest id a PostgreSQL bigint holds: a larger whole number names no record.
BIGINT_MAX = 2**63 - 1


def _key(value, name, model=None):
    """The id of `value`: an instance of `model` or its whole-number id, within a bigint."""
    if model is not None and isinstance(value, model):
        value = value.pk
    if type(value) is not int or not 0 < value <= BIGINT_MAX:
        raise ValidationError({name: "Choose a record from the list."})
    return value


def _text(value, name):
    if value is not None and not isinstance(value, str):
        raise ValidationError({name: "Write this as text."})
    return (value or "").strip()


def _kind(value):
    if not isinstance(value, str) or value not in RecordKind.values:
        raise ValidationError({"kind": "Choose an accession, an animal or a specimen."})
    return RecordKind(value)


def _value(value):
    try:
        return clean_value(value)
    except ValidationError as error:
        raise ValidationError({"value": error}) from error


def _shown(value):
    """A claim of what the form showed: text, or None for none given."""
    if value is not None and not isinstance(value, str):
        raise ValidationError({"system": SHOWN_MISSING})
    return value


def _require_read_committed():
    """Refuse the change at an isolation stricter than READ COMMITTED (core.preferences' rule):
    the record's state, the system and the holders of a value are read under locks, which is
    sound only when each statement sees what the previous holder committed. The database refuses
    the same (migration 0001)."""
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


# --- Records ------------------------------------------------------------------------------------


def record_label(kind, record, *, shown=False):
    """How the record is named in messages and the history: the accession's number, the animal's
    number or the specimen's identifier (never an owner's or animal's name). `shown`: as a page or
    message shows it to a person, a demonstration specimen's identifier with its label
    (Specimen.display_code); the history keeps the identifier alone."""
    kind = RecordKind(kind)
    if kind == RecordKind.ACCESSION:
        return f"Accession {record.number}"
    if kind == RecordKind.ANIMAL:
        return f"Animal {record.number}"
    return f"Specimen {record.display_code if shown else record.code}"


def _locked_record(kind, record_id):
    """(record, open): the record locked in its app's order (module docstring, step 2) and read
    under that lock; `open` is False for a cancelled accession, a specimen of one, or an inactive
    animal."""
    if kind == RecordKind.ACCESSION:
        record = Accession.objects.select_for_update().filter(pk=record_id).first()
        if record is None:
            raise ValidationError(NO_RECORD)
        return record, record.status != Status.CANCELLED
    if kind == RecordKind.SPECIMEN:
        # A specimen never moves to another accession (accessions migration 0004), so this
        # reading names the accession to lock first.
        accession_id = (
            Specimen.objects.filter(pk=record_id).values_list("accession_id", flat=True).first()
        )
        if accession_id is None:
            raise ValidationError(NO_RECORD)
        accession = Accession.objects.select_for_update().get(pk=accession_id)
        share_lock(Specimen, [record_id])
        record = Specimen.objects.get(pk=record_id)
        record.accession = accession
        return record, accession.status != Status.CANCELLED
    share_lock(Animal, [record_id])
    record = Animal.objects.filter(pk=record_id).first()
    if record is None:
        raise ValidationError(NO_RECORD)
    return record, record.is_active


def _closed_message(kind):
    return ANIMAL_INACTIVE if kind == RecordKind.ANIMAL else CANCELLED


def _locked_system(system_id):
    """The system FOR UPDATE, read under that lock (module docstring, step 3)."""
    return ExternalSystem.objects.select_for_update().filter(pk=system_id).first()


def _check_shown(system, shown):
    if shown is None:
        raise ValidationError({"system": SHOWN_MISSING})
    if shown != str(system):
        renamed = ValidationError(SYSTEM_RENAMED, params={"label": str(system)})
        raise ValidationError({"system": renamed})


def _check_holders(system, kind, record_id, value, *, exclude=None):
    """Refuse a value of `system` that another record of `kind` holds (an identifier that has not
    ended, compared by its matching key), naming that record. Read under the system's lock."""
    holders = identifier_carriers(system, value, kind=kind)
    if exclude is not None:
        holders = holders.exclude(pk=exclude)
    holder = holders.first()
    if holder is None:
        return
    if holder.record_id == record_id:
        raise ValidationError({"value": ALREADY_HERE})
    named = {
        "record": record_label(kind, holder.record, shown=True),
        "label": str(system),
        "holder": holder,  # for a form in the person's language, which words the record
    }
    raise ValidationError({"value": ValidationError(HELD_BY, params=named)})


def _instant(moment):
    return moment.isoformat() if moment is not None else None


def audited(identifier, record=None):
    """What the history keeps of an identifier: its system by id and code, the kind and number of
    its record, its value as written, when it ended (to the microsecond) and by whom, and whether
    it is a demonstration value."""
    kind = RecordKind(identifier.kind)
    record = record if record is not None else identifier.record
    return {
        "system": identifier.system_id,
        "system_code": identifier.system.code,
        "kind": kind.value,
        "record": record.pk,
        "record_label": record_label(kind, record),
        "value": identifier.value,
        "ended_at": _instant(identifier.ended_at),
        "ended_by": identifier.ended_by_id,
        "demonstration": identifier.demonstration,
    }


# --- Identifiers --------------------------------------------------------------------------------


@transaction.atomic
def add_identifier(
    *, actor, kind, record_id, system, value, system_shown=None, demonstration=False
):
    """Record an identifier another system (`system`, an ExternalSystem or its id, active) gives
    a record: an accession, animal or specimen (`kind`, and `record_id`, the record or its id), its
    value exactly as written apart from surrounding spaces. `system_shown` is the system's name and
    scheme as the form showed them (str(system)). `demonstration` (a bool) marks an invented value
    the demonstration seed adds; no page sets it. Returns the identifier."""
    kind = _kind(kind)
    require_identifier_changer(actor, kind)  # who asks, before anything is locked
    record_id = _key(record_id, "record", _model(kind))
    system_id = _key(system, "system", ExternalSystem)
    value, key = _value(value)
    system_shown = _shown(system_shown)
    demonstration = _flag(demonstration, "demonstration")
    with holding(actor) as current:
        current = _held(current, lambda user: require_identifier_changer(user, kind))
        _require_read_committed()
        record, open_ = _locked_record(kind, record_id)
        if not open_:
            raise ValidationError(_closed_message(kind))
        found = _locked_system(system_id)
        if found is None or not found.is_active:
            raise ValidationError({"system": SYSTEM_NOT_OFFERED})
        _check_shown(found, system_shown)
        _check_holders(found, kind, record.pk, value)
        identifier = ExternalIdentifier(
            system=found,
            kind=kind,
            value=value,
            key=key,
            created_by=current,
            demonstration=demonstration,
            **{RECORD_FIELDS[kind]: record},
        )
        save_unique(identifier)
        record_event(
            actor=current,
            action="external_identifier.added",
            obj=identifier,
            after=audited(identifier, record),
        )
        return identifier


def _model(kind):
    return {
        RecordKind.ACCESSION: Accession,
        RecordKind.ANIMAL: Animal,
        RecordKind.SPECIMEN: Specimen,
    }[kind]


def _for_change(identifier_id):
    """(kind, record id, system id) of an identifier, read without a lock: none of them ever
    changes (migration 0001), so this reading names what to lock and in which order."""
    found = (
        ExternalIdentifier.objects.filter(pk=identifier_id)
        .values("kind", "system_id", *(f"{field}_id" for field in RECORD_FIELDS.values()))
        .first()
    )
    if found is None:
        raise ValidationError(IDENTIFIER_CHANGED)
    kind = RecordKind(found["kind"])
    return kind, found[f"{RECORD_FIELDS[kind]}_id"], found["system_id"]


def _locked_identifier(identifier_id, expected_revision, system):
    """The identifier FOR UPDATE (step 4), read under that lock with `system` (held FOR UPDATE at
    step 3), its shown revision compared with the one the page was drawn with."""
    identifier = ExternalIdentifier.objects.select_for_update().get(pk=identifier_id)
    identifier.system = system
    if identifier.shown_revision != expected_revision:
        raise ValidationError(IDENTIFIER_CHANGED)
    if identifier.is_ended:
        raise ValidationError(ENDED)
    return identifier


@transaction.atomic
def correct_identifier(*, actor, identifier_id, expected_revision, value, reason):
    """Correct how an identifier is written, with a reason: its new value as the other system writes
    it. `expected_revision` is the identifier's shown revision as the page drew it. Its system
    and record never change (end it and add the right one instead). The history keeps the
    earlier value with the reason."""
    require_any_identifier_changer(actor)
    identifier_id = _key(identifier_id, "identifier", ExternalIdentifier)
    kind, record_id, system_id = _for_change(identifier_id)
    require_identifier_changer(actor, kind)  # who asks, before the reason and the locks
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    value, key = _value(value)
    with holding(actor) as current:
        current = _held(current, lambda user: require_identifier_changer(user, kind))
        _require_read_committed()
        record, open_ = _locked_record(kind, record_id)
        system = _locked_system(system_id)
        identifier = _locked_identifier(identifier_id, expected_revision, system)
        if not open_:
            raise ValidationError(_closed_message(kind))
        if value == identifier.value:
            raise ValidationError(NO_CHANGE)
        if key != identifier.key:
            _check_holders(system, kind, record.pk, value, exclude=identifier.pk)
        before = audited(identifier, record)
        identifier.value, identifier.key = value, key
        identifier.revision += 1
        save_unique(identifier)
        record_event(
            actor=current,
            action="external_identifier.corrected",
            obj=identifier,
            before=before,
            after=audited(identifier, record),
            reason=reason,
        )
        return identifier


@transaction.atomic
def end_identifier(*, actor, identifier_id, expected_revision, reason):
    """End an identifier, with a reason (written on the wrong record, or no longer used by the other
    system). `expected_revision` is the identifier's shown revision as the page drew it. It
    stays on the record, shown as ended, and is never changed again; its value may then be given
    to another record."""
    require_any_identifier_changer(actor)
    identifier_id = _key(identifier_id, "identifier", ExternalIdentifier)
    kind, record_id, system_id = _for_change(identifier_id)
    require_identifier_changer(actor, kind)  # who asks, before the reason and the locks
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    with holding(actor) as current:
        current = _held(current, lambda user: require_identifier_changer(user, kind))
        _require_read_committed()
        record, _open = _locked_record(kind, record_id)
        system = _locked_system(system_id)
        identifier = _locked_identifier(identifier_id, expected_revision, system)
        before = audited(identifier, record)
        identifier.ended_at = timezone.now()
        identifier.ended_by = current
        identifier.end_reason = reason
        identifier.revision += 1
        save_unique(identifier)
        record_event(
            actor=current,
            action="external_identifier.ended",
            obj=identifier,
            before=before,
            after=audited(identifier, record),
            reason=reason,
        )
        return identifier


# --- Systems ------------------------------------------------------------------------------------


def _system_state(row):
    return {"code": row.code, "name": row.name, "scheme": row.scheme, "is_active": row.is_active}


@transaction.atomic
def create_system(*, actor, code, name, scheme, reason=""):
    """Add another system, with the scheme of its numbers, to the laboratory's list."""
    require_system_keeper(actor)
    if not isinstance(code, str):
        raise ValidationError({"code": "Write the code as text."})
    name = _text(name, "name")
    scheme = _text(scheme, "scheme")
    note = _text(reason, "reason")
    with holding(actor) as current:
        current = _held(current, require_system_keeper)
        _require_read_committed()
        row = ExternalSystem(code=normalise_code(code), name=name, scheme=scheme)
        row.full_clean(validate_constraints=False)
        save_unique(row)
        record_event(
            actor=current,
            action="externalsystem.created",
            obj=row,
            after=_system_state(row),
            reason=note,
        )
        return row


@transaction.atomic
def update_system(*, actor, system_id, expected_revision, reason, **data):
    """Rename a system, change its scheme's wording, or retire or reactivate it (is_active), with
    a reason. Its code never changes; identifiers it gave keep it, and a retired system takes no
    new identifier."""
    require_system_keeper(actor)
    note = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    system_id = _key(system_id, "system_id", ExternalSystem)
    if "code" in data:
        code = data.pop("code")
        if not isinstance(code, str):
            raise ValidationError({"code": CODE_FIXED})
    else:
        code = None
    unknown = set(data) - set(SYSTEM_FIELDS)
    if unknown:
        raise TypeError(f"Unknown arguments: {', '.join(sorted(unknown))}")
    values = {name: _text(data[name], name) for name in SYSTEM_TEXT if name in data}
    if "is_active" in data:
        values["is_active"] = _flag(data["is_active"], "is_active")
    with holding(actor) as current:
        current = _held(current, require_system_keeper)
        _require_read_committed()
        row = _locked_system(system_id)
        if row is None or row.revision != expected_revision:
            raise ValidationError(SYSTEM_CHANGED)
        if code is not None and normalise_code(code) != row.code:
            raise ValidationError({"code": CODE_FIXED})
        before = _system_state(row)
        for name, value in values.items():
            setattr(row, name, value)
        row.full_clean(validate_constraints=False)
        if _system_state(row) == before:
            raise ValidationError(NO_CHANGE)
        row.revision += 1
        save_unique(row)
        record_event(
            actor=current,
            action="externalsystem.updated",
            obj=row,
            before=before,
            after=_system_state(row),
            reason=note,
        )
        return row
