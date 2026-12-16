"""Changes to panels: add one, and change its name, tests, species or status. Each change holds the
acting account, checks its role on that reading, locks the records, rechecks the revision, records
an attributed audit event and, when what the panel is changed, freezes its next revision, all in
one transaction. A code never changes once saved; nothing is deleted (migration 0008).

A newly chosen test or species must be active; one the panel names already stays when its other
details change, retired or not, as for a test's species and specimen types (catalog.lab_tests).
A panel orders at least one test.

Lock order: the catalog's (catalog.lab_tests), with the panel taken before the tests it names:

1. the acting account (accounts.acting.hold_actor);
2. the panel, FOR UPDATE, when the change belongs to a panel;
3. the tests it names now or is given, FOR SHARE, ascending id (a test's change takes the test
   FOR UPDATE, so it waits for this one, or this one reads it as committed: the names frozen are
   the committed ones);
4. the species, FOR SHARE, ascending id (the catalog's step 5, through
   catalog.revisions.References).

No service takes a panel after a test: a change to a test never takes a panel, and ordering a
panel (accessions.orders.order_panel) takes the panel before its tests.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from animals.models import Species
from animals.services import normalise_code
from core.audit import record_event
from core.constraints import save_unique
from jobs.locks import share_lock

from .models import Test
from .panel_models import Panel, PanelRevision
from .permissions import require_catalog_keeper
from .revisions import References
from .services import CODE_FIXED, NO_CHANGE, _held_keeper, _reason

SCHEMA = "vl.panel-revision/1"
PANEL_FIELDS = ("name", "is_active")
PANEL_CHANGED = "This panel changed. Reload and review the current record."
NEEDS_TEST = "Choose at least one test the panel orders."
CHOOSE_FROM_LIST = "Choose from the list."
RETIRED_CHOICE = "{name} is retired. Choose an active one."


def _text(value, field, message):
    """`value` as a string (None as ""), refusing anything else as a field error."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValidationError({field: message})
    return value


def _ids(records, field, model):
    """Distinct ids, ascending, of a list, tuple or set of `model` records or whole-number ids
    (read once). A record of another model, or anything else, is refused."""
    if not isinstance(records, (list, tuple, set)):
        raise ValidationError({field: CHOOSE_FROM_LIST})
    ids = set()
    for record in records:
        pk = record.pk if isinstance(record, model) else record
        if type(pk) is not int:
            raise ValidationError({field: CHOOSE_FROM_LIST})
        ids.add(pk)
    return sorted(ids)


def _state(panel, test_ids, species_ids):
    """What the audit records of a panel: its own fields and the ids of its tests and species,
    sorted."""
    return {
        "code": panel.code,
        "name": panel.name,
        "is_active": panel.is_active,
        "tests": list(test_ids),
        "species": list(species_ids),
    }


def _held_tests(ids):
    """The tests with these ids, FOR SHARE in ascending id (lock step 3), read under the lock."""
    share_lock(Test, ids)
    return Test.objects.in_bulk(ids)


def _chosen(found, ids, *, field, keep):
    """The records with these ids from `found` (read under their lock), each existing, and active
    unless the panel names it already (`keep`)."""
    missing = [pk for pk in ids if pk not in found]
    if missing:
        raise ValidationError({field: CHOOSE_FROM_LIST})
    retired = [found[pk] for pk in ids if not found[pk].is_active and pk not in keep]
    if retired:
        raise ValidationError({field: [RETIRED_CHOICE.format(name=one) for one in retired]})
    return [found[pk] for pk in ids]


def panel_content(panel, tests, species):
    """The panel as it stands, from records read under their locks: schema `vl.panel-revision/1`.
    Each test and species is named by id and code, which never change, and by its name as it read
    now; tests by code, species by code."""
    return {
        "schema": SCHEMA,
        "panel": {"id": panel.pk, "code": panel.code, "name": panel.name},
        "tests": [
            {"id": test.pk, "code": test.code, "name": test.name}
            for test in sorted(tests, key=lambda test: test.code)
        ],
        "species": [
            {"id": one.pk, "code": one.code, "common_name": one.common_name}
            for one in sorted(species, key=lambda one: one.code)
        ],
    }


def _freeze(panel, content, *, actor, reason):
    """Write the panel's next revision when `content` differs from its current one and make it
    current; `panel` is read under its lock (or just created). Returns the revision or None."""
    current = (
        PanelRevision.objects.filter(pk=panel.current_revision_id).first()
        if panel.current_revision_id is not None
        else None
    )
    if current is not None and current.content == content:
        return None
    number = (current.number if current is not None else 0) + 1
    revision = PanelRevision.objects.create(
        panel=panel, number=number, content=content, reason=reason, created_by=actor
    )
    panel.current_revision = revision
    panel.save(update_fields=["current_revision"])
    return revision


def _event_after(state, panel):
    return {**state, "panel_revision": panel.current_revision.number}


