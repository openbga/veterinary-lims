"""A test's revisions: what a test and its components were after each saved change.

catalog.lab_tests calls `freeze` at the end of every change to a test or one of its components,
under the test's row lock. When what the test is (`content`) differs from its current revision, a
new revision is written with the next number and becomes the test's current revision; a change that
alters nothing a result depends on (retiring the test, say) writes none. A revision is never changed
or deleted (migration 0004), so nothing needs to know whether a test is in use: an order keeps the
revision that was current when it was made, and a result reads its component's line from that
revision (`revision_components`).

The content is JSON, schema `vl.test-revision/1`: the test's code, name, section, species (empty
means every species), specimen types, turnaround and note, and its active components in print order
with their kind, unit, decimal places and choice list. Each record it names is given by id and code,
which never change, with its name or symbol as it read when the revision was made.
"""

from dataclasses import dataclass

from django.db import transaction
from django.db.models import Max

from animals.models import Species
from jobs.locks import share_lock

from .models import ChoiceList, Section, SpecimenType, TestRevision, Unit

SCHEMA = "vl.test-revision/1"


def _named(obj, *fields):
    if obj is None:
        return None
    return {"id": obj.pk, "code": obj.code, **{name: getattr(obj, name) for name in fields}}


def _held(model, ids):
    """The rows of `model` with these ids, held FOR SHARE until the transaction ends and read
    under that lock, by id."""
    ids = sorted({pk for pk in ids if pk is not None})
    share_lock(model, ids)
    return model.objects.in_bulk(ids)


def content(test):
    """The test and its active components as they stand, read under the test's row lock, which
    the caller holds (a change to the test's species, specimen types or components waits for it).

    Every record whose name or symbol the content freezes is held FOR SHARE before it is read, in
    this order: the section, the species, the specimen types, the units, the choice lists, each
    kind by id. A correction of one of them (catalog.services, catalog.choice_lists,
    animals.services) locks that one record FOR UPDATE and waits for nothing the freeze holds, so
    the two cannot deadlock; a correction under way is waited for and read as committed, and one
    that starts after waits for this transaction. The labels therefore come from one committed
    state. A transaction that corrects several of these records at once should lock them in the
    same order. Outside a transaction it opens one for the reading; inside one, the locks last as
    long as it does."""
    with transaction.atomic():
        return _content(test)


def _content(test):
    species_ids = list(test.species.values_list("pk", flat=True))
    type_ids = list(test.specimen_types.values_list("pk", flat=True))
    lines = list(
        test.components.filter(is_active=True)
        .order_by("order", "code", "pk")
        .values("pk", "code", "name", "kind", "unit_id", "decimals", "choice_list_id", "order")
    )
    section = _held(Section, [test.section_id])[test.section_id]
    species = _held(Species, species_ids)
    specimen_types = _held(SpecimenType, type_ids)
    units = _held(Unit, [line["unit_id"] for line in lines])
    choice_lists = _held(ChoiceList, [line["choice_list_id"] for line in lines])
    return {
        "schema": SCHEMA,
        "test": {
            "id": test.pk,
            "code": test.code,
            "name": test.name,
            "section": _named(section, "name"),
            "species": [
                _named(record, "common_name")
                for record in sorted(species.values(), key=lambda record: record.code)
            ],
            "specimen_types": [
                _named(record, "name")
                for record in sorted(specimen_types.values(), key=lambda record: record.code)
            ],
            "turnaround": test.turnaround,
            "submitter_note": test.submitter_note,
        },
        "components": [
            {
                "id": line["pk"],
                "code": line["code"],
                "name": line["name"],
                "kind": line["kind"],
                "unit": _named(units.get(line["unit_id"]), "symbol"),
                "decimals": line["decimals"],
                "choice_list": _named(choice_lists.get(line["choice_list_id"]), "name"),
                "order": line["order"],
            }
            for line in lines
        ],
    }


def freeze(test, *, actor, reason=""):
    """Write a new revision of `test` when what it is differs from its current revision, and make
    it current. Call it with `test` as read under its row lock (SELECT ... FOR UPDATE), after the
    change is saved, in the change's transaction. The current revision compared with is read here,
    after the lock, never from an earlier reading. Returns the new revision, or None when nothing a
    result depends on changed."""
    now = content(test)
    current = (
        TestRevision.objects.filter(pk=test.current_revision_id).first()
        if test.current_revision_id is not None
        else None
    )
    if current is not None and current.content == now:
        return None
    last = test.revisions.aggregate(last=Max("number"))["last"] or 0
    revision = TestRevision.objects.create(
        test=test, number=last + 1, content=now, reason=(reason or "").strip(), created_by=actor
    )
    test.current_revision = revision
    test.save(update_fields=["current_revision"])
    return revision


@dataclass(frozen=True)
class RevisionComponent:
    """One component of a test as a revision froze it. `component_id` is the Component it is in
    every revision; the rest is what it was in this one."""

    component_id: int
    code: str
    name: str
    kind: str
    order: int
    decimals: int | None
    unit_id: int | None
    unit_symbol: str
    choice_list_id: int | None
    choice_list_code: str


def revision_components(revision):
    """The components of `revision` (a TestRevision) in print order, as it froze them."""
    lines = []
    for line in revision.content["components"]:
        unit, choice_list = line["unit"] or {}, line["choice_list"] or {}
        lines.append(
            RevisionComponent(
                component_id=line["id"],
                code=line["code"],
                name=line["name"],
                kind=line["kind"],
                order=line["order"],
                decimals=line["decimals"],
                unit_id=unit.get("id"),
                unit_symbol=unit.get("symbol", ""),
                choice_list_id=choice_list.get("id"),
                choice_list_code=choice_list.get("code", ""),
            )
        )
    return lines
