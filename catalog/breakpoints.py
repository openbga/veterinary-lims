"""The laboratory's antimicrobial susceptibility breakpoints: changes, the row that applies to an
isolate, and how a measured value is interpreted.

Changes follow catalog.services: the acting account is held and its role checked again, the record
locked and its revision rechecked, and an attributed audit event written in the same transaction.
A breakpoint is never changed: it is added, or ended with a reason. An organism group's name,
members and status change with a reason.

Which breakpoint applies (`applicable`): the rows in use for the measure, the subject's species,
the drug and an organism group that lists the isolate's identification. A row for the body site
(the type of the received specimen the isolate came from) is used before a row for every site.
Two rows that apply equally give no interpretation and say so, as does no row.

How a value is interpreted (`interpret`): for an MIC, susceptible at or below the susceptible
limit and resistant at or above the resistant limit; for a zone diameter, susceptible at or
above the susceptible limit and resistant at or below the resistant limit. A value between the
limits takes the row's category between them, or none. A value given with a qualifier (≤ 0.25,
> 8) is interpreted only when every value it allows falls in one category.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from animals.services import normalise_code
from core.audit import record_event
from core.constraints import save_unique
from jobs.locks import share_lock

from .breakpoint_models import Breakpoint, Interpretation, Measure, Middle, OrganismGroup
from .services import NO_CHANGE, _held_keeper, _reason

GROUP_CHANGED = "This organism group changed. Reload and review the current record."
BREAKPOINT_CHANGED = "This breakpoint changed. Reload and review the current record."
ALREADY_ENDED = "This breakpoint has already ended."
GROUP_FIELDS = ("name", "is_active")

NO_IDENTIFICATION = "No interpretation: the isolate has no identification yet."
NO_BREAKPOINT = "No interpretation: no breakpoint in use for this species, organism and drug."
TWO_BREAKPOINTS = (
    "No interpretation: more than one breakpoint in use applies. Ask a supervisor to end one."
)
SPANS = "No interpretation: the qualified value spans more than one category."
BETWEEN = "No interpretation: the breakpoint gives no category between its limits."
ABOVE_ONLY = "No interpretation: the breakpoint gives only a susceptible limit."

# Qualifiers a measured value may be given with, as typed and as kept.
QUALIFIERS = {"<=": "≤", "≤": "≤", "<": "<", ">=": "≥", "≥": "≥", ">": ">"}
AT_MOST, BELOW, AT_LEAST, ABOVE = "≤", "<", "≥", ">"


# --- Organism groups -----------------------------------------------------------------------------


def _members(members):
    ids = sorted({getattr(member, "pk", member) for member in members or ()})
    if any(type(pk) is not int for pk in ids):
        raise ValidationError({"members": "Choose identifications from the list."})
    return ids


def _group_state(group, members):
    return {
        "code": group.code,
        "name": group.name,
        "is_active": group.is_active,
        "revision": group.revision,
        "members": members,
    }


def _state(row):
    """What the history keeps of a breakpoint, limits as typed."""
    return {
        "measure": row.measure,
        "species": row.species_id,
        "organism_group": row.organism_group_id,
        "drug": row.drug_id,
        "body_site": row.body_site_id,
        "susceptible": format(row.susceptible, "f"),
        "resistant": None if row.resistant is None else format(row.resistant, "f"),
        "middle": row.middle,
        "document": row.document,
        "edition": row.edition,
        "is_demo": row.is_demo,
        "is_active": row.is_active,
        "end_reason": row.end_reason,
        "revision": row.revision,
    }


@transaction.atomic
def create_group(*, actor, code, name, members=(), reason=""):
    actor = _held_keeper(actor)
    ids = _members(members)
    group = OrganismGroup(
        code=normalise_code(code), name=(name or "").strip(), created_by=actor, is_active=True
    )
    group.full_clean(exclude=["created_by"])
    save_unique(group)
    group.members.set(ids)
    record_event(
        actor=actor,
        action="organismgroup.created",
        obj=group,
        after=_group_state(group, ids),
        reason=(reason or "").strip(),
    )
    return group


@transaction.atomic
def update_group(*, actor, group_id, expected_revision, reason, name, members, is_active):
    """Change a group's name, members or status. Results already saved keep the group as it was
    when their interpretation was worked."""
    reason = _reason(reason)
    actor = _held_keeper(actor)
    group = OrganismGroup.objects.select_for_update().filter(pk=group_id).first()
    if group is None or group.revision != expected_revision:
        raise ValidationError(GROUP_CHANGED)
    before = _group_state(group, sorted(group.members.values_list("pk", flat=True)))
    ids = _members(members)
    group.name = (name or "").strip()
    group.is_active = bool(is_active)
    group.full_clean(exclude=["created_by"])
    if _group_state(group, ids) == before:
        raise ValidationError(NO_CHANGE)
    group.revision += 1
    save_unique(group)
    group.members.set(ids)
    record_event(
        actor=actor,
        action="organismgroup.updated",
        obj=group,
        before=before,
        after=_group_state(group, ids),
        reason=reason,
    )
    return group


# --- Breakpoints ---------------------------------------------------------------------------------


@transaction.atomic
def create_breakpoint(
    *,
    actor,
    measure,
    species,
    organism_group,
    drug,
    susceptible,
    document,
    edition,
    resistant=None,
    middle="",
    body_site=None,
    demo=False,
    reason="",
):
    actor = _held_keeper(actor)
    if type(demo) is not bool:
        raise ValidationError({"demo": "Say yes or no."})
    for name, value in (("susceptible", susceptible), ("resistant", resistant)):
        if value is not None and not isinstance(value, Decimal):
            raise ValidationError({name: "Give the limit as a decimal number."})
    if not OrganismGroup.objects.filter(
        pk=getattr(organism_group, "pk", organism_group), is_active=True
    ).exists():
        raise ValidationError({"organism_group": "Choose an active organism group."})
    row = Breakpoint(
        measure=measure,
        species_id=getattr(species, "pk", species),
        organism_group_id=getattr(organism_group, "pk", organism_group),
        drug_id=getattr(drug, "pk", drug),
        body_site_id=getattr(body_site, "pk", body_site),
        susceptible=susceptible,
        resistant=resistant,
        middle=middle or "",
        document=(document or "").strip(),
        edition=(edition or "").strip(),
        is_demo=demo,
        created_by=actor,
    )
    row.full_clean(exclude=["created_by"])
    save_unique(row)
    record_event(
        actor=actor,
        action="breakpoint.created",
        obj=row,
        after=_state(row),
        reason=(reason or "").strip(),
    )
    return row


@transaction.atomic
def end_breakpoint(*, actor, breakpoint_id, expected_revision, reason):
    """End a breakpoint: results already saved keep their copy of it; it applies to none after."""
    reason = _reason(reason)
    actor = _held_keeper(actor)
    row = Breakpoint.objects.select_for_update().filter(pk=breakpoint_id).first()
    if row is None or row.revision != expected_revision:
        raise ValidationError(BREAKPOINT_CHANGED)
    if not row.is_active:
        raise ValidationError(ALREADY_ENDED)
    before = _state(row)
    row.is_active = False
    row.end_reason = reason
    row.ended_by = actor
    row.ended_at = timezone.now()
    row.revision += 1
    row.save(update_fields=["is_active", "end_reason", "ended_by", "ended_at", "revision"])
    record_event(
        actor=actor,
        action="breakpoint.ended",
        obj=row,
        before=before,
        after=_state(row),
        reason=reason,
    )
    return row


# --- Which breakpoint applies --------------------------------------------------------------------


def applicable(*, measure, species_id, drug_id, identification_id, site_id, lock=False):
    """(Breakpoint, "") for the one row that applies, or (None, why none applies). With `lock`,
    the rows considered and their groups are held FOR SHARE until the transaction ends, so that
    ending a row or changing a group waits for the save that used it."""
    if identification_id is None:
        return None, NO_IDENTIFICATION
    groups = OrganismGroup.objects.filter(is_active=True, members=identification_id)
    rows = Breakpoint.objects.filter(
        is_active=True,
        measure=measure,
        species_id=species_id,
        drug_id=drug_id,
        organism_group__in=groups,
    ).filter(Q(body_site__isnull=True) | Q(body_site_id=site_id))
    if lock:
        share_lock(OrganismGroup, groups.values_list("pk", flat=True))
        share_lock(Breakpoint, rows.values_list("pk", flat=True))
    found = list(rows.select_related("organism_group", "body_site"))
    for specific in (True, False):
        matched = [row for row in found if (row.body_site_id is not None) == specific]
        if len(matched) > 1:
            return None, TWO_BREAKPOINTS
        if matched:
            return matched[0], ""
    return None, NO_BREAKPOINT


# --- Interpretation ------------------------------------------------------------------------------


def _category(row, value):
    """The category of an exact value under `row`, or (NONE, why)."""
    mic = row.measure == Measure.MIC
    susceptible = value <= row.susceptible if mic else value >= row.susceptible
    if susceptible:
        return Interpretation.SUSCEPTIBLE, ""
    if row.resistant is None:
        return Interpretation.NONE, ABOVE_ONLY
    resistant = value >= row.resistant if mic else value <= row.resistant
    if resistant:
        return Interpretation.RESISTANT, ""
    if row.middle == Middle.NONE:
        return Interpretation.NONE, BETWEEN
    return Interpretation(row.middle), ""


def interpret(row, qualifier, value):
    """(Interpretation, note) for a measured `value` (a Decimal) with its kept qualifier."""
    if not qualifier:
        return _category(row, value)
    mic = row.measure == Measure.MIC
    lower = qualifier in (AT_MOST, BELOW)  # the true value is at or below the one given
    # The category every allowed value shares: the end of the scale the qualifier opens towards,
    # and the given value itself, which bounds the rest (categories are ordered along the scale).
    extreme = Interpretation.SUSCEPTIBLE if lower == mic else Interpretation.RESISTANT
    at_value, _ = _category(row, value)
    if at_value == extreme and (extreme == Interpretation.SUSCEPTIBLE or row.resistant is not None):
        return extreme, ""
    return Interpretation.NONE, SPANS


def copy(row):
    """What a result keeps of the breakpoint it was interpreted with."""
    return {
        "id": row.pk,
        "revision": row.revision,
        "document": row.document,
        "edition": row.edition,
        "group": {"code": row.organism_group.code, "name": row.organism_group.name},
        "body_site": row.body_site.name if row.body_site_id else "",
        "susceptible": format(row.susceptible, "f"),
        "resistant": "" if row.resistant is None else format(row.resistant, "f"),
        "middle": row.middle,
        "is_demo": row.is_demo,
    }


def describe(copy):
    """A breakpoint copy as one line: its limits, organism group, site and source."""
    site = f" · {copy['body_site']}" if copy["body_site"] else ""
    limits = f"S {copy['susceptible']}"
    if copy["resistant"]:
        limits += f", R {copy['resistant']}"
    demo = " (demonstration values)" if copy["is_demo"] else ""
    return f"{copy['group']['name']}{site} · {limits} · {copy['document']}, {copy['edition']}{demo}"
