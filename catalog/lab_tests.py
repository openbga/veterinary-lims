"""Changes to the test catalog: orderable tests and their components. Each change holds the acting
account, checks its role on that reading, locks the records, rechecks the revision and records an
attributed audit event in the same transaction, then freezes the test's next revision when what
the test is changed (catalog.revisions.freeze). A code never changes once saved, nor does a
component's test, kind or choice list; nothing is deleted (the database refuses each: migration
0004).

A test or component that is changed must name active records for anything newly chosen (a section,
species, specimen types, a unit, a choice list); one it names already stays when its other details
change, retired or not, as with sections, specimen types and units.

Lock order: the acting account (accounts.acting.hold_actor), then FOR SHARE the reference records a
change newly chooses (section, species, specimen types, unit, choice list), so retiring one waits
for the change and one retired before is read retired; then the test FOR UPDATE; then the
component. Every change to a component takes its test's lock, so revisions are numbered one at a
time and each freezes the test as the change left it.
"""

import json
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Max
from django.forms.models import model_to_dict

from animals.models import Species
from animals.services import normalise_code
from core.audit import record_event, snapshot
from core.constraints import save_unique
from jobs.locks import share_lock

from .models import (
    DECIMALS_MAX,
    ChoiceList,
    Component,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    Unit,
)
from .permissions import require_catalog_keeper
from .revisions import freeze
from .services import CODE_FIXED, NO_CHANGE, _held_keeper, _reason

TEST_FIELDS = ("name", "section", "turnaround", "submitter_note", "is_active")
TEST_LISTS = ("species", "specimen_types")
COMPONENT_FIELDS = ("name", "unit", "decimals", "order", "is_active")
# Fixed once saved: a change is refused with these messages.
COMPONENT_FIXED = {
    "kind": "A component's result kind never changes once saved. Retire it and add another.",
    "choice_list": "A component's choice list never changes once saved. Change the list's values, "
    "or retire the component and add another.",
}
TEST_CHANGED = "This test changed. Reload and review the current record."
COMPONENT_CHANGED = "This component changed. Reload and review the current record."
TEST_RETIRED = "This test is retired. Reactivate it before adding or reactivating its components."
NEEDS_SPECIMEN_TYPE = "Choose at least one specimen type the test accepts."
NEEDS_SECTION = "Choose the section that performs the test."
RETIRED_CHOICE = "{name} is retired. Choose an active one."


def _test_state(test):
    """What the audit records of a test: its own fields and the ids of its species and specimen
    types, sorted (snapshot() cannot serialize a list of records)."""
    state = json.loads(
        json.dumps(
            model_to_dict(test, fields=("code", *TEST_FIELDS)),
            cls=DjangoJSONEncoder,
        )
    )
    state["species"] = sorted(test.species.values_list("pk", flat=True))
    state["specimen_types"] = sorted(test.specimen_types.values_list("pk", flat=True))
    return state


def _ids(records):
    return sorted({getattr(record, "pk", record) for record in records or () if record is not None})


def _held_active(model, ids, *, field, keep=()):
    """The records of `model` with these ids, held FOR SHARE until the transaction ends and read
    under that lock. Each must be active unless it is in `keep` (ids the record names already).
    Refuses an id that does not exist."""
    ids = _ids(ids)
    share_lock(model, ids)
    found = model.objects.in_bulk(ids)
    if len(found) != len(ids):
        raise ValidationError({field: "Choose from the list."})
    for pk in ids:
        if not found[pk].is_active and pk not in keep:
            raise ValidationError({field: RETIRED_CHOICE.format(name=found[pk])})
    return [found[pk] for pk in ids]


def _held_test(test_id):
    """The test locked FOR UPDATE and read under that lock: its current revision is read from this
    reading (catalog.revisions.freeze), never from one made before the lock was held."""
    return Test.objects.select_for_update().get(pk=test_id)


def whole_number(data, name, message):
    """`data[name]` as a whole number, refusing a fractional one rather than rounding it (an
    IntegerField would truncate 1.5 to 1). None stays None."""
    value = data.get(name)
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return
    try:
        number = Decimal(str(value))
    except InvalidOperation, ValueError:
        raise ValidationError({name: message}) from None
    if isinstance(value, bool) or not number.is_finite() or number != number.to_integral_value():
        raise ValidationError({name: message})
    data[name] = int(number)


WHOLE_DECIMALS = "Give a whole number of decimal places."
WHOLE_ORDER = "Give the print order as a whole number."


def _strip_test(test):
    test.name = (test.name or "").strip()
    test.turnaround = (test.turnaround or "").strip()
    test.submitter_note = (test.submitter_note or "").strip()


