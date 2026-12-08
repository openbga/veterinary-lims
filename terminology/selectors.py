"""Reads of the code maps that other apps and the pages share.

`code_for` is the one question a message built later asks (the export outbox, a results message):
for this local record on this day, which code in this system? It returns the map, whose `code`,
`display` and `system_release` the message records, or None. `unmapped` is the list of the
laboratory's records with no map of a system in use today or later.

These read; they check no role and lock nothing. A page checks its reader
(terminology.permissions.require_map_reader) before it shows what they return; a message built
inside a release reads with the release's own authority.
"""

from dataclasses import dataclass
from datetime import date, datetime

from django.db.models import Q

from .local_codes import LISTED_KINDS, LocalRecord, local_key, local_records
from .models import CodeMap, LocalKind
from .services import same_system, system_name, today


def _on(on):
    if isinstance(on, datetime) or not isinstance(on, date):
        raise TypeError("Give the day as a date.")
    return on


def code_for(local_kind, local_code, *, system, on):
    """The code map in use on day `on` (a date) for the laboratory's record of `local_kind` (a
    terminology.models.LocalKind value) with `local_code` (terminology.local_codes.local_code,
    or local_key(record) for a record in hand), in code system `system` (compared without regard
    to capitals or spacing), or None when there is none.

    The map's `code`, `display` and `system_release` are what a message writes and records. At
    most one map of a record and a system is in use on a day (terminology.services, and the
    database); were that rule ever bypassed, the one that started last, then the newest, is
    returned, so the answer is still one map."""
    kind = LocalKind(local_kind)
    on = _on(on)
    return (
        same_system(
            CodeMap.objects.filter(
                Q(valid_to__isnull=True) | Q(valid_to__gt=on),
                local_kind=kind,
                local_code=local_code,
                valid_from__lte=on,
            ),
            system_name(system),
        )
        .order_by("-valid_from", "-pk")
        .first()
    )


def code_for_record(record, *, system, on):
    """code_for of a Species, Breed, SpecimenType, Test, Component, Unit or ChoiceValue in hand
    (terminology.local_codes.local_key); None for a breed with no code."""
    key = local_key(record)
    return code_for(*key, system=system, on=on) if key is not None else None


def systems_in_use():
    """The code systems the laboratory's maps name, each once (the first spelling saved), by
    name."""
    seen = {}
    for system in CodeMap.objects.order_by("system", "pk").values_list("system", flat=True):
        seen.setdefault(system.casefold(), system)
    return sorted(seen.values(), key=str.casefold)


@dataclass(frozen=True)
class Unmapped:
    record: LocalRecord
    # "no_code": a breed without a code, which cannot be mapped until it has one;
    # "ended": every map it had has ended; "never": it has had none.
    why: str


def unmapped(local_kind, *, system, include_retired=False, day=None):
    """The laboratory's records of `local_kind` (one of local_codes.LISTED_KINDS; organisms have
    no list yet) that have no map in `system` in use on `day` (the laboratory's today by default)
    or starting later: active records only unless `include_retired`. Reads the records through
    the selectors of animals and catalog; locks nothing."""
    kind = LocalKind(local_kind)
    if kind not in LISTED_KINDS:
        return []
    if not isinstance(include_retired, bool):
        raise TypeError("include_retired is True or False.")
    day = _on(day) if day is not None else today()
    maps = same_system(CodeMap.objects.filter(local_kind=kind), system_name(system))
    rows = list(maps.values_list("local_code", "valid_from", "valid_to"))
    # In use on the day or starting later, and in use on some day at all (not withdrawn).
    current = {code for code, start, end in rows if end is None or (end > day and end > start)}
    earlier = {code for code, _, _ in rows}
    found = []
    for record in local_records(kind, include_retired=include_retired):
        if not record.local_code:
            found.append(Unmapped(record, "no_code"))
        elif record.local_code not in current:
            found.append(Unmapped(record, "ended" if record.local_code in earlier else "never"))
    return found
