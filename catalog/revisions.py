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

from django.db.models import Max

from .models import TestRevision

SCHEMA = "vl.test-revision/1"


def _named(obj, *fields):
    if obj is None:
        return None
    return {"id": obj.pk, "code": obj.code, **{name: getattr(obj, name) for name in fields}}


def content(test):
    """The test and its active components as they stand, read from the database."""
    components = (
        test.components.filter(is_active=True)
        .select_related("unit", "choice_list")
        .order_by("order", "code", "pk")
    )
    return {
        "schema": SCHEMA,
        "test": {
            "id": test.pk,
            "code": test.code,
            "name": test.name,
            "section": _named(test.section, "name"),
            "species": [
                _named(species, "common_name") for species in test.species.order_by("code")
            ],
            "specimen_types": [
                _named(specimen_type, "name")
                for specimen_type in test.specimen_types.order_by("code")
            ],
            "turnaround": test.turnaround,
            "submitter_note": test.submitter_note,
        },
        "components": [
            {
                "id": component.pk,
                "code": component.code,
                "name": component.name,
                "kind": component.kind,
                "unit": _named(component.unit, "symbol"),
                "decimals": component.decimals,
                "choice_list": _named(component.choice_list, "name"),
                "order": component.order,
            }
            for component in components
        ],
    }


def freeze(test, *, actor, reason=""):
    """Write a new revision of `test` when what it is differs from its current revision, and make
    it current. Call it under the test's row lock (SELECT ... FOR UPDATE), after the change is
    saved, in the change's transaction. Returns the new revision, or None when nothing a result
    depends on changed."""
    now = content(test)
    current = test.current_revision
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