@transaction.atomic
def create_panel(*, actor, code, name, tests, species=(), is_active=True, reason=""):
    """Add a panel ordering `tests` (at least one, each active), offered for `species` (none:
    every species, each chosen active). A panel copied as retired may name retired records.
    It is saved with revision 1."""
    require_catalog_keeper(actor)  # who asks, before the arguments and before anything is locked
    code = _text(code, "code", "Write the code as text.")
    if not isinstance(name, str):
        raise ValidationError({"name": "Write the name as text."})
    reason = _text(reason, "reason", "Write the reason as text.").strip()
    test_ids = _ids(tests, "tests", Test)
    # Only None stands for no species chosen; False, 0, "" or {} is refused like any non-list.
    species_ids = _ids([] if species is None else species, "species", Species)
    if not test_ids:
        raise ValidationError({"tests": NEEDS_TEST})
    actor = _held_keeper(actor)  # step 1; no panel to hold yet
    retired = is_active is False
    chosen_tests = _chosen(
        _held_tests(test_ids), test_ids, field="tests", keep=test_ids if retired else ()
    )
    held = References()
    chosen_species = _chosen(
        held.hold(Species, species_ids),
        species_ids,
        field="species",
        keep=species_ids if retired else (),
    )  # step 4
    panel = Panel(code=normalise_code(code), name=(name or "").strip(), is_active=is_active)
    panel.full_clean()
    save_unique(panel)
    panel.tests.set(chosen_tests)
    panel.species.set(chosen_species)
    _freeze(
        panel,
        panel_content(panel, chosen_tests, chosen_species),
        actor=actor,
        reason=reason,
    )
    record_event(
        actor=actor,
        action="panel.created",
        obj=panel,
        after=_event_after(_state(panel, test_ids, species_ids), panel),
        reason=reason,
    )
    return panel


@transaction.atomic
def update_panel(*, actor, panel_id, expected_revision, reason, **data):
    """Change a panel's name, tests, species or status (`name`, `tests`, `species`, `is_active`
    in `data`). Its code never changes. A change to what the panel is freezes its next revision;
    retiring or reactivating it alone does not."""
    require_catalog_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(_text(reason, "reason", "Write the reason as text."))
    if type(panel_id) is not int or type(expected_revision) is not int:
        raise ValidationError(PANEL_CHANGED)
    unknown = set(data) - {"code", "name", "tests", "species", "is_active"}
    if unknown:
        raise TypeError(f"update_panel() got unexpected arguments: {', '.join(sorted(unknown))}")
    if "is_active" in data and type(data["is_active"]) is not bool:
        raise ValidationError({"is_active": "Choose active or retired."})
    if "code" in data:
        data["code"] = _text(data["code"], "code", "Write the code as text.")
    if "name" in data and not isinstance(data["name"], str):
        raise ValidationError({"name": "Write the name as text."})
    new_tests = _ids(data["tests"], "tests", Test) if "tests" in data else None
    new_species = None
    if "species" in data:
        species = data["species"]
        new_species = _ids([] if species is None else species, "species", Species)
    if new_tests is not None and not new_tests:
        raise ValidationError({"tests": NEEDS_TEST})
    actor = _held_keeper(actor)  # step 1
    panel = Panel.objects.select_for_update().filter(pk=panel_id).first()  # step 2
    if panel is None or panel.revision != expected_revision:
        raise ValidationError(PANEL_CHANGED)
    if "code" in data and normalise_code(data["code"]) != panel.code:
        raise ValidationError({"code": CODE_FIXED})
    # Its lists, read under the panel's lock: every change to them takes that lock.
    stored_tests = sorted(panel.tests.values_list("pk", flat=True))
    stored_species = sorted(panel.species.values_list("pk", flat=True))
    before = _state(panel, stored_tests, stored_species)
    test_ids = stored_tests if new_tests is None else new_tests
    species_ids = stored_species if new_species is None else new_species
    found_tests = _held_tests(sorted({*stored_tests, *test_ids}))  # step 3, once
    tests = _chosen(found_tests, test_ids, field="tests", keep=stored_tests)
    held = References()
    found_species = held.hold(Species, {*stored_species, *species_ids})  # step 4, once
    species = _chosen(found_species, species_ids, field="species", keep=stored_species)
    for name in PANEL_FIELDS:
        if name in data:
            setattr(panel, name, data[name])
    panel.name = (panel.name or "").strip()
    panel.full_clean()
    after = _state(panel, test_ids, species_ids)
    if after == before:
        raise ValidationError(NO_CHANGE)
    panel.revision += 1
    save_unique(panel)
    if new_tests is not None:
        panel.tests.set(tests)
    if new_species is not None:
        panel.species.set(species)
    changed = {name for name in after if after[name] != before[name]}
    # The status is not part of a revision: retiring or reactivating a panel alone never writes
    # one, even when a test's name has changed since the last revision.
    if changed != {"is_active"}:
        _freeze(panel, panel_content(panel, tests, species), actor=actor, reason=reason)
    record_event(
        actor=actor,
        action="panel.updated",
        obj=panel,
        before=before,
        after=_event_after(after, panel),
        reason=reason,
    )
    return panel
