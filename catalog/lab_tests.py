"""Changes to the test catalog: orderable tests and their components. Each change holds the acting
account, checks its role on that reading, locks the records, rechecks the revision and records an
attributed audit event in the same transaction, then freezes the test's next revision when what
the test is changed (catalog.revisions.freeze). A code never changes once saved, nor does a
component's test, kind or choice list; nothing is deleted (the database refuses each: migration
0004).

A test or component that is changed must name active records for anything newly chosen (a section,
species, specimen types, a unit, a choice list); one it names already stays when its other details
change, retired or not, as with sections, specimen types and units.

Lock order. Every service of the catalog app takes its row locks in this one order and never goes
back up it (the coordinator's contract, docs/architecture.md):

1. the acting account (accounts.acting.hold_actor);
2. the test, FOR UPDATE, when the change belongs to a test;
2a. that test's methods, ascending id (catalog.methods: FOR UPDATE for a change, FOR SHARE for the
    question whether the test may be ordered, which holds the test FOR SHARE at step 2);
2b. that method's evidence records, ascending id, FOR UPDATE (withdrawing one);
3. that test's components, ascending id;
4. reference intervals, ascending id (a later item);
5. the reference records the change names or freezes, FOR SHARE, each taken once, by kind in this
   order and ascending id within a kind: section, species, breed, specimen type, unit, choice
   list, choice value (catalog.revisions.References).

A newly chosen section, species, specimen type, unit or list is locked and checked (active) at
step 5, after the test and the component are held, in the same pass the freeze reads from
(`_references`), never before the test. Creating a test has no test to hold yet and starts at step
5. A change that corrects one reference record (catalog.services, catalog.choice_lists,
animals.services) takes only that record FOR UPDATE, and nothing above it. A record a change finds
it needs after its locks are held, out of order, is not locked: the change is refused with the
stale-form message (catalog.revisions.CHANGED_MEANWHILE), and a deadlock PostgreSQL still raises
is answered the same way on the page (catalog.lab_test_views). Every change to a component takes
its test's lock, so revisions are numbered one at a time and each freezes the test as the change
left it. Every change to a method's status holds its test FOR UPDATE too, so a freeze reads the
test's approved method (catalog.revisions.approved_method_id) under the test's lock without
locking a method; steps 2a and 2b are taken only by catalog.methods, which takes nothing at steps
3 and 4.
"""

import json
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection, transaction
from django.db.models import Max
from django.forms.models import model_to_dict

from animals.models import Species
from animals.services import normalise_code
from core.audit import record_event, snapshot
from core.constraints import save_unique
from core.preferences import WRITABLE_ISOLATION

from . import calculations, titres
from .intervals import check_unit_change
from .models import (
    DECIMALS_MAX,
    SUSCEPTIBILITY_KINDS,
    ChoiceList,
    Component,
    ResultKind,
    Section,
    SpecimenType,
    Test,
    Unit,
)
from .official_forms import policy
from .permissions import require_catalog_keeper
from .revisions import References, freeze
from .services import CODE_FIXED, NO_CHANGE, _held_keeper, _reason

