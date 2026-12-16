"""Changes to the laboratory's sections, specimen types and units. Each change holds the acting
account, checks its role on that reading, locks the record, rechecks its revision and records an
attributed audit event in the same transaction. A code never changes once saved; a record is
retired, never deleted (the database refuses both: migration 0002).

Lock order: the acting account (accounts.acting.hold_actor), then a section's lead when the change
names one (clients.services.hold_owners: the account FOR NO KEY UPDATE and its roles FOR KEY
SHARE, so deactivating the account or taking its role waits for the change), then the record.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.acting import hold_actor
from animals.services import normalise_code
from clients.services import hold_owners
from core.audit import record_event, snapshot
from core.constraints import save_unique

from .models import Section, SpecimenType, Unit
from .permissions import LEAD_ROLE, require_catalog_keeper

SECTION_FIELDS = ("name", "lead", "is_active")
SPECIMEN_TYPE_FIELDS = ("name", "container", "coolant", "divisible", "is_active")
UNIT_FIELDS = ("symbol", "ucum_code", "description", "is_active")
# Text fields saved without the spaces around them; nothing else about them changes (a unit's
# symbol keeps its capitals, micro sign and superscripts as typed).
STRIPPED = {
    Section: ("name",),
    SpecimenType: ("name", "container"),
    Unit: ("symbol", "ucum_code", "description"),
}
SECTION_CHANGED = "This section changed. Reload and review the current record."
SPECIMEN_TYPE_CHANGED = "This specimen type changed. Reload and review the current record."
UNIT_CHANGED = "This unit changed. Reload and review the current record."
CHANGED = {Section: SECTION_CHANGED, SpecimenType: SPECIMEN_TYPE_CHANGED, Unit: UNIT_CHANGED}
NO_CHANGE = "Change at least one detail before saving."
CODE_FIXED = "A code never changes once saved."
LEAD_REFUSED = "Choose an active account with the Laboratory supervisor or Administrator role."


def _reason(reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _strip(obj):
    for name in STRIPPED[type(obj)]:
        setattr(obj, name, (getattr(obj, name) or "").strip())


def _held_keeper(actor):
    """The acting account held until the transaction ends, and its role checked again on that
    reading: a role taken away while the change waited for it refuses the change."""
    require_catalog_keeper(actor)  # who asks, before anything is locked
    current = hold_actor(actor)
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require_catalog_keeper(current)
    return current


def _held_lead(lead):
    """The account named as a section's lead, held until the transaction ends, as it stands now;
    None for none. Whether it may lead is decided by the caller (_check_lead), which keeps a lead
    a section has already."""
    if lead is None:
        return None, set()
    return hold_owners([lead])[lead.pk]


def _check_lead(current, roles):
    if current is None or not (
        current.is_active and current.client_id is None and LEAD_ROLE in roles
    ):
        raise ValidationError({"lead": LEAD_REFUSED})
    return current


def _create(model, actor, action, values, reason):
    obj = model(**values)
    obj.code = normalise_code(obj.code)
    _strip(obj)
    obj.full_clean()
    save_unique(obj)
    record_event(
        actor=actor, action=action, obj=obj, after=snapshot(obj), reason=(reason or "").strip()
    )
    return obj


def _update(model, actor, pk, expected_revision, fields, data, action, reason, check=None):
    """Lock the record, recheck its revision, apply `data` to `fields`, refuse a code change and a
    save that changes nothing, then save and audit. `check(obj, before)` decides anything that
    depends on the record as locked."""
    obj = model.objects.select_for_update().get(pk=pk)
    if obj.revision != expected_revision:
        raise ValidationError(CHANGED[model])
    if "code" in data and normalise_code(data["code"]) != obj.code:
        raise ValidationError({"code": CODE_FIXED})
    before = snapshot(obj)
    for name in fields:
        if name in data:
            setattr(obj, name, data[name])
    _strip(obj)
    obj.full_clean()
    if snapshot(obj) == before:
        raise ValidationError(NO_CHANGE)
    if check is not None:
        check(obj, before)
    obj.revision += 1
    save_unique(obj)
    record_event(
        actor=actor, action=action, obj=obj, before=before, after=snapshot(obj), reason=reason
    )
    return obj


@transaction.atomic
def create_section(*, actor, code, name, lead=None, reason=""):
    actor = _held_keeper(actor)
    if lead is not None:
        lead = _check_lead(*_held_lead(lead))
    values = {"code": code, "name": name, "lead": lead}
    return _create(Section, actor, "section.created", values, reason)


@transaction.atomic
def update_section(*, actor, section_id, expected_revision, reason, **data):
    """Change a section's name, lead or status. Its code never changes. A new lead must hold the
    supervisor role now; a lead the section has already stays when other details change."""
    require_catalog_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    actor = _held_keeper(actor)
    held = _held_lead(data.get("lead"))

    def check(section, before):
        if section.lead_id is not None and section.lead_id != before["lead"]:
            _check_lead(*held)

    return _update(
        Section,
        actor,
        section_id,
        expected_revision,
        SECTION_FIELDS,
        data,
        "section.updated",
        reason,
        check,
    )


@transaction.atomic
def create_specimen_type(
    *, actor, code, name, container="", coolant, divisible=False, is_active=True, reason=""
):
    actor = _held_keeper(actor)
    values = {
        "code": code,
        "name": name,
        "container": container,
        "coolant": coolant,
        "divisible": divisible,
        "is_active": is_active,
    }
    return _create(SpecimenType, actor, "specimentype.created", values, reason)


@transaction.atomic
def update_specimen_type(*, actor, specimen_type_id, expected_revision, reason, **data):
    """Change a specimen type's name, container, coolant, whether it can be divided, or status.
    Its code never changes."""
    require_catalog_keeper(actor)
    reason = _reason(reason)
    actor = _held_keeper(actor)
    return _update(
        SpecimenType,
        actor,
        specimen_type_id,
        expected_revision,
        SPECIMEN_TYPE_FIELDS,
        data,
        "specimentype.updated",
        reason,
    )


@transaction.atomic
def create_unit(*, actor, code, symbol, ucum_code="", description="", is_active=True, reason=""):
    actor = _held_keeper(actor)
    values = {
        "code": code,
        "symbol": symbol,
        "ucum_code": ucum_code,
        "description": description,
        "is_active": is_active,
    }
    return _create(Unit, actor, "unit.created", values, reason)


@transaction.atomic
def update_unit(*, actor, unit_id, expected_revision, reason, **data):
    """Change a unit's symbol, UCUM code, description or status. Its code never changes."""
    require_catalog_keeper(actor)
    reason = _reason(reason)
    actor = _held_keeper(actor)
    return _update(
        Unit, actor, unit_id, expected_revision, UNIT_FIELDS, data, "unit.updated", reason
    )
