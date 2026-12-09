"""Changes to the code maps: adding a map, correcting it and ending it. Each change holds the acting
account and checks its role on that reading, takes the lock of the map's key, rechecks the map's
revision, and records an attributed audit event in the same transaction. Nothing deletes a map:
ending is the only way one stops applying.

The map's key is (kind, local code, system), systems compared without regard to capitals. At most
one map of a key is in use on any day: a map is in use from its first day (`valid_from`) until the
day before its end (`valid_to`, the first day it no longer applies), and a map whose end is its
first day was withdrawn before it applied and is in use on no day. Adding a map, or moving an end
later, is refused when another map of the key would then be in use on one of the same days. The
check reads the key's maps holding the key's lock, a transaction-level advisory lock (KEY_LOCK,
the key's bucket as the second key), because there is no row to lock: a map points
at a code, not at a record, and may be added before the record exists. The database repeats the
check under the same lock (migration 0001), so two people saving overlapping maps at once are
decided one after the other and the second is refused.

Ends. An end given to a saved map, or moved, is today or later, by the laboratory's day
(`today`), never earlier: a map is not ended on a day already past. An end moves only while it has
not been reached and is never removed. A new map may have both days in the past (loading the
laboratory's earlier maps): it adds an answer for those days. A correction of a map's code,
display text, release or note applies to every day it is in use, days already past included: it
puts right a mistake. To change the code from a later day only, end the map and add another.
The database, which has only the UTC date, refuses the same ends conservatively, up to a day
earlier (migration 0001); this module is the exact rule and turns that refusal into a message.

Lock order, the same in every change of this app: (1) the acting account
(accounts.acting.hold_actor); (2) the advisory locks of the keys' buckets (at most KEY_BUCKETS),
in ascending order, each once; (3) the map rows changed, FOR UPDATE, ascending id. Nothing of
animals or catalog is locked: the local record is not read to decide anything. The import
(terminology.importing) takes (1) and the buckets of every key of its file at (2) before its first
row, so the rows' own changes take nothing out of order.

The checks read under the key's lock, which is sound only when each statement sees what the
previous holder committed: every change refuses at an isolation stricter than READ COMMITTED (the
rule of core.preferences), and so does the database.
"""

import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Value
from django.db.models.functions import Lower
from django.utils import timezone

from accounts.acting import hold_actor
from core.audit import record_event, snapshot
from core.constraints import save_unique
from core.preferences import WRITABLE_ISOLATION

from .local_codes import clean_kind, clean_local_code
from .models import CODE_MAX, DISPLAY_MAX, NOTE_MAX, RELEASE_MAX, SYSTEM_MAX, CodeMap, LocalKind
from .permissions import require_map_keeper

# The advisory lock namespace of the map keys (PostgreSQL's two-key form; accounts.acting and the
# other apps use 19553 to 19561). The second key is the key's bucket: the low bits of PostgreSQL's
# hashtext of (kind, local code, lower-cased system), so the services and the database's trigger
# compute the same one. A fixed number of buckets bounds the locks one transaction holds whatever
# a file's size (advisory locks share the server's lock table); keys of one bucket only wait for
# each other.
KEY_LOCK = 19580
KEY_BUCKETS = 16
KEY_SQL = f"(hashtext({{kind}} || '|' || {{code}} || '|' || lower({{system}})) & {KEY_BUCKETS - 1})"

# Systems the forms suggest. A system typed with other capitals or spacing is saved as written
# here; any other system is saved as the laboratory writes it.
KNOWN_SYSTEMS = ("LOINC", "SNOMED CT", "UCUM")
# The demonstration seed's invented system: named as one wherever a map of it is shown.
DEMO_SYSTEM = "Demonstration code system (invented)"
DEMO_MARK = "Demonstration value"