TEST_FIELDS = ("name", "section", "turnaround", "submitter_note", "is_active")
TEST_LISTS = ("species", "specimen_types")
COMPONENT_FIELDS = ("name", "unit", "decimals", "order", "is_active")
# Fixed once saved: a change is refused with these messages.
COMPONENT_FIXED = {
    "kind": "A component's result kind never changes once saved. Retire it and add another.",
    "choice_list": "A component's choice list never changes once saved. Change the list's values, "
    "or retire the component and add another.",
    "amount_list": "The amount list is fixed once saved.",
    "identification_list": "The identification list is fixed once saved.",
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
    state["pool_member_limit"] = test.pool_member_limit
    state["official_form"] = test.official_form
    state["species"] = sorted(test.species.values_list("pk", flat=True))
    state["specimen_types"] = sorted(test.specimen_types.values_list("pk", flat=True))
    return state


def _ids(records):
    return sorted({getattr(record, "pk", record) for record in records or () if record is not None})


def _references(test=None, *, section=None, species=(), specimen_types=(), units=(), lists=()):
    """Step 5 in one pass: hold FOR SHARE, in the lock order, every reference record the change
    names (these arguments, records or ids) or the test's freeze will read (its section, species,
    specimen types, and its active components' units and lists), and return the References the
    freeze then reads from. Call it after the test and the component are held."""
    held = References()
    section_ids, species_ids, type_ids, unit_ids, list_ids = (
        {section},
        set(species),
        set(specimen_types),
        set(units),
        set(lists),
    )
    if test is not None and test.pk is not None:
        section_ids.add(test.section_id)
        species_ids.update(test.species.values_list("pk", flat=True))
        type_ids.update(test.specimen_types.values_list("pk", flat=True))
        for component in test.components.filter(is_active=True):
            unit_ids.add(component.unit_id)
            list_ids.update(
                (
                    component.choice_list_id,
                    component.amount_list_id,
                    component.identification_list_id,
                )
            )
    held.hold(Section, section_ids)
    held.hold(Species, species_ids)
    held.hold(SpecimenType, type_ids)
    held.hold(Unit, unit_ids)
    held.hold(ChoiceList, list_ids)
    return held


def _chosen(held, model, ids, *, field, keep=()):
    """The records of `model` with these ids as held (read under their lock, never the caller's
    objects). Each must exist and be active unless it is in `keep` (ids the record names
    already)."""
    ids = _ids(ids)
    found = held.hold(model, ids)
    if len(found) != len(ids):
        raise ValidationError({field: "Choose from the list."})
    for pk in ids:
        if not found[pk].is_active and pk not in keep:
            raise ValidationError({field: RETIRED_CHOICE.format(name=found[pk])})
    return [found[pk] for pk in ids]


def _require_read_committed():
    """Read the inputs and their graph after the previous writer commits (migration 0010)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Saving a test revision requires READ COMMITTED isolation.")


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
    pool_member_limit=None,
    submitter_note="",
    official_form=None,
    components=(),
    is_active=True,
    reason="",
):
    """Add a test, offered for `species` (none: every species), accepting `specimen_types` (at
    least one). A file can supply its components to be frozen together in revision 1.
    A copy created retired can keep retired references without becoming available to order."""
    species, specimen_types = list(species or ()), list(specimen_types or ())  # read once
    actor = _held_keeper(actor)
    _require_read_committed()
    if section is None:
        raise ValidationError({"section": NEEDS_SECTION})
    if not _ids(specimen_types):
        raise ValidationError({"specimen_types": NEEDS_SPECIMEN_TYPE})
    # No test to hold yet: step 5 only.
    components = list(components)
    held = _references(
        section=section,
        species=_ids(species),
        specimen_types=_ids(specimen_types),
        units=_ids([line.get("unit") for line in components]),
        lists=_ids(
            [
                line.get(name)
                for line in components
                for name in ("choice_list", "amount_list", "identification_list")
            ]
        ),
    )
    retired = is_active is False
    (section,) = _chosen(
        held, Section, [section], field="section", keep=_ids([section]) if retired else ()
    )
    species = _chosen(
        held, Species, species, field="species", keep=_ids(species) if retired else ()
    )
    specimen_types = _chosen(
        held,
        SpecimenType,
        specimen_types,
        field="specimen_types",
        keep=_ids(specimen_types) if retired else (),
    )
    test = Test(
        code=normalise_code(code),
        name=name,
        section=section,
        turnaround=turnaround,
        submitter_note=submitter_note,
        is_active=is_active,
    )
    _strip_test(test)
    test.full_clean()
    save_unique(test)
    test.species.set(species)
    test.specimen_types.set(specimen_types)
    added = []
    for index, line in enumerate(components, 1):
        try:
            added.append(_new_component(test, held, **line))
        except ValidationError as exc:
            raise ValidationError(
                {
                    "components": [
                        f"Component {index} ({line['code']}): {message}" for message in exc.messages
                    ]
                }
            ) from exc
    reason = (reason or "").strip()
    revision = freeze(
        test,
        actor=actor,
        reason=reason,
        held=held,
        pool_member_limit=pool_member_limit,
        official_form=official_form,
    )
    test.revision_made = revision
    record_event(
        actor=actor,
        action="test.created",
        obj=test,
        after=_event_after(_test_state(test), revision, test),
        reason=reason,
    )
    for component in added:
        _audit_component(component, test, revision, actor, reason)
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
    if "section" in data and data["section"] is None:
        raise ValidationError({"section": NEEDS_SECTION})
    if "specimen_types" in data and not _ids(data["specimen_types"]):
        raise ValidationError({"specimen_types": NEEDS_SPECIMEN_TYPE})
    actor = _held_keeper(actor)  # step 1
    test = _held_test(test_id)  # step 2
    if test.revision != expected_revision:
        raise ValidationError(TEST_CHANGED)
    if "code" in data and normalise_code(data["code"]) != test.code:
        raise ValidationError({"code": CODE_FIXED})
    before = _test_state(test)
    held = _references(  # step 5, once
        test,
        section=getattr(data.get("section"), "pk", data.get("section")),
        species=_ids(data.get("species", ())),
        specimen_types=_ids(data.get("specimen_types", ())),
    )
    if "section" in data:
        # The section as read under its lock, never the caller's object (whose name may be stale).
        (data["section"],) = _chosen(
            held, Section, [data["section"]], field="section", keep=[test.section_id]
        )
    lists = {}
    for name, model in (("species", Species), ("specimen_types", SpecimenType)):
        if name in data:
            lists[name] = _chosen(held, model, data[name], field=name, keep=before[name])
    for name in TEST_FIELDS:
        if name in data:
            setattr(test, name, data[name])
    _strip_test(test)
    test.full_clean()
    after = {**_test_state(test), **{name: _ids(chosen) for name, chosen in lists.items()}}
    if "pool_member_limit" in data:
        after["pool_member_limit"] = data["pool_member_limit"]
    if "official_form" in data:
        after["official_form"] = policy(data["official_form"])
    changed = {name for name in after if after[name] != before.get(name)}
    if not changed:
        raise ValidationError(NO_CHANGE)
    if changed != {"is_active"}:
        _require_read_committed()
    test.revision += 1
    save_unique(test)
    for name, chosen in lists.items():
        getattr(test, name).set(chosen)
    # The status is not part of a revision: retiring or reactivating a test alone never writes
    # one, even when a reference's label has changed since the last revision.
    revision = (
        None
        if changed == {"is_active"}
        else freeze(
            test,
            actor=actor,
            reason=reason,
            held=held,
            pool_member_limit=after["pool_member_limit"],
            official_form=after["official_form"],
        )
    )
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
        listed = (ResultKind.CHOICE, *SUSCEPTIBILITY_KINDS)
        if component.kind == ResultKind.CHOICE and component.choice_list_id is None:
            errors["choice_list"] = "Choose the list a choice result is chosen from."
        if component.kind in SUSCEPTIBILITY_KINDS and component.choice_list_id is None:
            errors["choice_list"] = "Choose the list of the panel's drugs."
        if component.kind not in listed and component.choice_list_id is not None:
            errors["choice_list"] = "Only a choice or susceptibility result has a list."
    for name in ("amount_list", "identification_list"):
        selected = getattr(component, f"{name}_id")
        if component.kind == ResultKind.CULTURE and selected is None:
            errors[name] = "Choose the laboratory's list for this field."
        if component.kind != ResultKind.CULTURE and selected is not None:
            errors[name] = "Only a culture result uses this list."
    if (
        component.amount_list_id is not None
        and component.amount_list_id == component.identification_list_id
    ):
        errors["identification_list"] = "Choose a different list for identifications."
    if errors:
        raise ValidationError(errors)


def next_order(test):
    """The print order after the test's last component: where a new one goes by default."""
    last = Component.objects.filter(test=test).aggregate(last=Max("order"))["last"]
    return (last or 0) + 1


def _new_component(
    test,
    held,
    *,
    code,
    name,
    kind,
    unit=None,
    decimals=None,
    choice_list=None,
    amount_list=None,
    identification_list=None,
    titre_series="",
    titre_cutoffs="",
    titre_demo=False,
    operation="",
    first_input=None,
    second_input=None,
    rounding="",
    expected_test_revision=None,
    order=None,
    is_active=True,
):
    """Insert after holding the test (or creating it) and all the references for the freeze."""
    numbers = {"decimals": decimals, "order": order}
    whole_number(numbers, "decimals", WHOLE_DECIMALS)
    whole_number(numbers, "order", WHOLE_ORDER)
    decimals, order = numbers["decimals"], numbers["order"]
    retired = not test.is_active or is_active is False
    titre = titres.settings_for(
        is_titre=kind == ResultKind.TITRE,
        series=titre_series,
        cutoffs=titre_cutoffs,
        demo=titre_demo,
    )
    titres.check_species(titre, held)  # the caller holds the species its cutoffs name
    if unit is not None:
        (unit,) = _chosen(held, Unit, [unit], field="unit", keep=_ids([unit]) if retired else ())
    if choice_list is not None:
        (choice_list,) = _chosen(
            held,
            ChoiceList,
            [choice_list],
            field="choice_list",
            keep=_ids([choice_list]) if retired else (),
        )
    if amount_list is not None:
        (amount_list,) = _chosen(
            held,
            ChoiceList,
            [amount_list],
            field="amount_list",
            keep=_ids([amount_list]) if retired else (),
        )
    if identification_list is not None:
        (identification_list,) = _chosen(
            held,
            ChoiceList,
            [identification_list],
            field="identification_list",
            keep=_ids([identification_list]) if retired else (),
        )
    component = Component(
        test=test,
        code=normalise_code(code),
        name=(name or "").strip(),
        kind=kind,
        unit=unit,
        decimals=decimals,
        choice_list=choice_list,
        amount_list=amount_list,
        identification_list=identification_list,
        titre=titre,
        calculation=calculations.settings_for(
            kind=kind,
            operation=operation,
            first_input=first_input,
            second_input=second_input,
            rounding=rounding,
        ),
        order=next_order(test) if order is None else order,
        is_active=is_active,
    )
    _check_kind(component)
    if component.calculation or component.kind == ResultKind.CULTURE:
        if (
            expected_test_revision is not None
            and test.current_revision_id != expected_test_revision
        ):
            raise ValidationError(TEST_CHANGED)
    if component.calculation:
        calculations.check_change(test, component)
    component.full_clean()
    save_unique(component)
    return component


def _audit_component(component, test, revision, actor, reason):
    record_event(
        actor=actor,
        action="component.created",
        obj=component,
        after=_event_after(snapshot(component), revision, test),
        reason=reason,
    )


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
    amount_list=None,
    identification_list=None,
    titre_series="",
    titre_cutoffs="",
    titre_demo=False,
    operation="",
    first_input=None,
    second_input=None,
    rounding="",
    expected_test_revision=None,
    order=None,
    is_active=True,
    reason="",
):
    """Add a component to an active test, printed after its others unless `order` is given, and
    freeze the test's next revision. The returned component's `revision_made` is that revision."""
    actor = _held_keeper(actor)  # step 1
    test = _held_test(test_id)  # step 2 (the new component is the test's, inserted below)
    if not test.is_active:
        raise ValidationError(TEST_RETIRED)
    _require_read_committed()
    titre = titres.settings_for(
        is_titre=kind == ResultKind.TITRE,
        series=titre_series,
        cutoffs=titre_cutoffs,
        demo=titre_demo,
    )
    held = _references(  # step 5, once
        test,
        units=_ids([unit]),
        lists=_ids([choice_list, amount_list, identification_list]),
        species=titres.species_ids(titre),
    )
    component = _new_component(
        test,
        held,
        code=code,
        name=name,
        kind=kind,
        unit=unit,
        decimals=decimals,
        choice_list=choice_list,
        amount_list=amount_list,
        identification_list=identification_list,
        titre_series=titre_series,
        titre_cutoffs=titre_cutoffs,
        titre_demo=titre_demo,
        operation=operation,
        first_input=first_input,
        second_input=second_input,
        rounding=rounding,
        expected_test_revision=expected_test_revision,
        order=order,
        is_active=is_active,
    )
    reason = (reason or "").strip()
    revision = freeze(test, actor=actor, reason=reason, held=held)
    component.revision_made = revision
    _audit_component(component, test, revision, actor, reason)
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
    actor = _held_keeper(actor)  # step 1
    # A component's test never changes (the database refuses it), so this reading names the test
    # to hold before the component.
    test_id = Component.objects.filter(pk=component_id).values_list("test_id", flat=True).get()
    test = _held_test(test_id)  # step 2
    component = Component.objects.select_for_update().get(pk=component_id)  # step 3
    if component.revision != expected_revision:
        raise ValidationError(COMPONENT_CHANGED)
    previous = component.titre if component.kind == ResultKind.TITRE else None
    titre = titres.settings_for(
        is_titre=component.kind == ResultKind.TITRE,
        series=data.get("titre_series", titres.series_text(previous) if previous else ""),
        cutoffs=data.get("titre_cutoffs", titres.cutoff_text(previous) if previous else ""),
        demo=previous["is_demo"] if previous else False,
    )
    held = _references(  # step 5, once: its unit and list too, in case it is reactivated
        test,
        species=titres.species_ids(titre),
        units=_ids([data.get("unit"), component.unit_id]),
        lists=_ids(
            [component.choice_list_id, component.amount_list_id, component.identification_list_id]
        ),
    )
    titres.check_species(titre, held, previous)
    if data.get("unit") is not None:
        # The unit as read under its lock, never the caller's object.
        (data["unit"],) = _chosen(
            held, Unit, [data["unit"]], field="unit", keep=[component.unit_id]
        )
    if "code" in data and normalise_code(data["code"]) != component.code:
        raise ValidationError({"code": CODE_FIXED})
    for name, message in COMPONENT_FIXED.items():
        if name in data and getattr(data[name], "pk", data[name]) != getattr(
            component, f"{name}_id" if name.endswith("_list") else name
        ):
            raise ValidationError({name: message})
    if "unit" in data:  # reference intervals are in the component's unit (catalog.intervals)
        check_unit_change(component, getattr(data["unit"], "pk", data["unit"]))
    _require_read_committed()
    before = snapshot(component)
    component.titre = titre
    settings = calculations.form_settings(component.calculation)
    for name in ("operation", "first_input", "second_input", "rounding"):
        if name in data:
            settings[name] = data[name]
    component.calculation = calculations.settings_for(kind=component.kind, **settings)
    for name in COMPONENT_FIELDS:
        if name in data:
            setattr(component, name, data[name])
    component.name = (component.name or "").strip()
    _check_kind(component)
    if component.kind == ResultKind.NUMERIC:
        if component.calculation or before.get("calculation"):
            expected = data.get("expected_test_revision")
            if expected is not None and test.current_revision_id != expected:
                raise ValidationError(TEST_CHANGED)
        calculations.check_change(test, component)
    component.full_clean()
    if snapshot(component) == before:
        raise ValidationError(NO_CHANGE)
    if component.is_active and not before["is_active"] and not test.is_active:
        raise ValidationError(TEST_RETIRED)
    component.revision += 1
    save_unique(component)
    revision = freeze(test, actor=actor, reason=reason, held=held)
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
