"""Reads of the code maps that other apps and the pages share.

`code_for` is the one question a message built later asks (the export outbox, a results message):
for this local record on this day, which code in this system? It returns the map, whose `code`,
`display` and `system_release` the message records, or None. `unmapped` is the list of the
laboratory's records with no map of a system in use today or later.

These read; they check no role and lock nothing. A page checks its reader
(terminology.permissions.require_map_reader) before it shows what they return; a message built
inside a release reads with the release's own authority.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from django.db.models import Q
from django.db.models.functions import Lower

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
    return (
        _active_maps(system, on)
        .filter(local_kind=kind, local_code=local_code)
        .order_by("-valid_from", "-pk")
        .first()
    )


def _active_maps(system, on):
    on = _on(on)
    return same_system(
        CodeMap.objects.filter(Q(valid_to__isnull=True) | Q(valid_to__gt=on), valid_from__lte=on),
        system_name(system),
    )


def codes_for(keys, *, system, on):
    """The same answer as code_for for each (kind, local code), in one query per system.
    A key with no current map is absent. Keep the database's ordering and comparison of
    system names, including for a release with many component codes.
    """
    maps = _active_maps(system, on)
    codes = defaultdict(set)
    for kind, code in keys:
        codes[LocalKind(kind)].add(code)
    if not codes:
        return {}
    matches = Q()
    for kind, local_codes in codes.items():
        matches |= Q(local_kind=kind, local_code__in=local_codes)
    rows = (
        maps.filter(matches)
        .order_by("local_kind", "local_code", "-valid_from", "-pk")
        .distinct("local_kind", "local_code")
    )
    return {(row.local_kind, row.local_code): row for row in rows}


def code_for_record(record, *, system, on):
    """code_for of a Species, Breed, SpecimenType, Test, Component, Unit or ChoiceValue in hand
    (terminology.local_codes.local_key); None for a breed with no code."""
    key = local_key(record)
    return code_for(*key, system=system, on=on) if key is not None else None


def systems_in_use():
    """The code systems the laboratory's maps name, each once (the first spelling saved), by
    name."""
    first_spellings = (
        CodeMap.objects.annotate(system_key=Lower("system"))
        .order_by("system_key", "pk")
        .distinct("system_key")
        .values_list("system_key", "system")
    )
    return sorted((system for _, system in first_spellings), key=str.casefold)


@dataclass(frozen=True)
class Unmapped:
    record: LocalRecord
    # "no_code": a breed without a code, which cannot be mapped until it has one;
    # "ended": every map it had in use has ended; "never": none was ever in use (withdrawn ones
    # before they applied do not count).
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
    # A map withdrawn before it applied (its end is its first day) was in use on no day: a record
    # whose only maps were withdrawn has never been mapped.
    applied = [(code, end) for code, start, end in rows if end is None or end > start]
    # In use on the day or starting later.
    current = {code for code, end in applied if end is None or end > day}
    earlier = {code for code, _ in applied}
    found = []
    for record in local_records(kind, include_retired=include_retired):
        if not record.local_code:
            found.append(Unmapped(record, "no_code"))
        elif record.local_code not in current:
            found.append(Unmapped(record, "ended" if record.local_code in earlier else "never"))
    return found