UPDATE_FIELDS = ("code", "display", "system_release", "note", "valid_to")
MAP_CHANGED = "This code map changed. Reload and review the current record."
NO_CHANGE = "Change at least one detail before saving."
OVERLAP = (
    "{record} already has a map in {system} in use on some of these days: {other}. End that map "
    "first, or choose other days."
)
ENDS_BEFORE = "The end must be after the first day in use."
END_PAST = "An end is today or later: a map is not ended on a day already past."
END_BEFORE_START = "The end cannot be before the first day in use ({day})."
ALREADY_ENDED = "This map has ended. Its end no longer changes."
END_REMOVED = "An end, once given, is never removed."
END_NEAR = (
    "This end is within a day of the database's date, so it may already have been reached in "
    "another time zone and can no longer be moved. Leave it as it is."
)
END_TOO_EARLY = (
    "The database's date is ahead of the laboratory's, and an end is not set earlier than the "
    "database's yesterday. Choose a later day."
)
FIXED = (
    "What a map points at (the kind of record, the local code and the code system) and its first "
    "day never change once saved. End it and add another."
)
ISOLATION = (
    "Code maps are saved only at READ COMMITTED isolation: at a stricter level the check for "
    "another map in use on the same days reads a snapshot taken before the key's lock, and could "
    "miss one saved meanwhile."
)
DAY_REQUIRED = "Give the first day the map applies."
REASON_REQUIRED = "A reason is required."
LENGTHS = {
    "system": SYSTEM_MAX,
    "code": CODE_MAX,
    "display": DISPLAY_MAX,
    "system_release": RELEASE_MAX,
    "note": NOTE_MAX,
}


def today():
    """The laboratory's day now: the date in the deployment's TIME_ZONE setting, whatever zone is
    active on the thread. Every default, end check and "in use" decision of this app reads it."""
    return timezone.now().astimezone(ZoneInfo(settings.TIME_ZONE)).date()


def system_name(text):
    """A code system as it is saved: spaces around it removed and runs of spaces inside made one,
    and a known system (KNOWN_SYSTEMS) written as listed whatever its capitals. Any other system
    is kept as written: capitals are ignored only when systems are compared."""
    if not isinstance(text, str):
        raise ValidationError({"system": "Give the code system."})
    text = re.sub(r"\s+", " ", text).strip()
    for known in KNOWN_SYSTEMS:
        if text.casefold() == known.casefold():
            return known
    return text


def _text(value, name):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{name} is text.")
    return value.strip()


def _day(value, name, *, required):
    if value is None:
        if required:
            raise ValidationError({name: DAY_REQUIRED})
        return None
    if isinstance(value, datetime) or not isinstance(value, date):
        raise TypeError(f"{name} is a date.")
    return value