def _event_after(state, revision, test):
    """The audit's after-state, with the test revision the change made (or the one in force)."""
    number = revision.number if revision else getattr(test.current_revision, "number", None)
    return {**state, "test_revision": number}


@transaction.atomic
def create_test(
    *,
    actor,
    code,
    name,
    section,
    specimen_types,
    species=(),
    turnaround="",
    submitter_note="",
    reason="",
):
    """Add a test, offered for `species` (none: every species), accepting `specimen_types` (at
    least one). It is saved with revision 1, which lists no components until some are added."""
    species, specimen_types = list(species or ()), list(specimen_types or ())  # read once
    actor = _held_keeper(actor)
    if section is None:
        raise ValidationError({"section": NEEDS_SECTION})
    if not _ids(specimen_types):
        raise ValidationError({"specimen_types": NEEDS_SPECIMEN_TYPE})
    (section,) = _held_active(Section, [section], field="section")
    species = _held_active(Species, species, field="species")
    specimen_types = _held_active(SpecimenType, specimen_types, field="specimen_types")
    test = Test(
        code=normalise_code(code),
        name=name,
        section=section,
        turnaround=turnaround,
        submitter_note=submitter_note,
    )
    _strip_test(test)
    test.full_clean()
    save_unique(test)
    test.species.set(species)
    test.specimen_types.set(specimen_types)
    reason = (reason or "").strip()
    revision = freeze(test, actor=actor, reason=reason)
    test.revision_made = revision
    record_event(
        actor=actor,
        action="test.created",
        obj=test,
        after=_event_after(_test_state(test), revision, test),
        reason=reason,
    )
    return test


@transaction.atomic
def update_test(*, actor, test_id, expected_revision, reason, **data):
    """Change a test's name, section, species, specimen types, turnaround, note or status. Its code
    never changes. A change to what the test is freezes its next revision; retiring or
    reactivating it does not."""
    require_catalog_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    data = {
        **data,
        **{name: list(data[name] or ()) for name in ("species", "specimen_types") if name in data},
    }  # a caller's iterable is read once
    actor = _held_keeper(actor)
    # What the test names now, read before the locks to know which choices are new; read again
    # under the test's lock below, which a change of them would have to wait for.
    named = Test.objects.filter(pk=test_id).values_list("section_id", flat=True).get()
    if "section" in data:
        if data["section"] is None:
            raise ValidationError({"section": NEEDS_SECTION})
        # The section as read under its lock, never the caller's object (whose name may be stale).
        (data["section"],) = _held_active(Section, [data["section"]], field="section", keep=[named])
    if "specimen_types" in data and not _ids(data["specimen_types"]):
        raise ValidationError({"specimen_types": NEEDS_SPECIMEN_TYPE})
    test = _held_test(test_id)
    if test.revision != expected_revision:
        raise ValidationError(TEST_CHANGED)
    if "code" in data and normalise_code(data["code"]) != test.code:
        raise ValidationError({"code": CODE_FIXED})
    if "section" in data and test.section_id != named:
        raise ValidationError(TEST_CHANGED)
    before = _test_state(test)
    lists = {}
    for name, model in (("species", Species), ("specimen_types", SpecimenType)):
        if name in data:
            lists[name] = _held_active(model, data[name], field=name, keep=before[name])
    for name in TEST_FIELDS:
        if name in data:
            setattr(test, name, data[name])
    _strip_test(test)
    test.full_clean()
    after = {**_test_state(test), **{name: _ids(chosen) for name, chosen in lists.items()}}
    changed = {name for name in after if after[name] != before.get(name)}
    if not changed:
        raise ValidationError(NO_CHANGE)
    test.revision += 1
    save_unique(test)
    for name, chosen in lists.items():
        getattr(test, name).set(chosen)
    # The status is not part of a revision: retiring or reactivating a test alone never writes
    # one, even when a reference's label has changed since the last revision.
    revision = None if changed == {"is_active"} else freeze(test, actor=actor, reason=reason)
    test.revision_made = revision
    record_event(
        actor=actor,
        action="test.updated",
        obj=test,
        before=before,
        after=_event_after(_test_state(test), revision, test),
        reason=reason,
    )
    return test


def _check_kind(component):
    """Field errors for details that do not belong to the component's kind, before the model's
    own check, which can only say so for the whole record."""
    errors = {}
    if component.kind == ResultKind.NUMERIC:
        if component.decimals is None:
            errors["decimals"] = "Give the decimal places a numeric result is reported with."
        elif component.decimals > DECIMALS_MAX:
            errors["decimals"] = f"Use {DECIMALS_MAX} decimal places or fewer."
        if component.choice_list_id is not None:
            errors["choice_list"] = "Only a choice result has a choice list."
    else:
        if component.unit_id is not None:
            errors["unit"] = "Only a numeric result has a unit."
        if component.decimals is not None:
            errors["decimals"] = "Only a numeric result has decimal places."
        if component.kind == ResultKind.CHOICE and component.choice_list_id is None:
            errors["choice_list"] = "Choose the list a choice result is chosen from."
        if component.kind == ResultKind.TEXT and component.choice_list_id is not None:
            errors["choice_list"] = "Only a choice result has a choice list."
    if errors:
        raise ValidationError(errors)


def next_order(test):
    """The print order after the test's last component: where a new one goes by default."""
    last = Component.objects.filter(test=test).aggregate(last=Max("order"))["last"]
    return (last or 0) + 1


@transaction.atomic
def add_component(
    *,
    actor,
    test_id,
    code,
    name,
    kind,
    unit=None,
    decimals=None,
    choice_list=None,
    order=None,
    reason="",
):
    """Add a component to an active test, printed after its others unless `order` is given, and
    freeze the test's next revision. The returned component's `revision_made` is that revision."""
    numbers = {"decimals": decimals, "order": order}
    whole_number(numbers, "decimals", WHOLE_DECIMALS)
    whole_number(numbers, "order", WHOLE_ORDER)
    decimals, order = numbers["decimals"], numbers["order"]
    actor = _held_keeper(actor)
    if unit is not None:
        (unit,) = _held_active(Unit, [unit], field="unit")
    if choice_list is not None:
        (choice_list,) = _held_active(ChoiceList, [choice_list], field="choice_list")
    test = _held_test(test_id)
    if not test.is_active:
        raise ValidationError(TEST_RETIRED)
    component = Component(
        test=test,
        code=normalise_code(code),
        name=(name or "").strip(),
        kind=kind,
        unit=unit,
        decimals=decimals,
        choice_list=choice_list,
        order=next_order(test) if order is None else order,
    )
    _check_kind(component)
    component.full_clean()
    save_unique(component)
    reason = (reason or "").strip()
    revision = freeze(test, actor=actor, reason=reason)
    component.revision_made = revision
    record_event(
        actor=actor,
        action="component.created",
        obj=component,
        after=_event_after(snapshot(component), revision, test),
        reason=reason,
    )
    return component


@transaction.atomic
def update_component(*, actor, component_id, expected_revision, reason, **data):
    """Change a component's name, unit, decimal places, print order or status, and freeze the
    test's next revision. Its code, kind and choice list never change."""
    require_catalog_keeper(actor)
    reason = _reason(reason)
    data = dict(data)
    whole_number(data, "decimals", WHOLE_DECIMALS)
    whole_number(data, "order", WHOLE_ORDER)
    actor = _held_keeper(actor)
    # A component's test, unit and list as they stand, to know which choice is new. Its test and
    # list never change (the database refuses it); its unit is read again under the lock below.
    test_id, unit_id = (
        Component.objects.filter(pk=component_id).values_list("test_id", "unit_id").get()
    )
    if data.get("unit") is not None:
        # The unit as read under its lock, never the caller's object.
        (data["unit"],) = _held_active(Unit, [data["unit"]], field="unit", keep=[unit_id])
    test = _held_test(test_id)
    component = Component.objects.select_for_update().get(pk=component_id)
    if component.revision != expected_revision or component.unit_id != unit_id:
        raise ValidationError(COMPONENT_CHANGED)
    if "code" in data and normalise_code(data["code"]) != component.code:
        raise ValidationError({"code": CODE_FIXED})
    for name, message in COMPONENT_FIXED.items():
        if name in data and getattr(data[name], "pk", data[name]) != getattr(
            component, f"{name}_id" if name == "choice_list" else name
        ):
            raise ValidationError({name: message})
    before = snapshot(component)
    for name in COMPONENT_FIELDS:
        if name in data:
            setattr(component, name, data[name])
    component.name = (component.name or "").strip()
    _check_kind(component)
    component.full_clean()
    if snapshot(component) == before:
        raise ValidationError(NO_CHANGE)
    if component.is_active and not before["is_active"] and not test.is_active:
        raise ValidationError(TEST_RETIRED)
    component.revision += 1
    save_unique(component)
    revision = freeze(test, actor=actor, reason=reason)
    component.revision_made = revision
    record_event(
        actor=actor,
        action="component.updated",
        obj=component,
        before=before,
        after=_event_after(snapshot(component), revision, test),
        reason=reason,
    )
    return component