def _require_read_committed():
    """Refuse the change at an isolation stricter than READ COMMITTED (see the module
    docstring). The database refuses the same."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


def _held_keeper(actor):
    """Step 1: the acting account held until the transaction ends, and its role checked again on
    that reading: a role taken away while the change waited refuses the change."""
    require_map_keeper(actor)  # who asks, before anything is locked
    current = hold_actor(actor)
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require_map_keeper(current)
    return current


def hold_keys(keys):
    """Step 2: the advisory locks of the buckets of these map keys, (kind, local code, system)
    each, in ascending order, each once, until the transaction ends: never more than KEY_BUCKETS
    locks, however many keys. A lock this transaction holds already is taken again without
    waiting."""
    if not connection.in_atomic_block:
        raise RuntimeError("A map key is locked for a transaction; open one first.")
    keys = list(keys)
    if not keys:
        return
    expression = KEY_SQL.format(kind="k.kind", code="k.code", system="k.system")
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT DISTINCT {expression} AS key FROM unnest(%s::text[], %s::text[], %s::text[]) "
            "AS k(kind, code, system) ORDER BY key",
            [[k for k, _, _ in keys], [c for _, c, _ in keys], [s for _, _, s in keys]],
        )
        hashes = [row[0] for row in cursor.fetchall()]
        for key in hashes:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [KEY_LOCK, key])


def map_state(code_map):
    """What the audit records of a map: its fields, and whether it is a demonstration value."""
    return {**snapshot(code_map), "is_demo": code_map.is_demo}


def in_use_on(code_map, day):
    return code_map.valid_from <= day and (code_map.valid_to is None or day < code_map.valid_to)


def status(code_map, day=None):
    """("scheduled" | "in_use" | "ended", label) on `day` (the laboratory's today by default)."""
    day = day or today()
    if code_map.valid_to is not None and code_map.valid_to <= code_map.valid_from:
        return "ended", "Never in use"
    if code_map.valid_from > day:
        return "scheduled", "Not yet in use"
    if code_map.valid_to is not None and code_map.valid_to <= day:
        return "ended", "Ended"
    return "in_use", "In use"


def days_label(code_map):
    days = f"from {code_map.valid_from:%Y-%m-%d}"
    if code_map.valid_to:
        days += f" until {code_map.valid_to:%Y-%m-%d}"
    return days


def describe(code_map):
    """One line naming a map, for messages: its code, display text and days, marked when it is a
    demonstration value."""
    text = code_map.code
    if code_map.display:
        text += f" ({code_map.display})"
    if code_map.is_demo:
        text += f" [{DEMO_MARK}]"
    return f"{text}, {days_label(code_map)}"


def _never_in_use(code_map):
    return code_map.valid_to is not None and code_map.valid_to <= code_map.valid_from


def overlaps(a, b):
    """Whether maps `a` and `b` are in use on some same day (their keys are the caller's)."""
    if _never_in_use(a) or _never_in_use(b):
        return False
    return (b.valid_to is None or a.valid_from < b.valid_to) and (
        a.valid_to is None or b.valid_from < a.valid_to
    )


def same_system(queryset, system):
    """`queryset` of maps narrowed to `system`, compared as the database's rules compare it:
    lower(system), PostgreSQL's, on both sides."""
    return queryset.alias(system_key=Lower("system")).filter(system_key=Lower(Value(system)))


def key_maps(local_kind, local_code, system):
    """Every map of a key, systems compared without regard to capitals, by first day."""
    return same_system(
        CodeMap.objects.filter(local_kind=local_kind, local_code=local_code), system
    ).order_by("valid_from", "pk")


def _refuse_overlap(code_map):
    """Refuse `code_map` when another map of its key is in use on one of its days. Call it
    holding the key's lock."""
    for other in key_maps(code_map.local_kind, code_map.local_code, code_map.system).exclude(
        pk=code_map.pk
    ):
        if overlaps(code_map, other):
            raise ValidationError(
                OVERLAP.format(
                    record=f"{LocalKind(code_map.local_kind).label} {code_map.local_code}",
                    system=other.system,
                    other=describe(other),
                )
            )


def _check_lengths(values):
    for name, value in values.items():
        if name in LENGTHS and len(value) > LENGTHS[name]:
            raise ValidationError(
                {name: f"Use {LENGTHS[name]} characters or fewer (this has {len(value)})."}
            )


@transaction.atomic
def create_map(
    *,
    actor,
    local_kind,
    local_code,
    system,
    code,
    valid_from,
    display="",
    system_release="",
    valid_to=None,
    note="",
    reason="",
    is_demo=False,
):
    """Add a code map: from `valid_from` (a date), the laboratory's record of `local_kind` with
    `local_code` (terminology.local_codes) is written as `code` in `system`, with the system's
    `display` text and `system_release`, until `valid_to` (a date after `valid_from`, the first
    day it no longer applies; None for no end). The record need not exist yet, and may be
    retired. Refused when another map of the same record and system is in use on one of the same
    days. `is_demo` marks the demonstration seed's invented maps; only the seed sets it.

    Locks: the acting account; the key's advisory lock."""
    actor = _held_keeper(actor)
    _require_read_committed()
    if not isinstance(is_demo, bool):
        raise TypeError("is_demo is True or False.")
    kind = clean_kind(local_kind)
    values = {
        "system": system_name(system),
        "code": _text(code, "code"),
        "display": _text(display, "display"),
        "system_release": _text(system_release, "system_release"),
        "note": _text(note, "note"),
    }
    local = clean_local_code(kind, local_code)
    valid_from = _day(valid_from, "valid_from", required=True)
    valid_to = _day(valid_to, "valid_to", required=False)
    if valid_to is not None and valid_to <= valid_from:
        raise ValidationError({"valid_to": ENDS_BEFORE})
    _check_lengths(values)
    code_map = CodeMap(
        local_kind=kind,
        local_code=local,
        valid_from=valid_from,
        valid_to=valid_to,
        is_demo=is_demo,
        created_by=actor,
        **values,
    )
    code_map.full_clean(exclude=["created_by"], validate_constraints=False)
    hold_keys([(code_map.local_kind, code_map.local_code, code_map.system)])
    _refuse_overlap(code_map)
    save_unique(code_map)
    record_event(
        actor=actor,
        action="codemap.created",
        obj=code_map,
        after=map_state(code_map),
        reason=_text(reason, "reason"),
    )
    return code_map


@transaction.atomic
def update_map(*, actor, map_id, expected_revision, reason, **data):
    """Correct a map's code, display text, release or note, or give or move its end
    (`valid_to`). An end is today or later and on or after the first day (equal to it: the map is
    withdrawn before it applied); it moves only while it has not been reached and is never
    removed. Moving it later is refused when another map of the record and system would then be
    in use on one of the same days. What the map points at and its first day never change.

    Locks: the acting account; the map key's advisory lock; the map FOR UPDATE."""
    require_map_keeper(actor)  # who asks, before the reason and before anything is locked
    if set(data) - set(UPDATE_FIELDS):
        raise ValidationError(FIXED)
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
        raise TypeError("expected_revision is a whole number.")
    if isinstance(map_id, bool) or not isinstance(map_id, int):
        raise TypeError("map_id is a code map's id.")
    reason = _text(reason, "reason")
    if not reason:
        raise ValidationError({"reason": REASON_REQUIRED})
    actor = _held_keeper(actor)
    _require_read_committed()
    # What a map points at never changes (the database refuses it), so its key read before the
    # lock is the key it has under the lock.
    key = (
        CodeMap.objects.filter(pk=map_id).values_list("local_kind", "local_code", "system").first()
    )
    if key is None:
        raise CodeMap.DoesNotExist("No such code map.")
    hold_keys([key])
    code_map = CodeMap.objects.select_for_update().get(pk=map_id)
    if code_map.revision != expected_revision:
        raise ValidationError(MAP_CHANGED)
    before = map_state(code_map)
    changes = {
        name: _text(data[name], name)
        for name in ("code", "display", "system_release", "note")
        if name in data
    }
    _check_lengths(changes)
    for name, value in changes.items():
        setattr(code_map, name, value)
    if "valid_to" in data:
        end = _day(data["valid_to"], "valid_to", required=False)
        if end != code_map.valid_to:
            day = today()
            if code_map.valid_to is not None and code_map.valid_to <= day:
                raise ValidationError({"valid_to": ALREADY_ENDED})
            if end is None:
                raise ValidationError({"valid_to": END_REMOVED})
            if end < day:
                raise ValidationError({"valid_to": END_PAST})
            if end < code_map.valid_from:
                raise ValidationError(
                    {"valid_to": END_BEFORE_START.format(day=f"{code_map.valid_from:%Y-%m-%d}")}
                )
            code_map.valid_to = end
    code_map.full_clean(exclude=["created_by"], validate_constraints=False)
    if map_state(code_map) == before:
        raise ValidationError(NO_CHANGE)
    _refuse_overlap(code_map)
    code_map.revision += 1
    try:
        with transaction.atomic():
            code_map.save(update_fields=[*UPDATE_FIELDS, "revision"])
    except IntegrityError as exc:
        # The database has only the UTC date, within a day of the laboratory's: it refuses an end
        # it cannot be sure is not past, or a move of one that may have been reached. This
        # module's rule is exact; such a refusal reaches the person as a message.
        if code_map.valid_to != (before["valid_to"] and date.fromisoformat(before["valid_to"])):
            moved = before["valid_to"] is not None and "no longer moves" in str(exc)
            raise ValidationError({"valid_to": END_NEAR if moved else END_TOO_EARLY}) from None
        raise
    record_event(
        actor=actor,
        action="codemap.updated",
        obj=code_map,
        before=before,
        after=map_state(code_map),
        reason=reason,
    )
    return code_map
