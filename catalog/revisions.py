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

Beside the content, a revision names the method the test was performed under when it was written
(TestRevision.method: the test's approved method then, or none; catalog.methods). Approving a new
method writes a revision for that alone, with the same content.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from animals.models import Breed, Species
from jobs.locks import share_lock

from .method_models import Method, MethodStatus
from .models import ChoiceList, ChoiceValue, ResultKind, Section, SpecimenType, TestRevision, Unit
from .official_forms import policy

SCHEMA = "vl.test-revision/1"
_UNCHANGED = object()
INHERIT = object()  # Component changes keep the official requirements of the current revision.


def _named(obj, *fields):
    if obj is None:
        return None
    return {"id": obj.pk, "code": obj.code, **{name: getattr(obj, name) for name in fields}}


# Step 5 of the catalog's lock order (catalog.lab_tests): the reference records, by kind in this
# order and by ascending id within a kind. Breeds and choice values are taken by later items.
REFERENCE_ORDER = (Section, Species, Breed, SpecimenType, Unit, ChoiceList, ChoiceValue)
CHANGED_MEANWHILE = (
    "Something this change names was changed at the same moment. Reload and save again."
)


def _held(model, ids):
    """The rows of `model` with these ids (ascending), held FOR SHARE until the transaction ends
    and read under that lock, by id. Called only through References, which keeps the order."""
    share_lock(model, ids)
    return model.objects.in_bulk(ids)


class References:
    """The reference records one change holds FOR SHARE (step 5 of the lock order), each taken
    once, in REFERENCE_ORDER and by ascending id. A change plans every record it names or freezes
    and holds them in one pass; the freeze then reads them from here. A record asked for after a
    later one is held would be a lock out of order: it is refused with CHANGED_MEANWHILE, never
    taken, so that the person saves again."""

    def __init__(self):
        self.rows = {}
        self.position = -1  # REFERENCE_ORDER index of the last kind locked

    def hold(self, model, ids):
        """The rows of `model` with these ids, read under a FOR SHARE lock taken here unless held
        already. Ids that do not exist are left out."""
        ids = {getattr(pk, "pk", pk) for pk in ids if pk is not None}
        rows = self.rows.setdefault(model, {})
        wanted = sorted(ids - rows.keys())
        if wanted:
            index = REFERENCE_ORDER.index(model)
            if index < self.position or (index == self.position and rows and wanted[0] < max(rows)):
                raise ValidationError(CHANGED_MEANWHILE)
            rows.update(_held(model, wanted))
            self.position = index
        return {pk: rows[pk] for pk in ids if pk in rows}


def content(test, held=None):
    """The test and its active components as they stand, read under the test's row lock, which
    the caller holds (a change to the test's species, specimen types or components waits for it).

    Every record whose name or symbol the content freezes is held FOR SHARE before it is read,
    through `held` (a References the change has filled in the lock order; a new one otherwise):
    the section, the species, the specimen types, the units, the choice lists, by ascending id. A
    correction under way is waited for and read as committed, and one that starts after waits for
    this transaction, so the labels come from one committed state. Nothing here is a reason to lock
    several reference records in one correction: a correction takes only its own record
    (catalog.lab_tests, lock order). Outside a transaction it opens one for the reading; inside
    one, the locks last as long as it does."""
    with transaction.atomic():
        return _content(test, held or References())


def _content(test, held):
    species_ids = list(test.species.values_list("pk", flat=True))
    type_ids = list(test.specimen_types.values_list("pk", flat=True))
    lines = list(test.components.filter(is_active=True).order_by("order", "code", "pk"))
    section = held.hold(Section, [test.section_id])[test.section_id]
    species = held.hold(Species, species_ids)
    specimen_types = held.hold(SpecimenType, type_ids)
    units = held.hold(Unit, [line.unit_id for line in lines])
    choice_lists = held.hold(
        ChoiceList,
        [
            pk
            for line in lines
            for pk in (line.choice_list_id, line.amount_list_id, line.identification_list_id)
        ],
    )
    limit = test.pool_member_limit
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
            **({"pool_member_limit": limit} if limit is not None else {}),
            **({"official_form": test.official_form} if test.official_form is not None else {}),
        },
        "components": [
            {
                "id": line.pk,
                "code": line.code,
                "name": line.name,
                "kind": line.kind,
                "unit": _named(units.get(line.unit_id), "symbol"),
                "decimals": line.decimals,
                "choice_list": _named(choice_lists.get(line.choice_list_id), "name"),
                "order": line.order,
                **({"titre": line.titre} if line.kind == ResultKind.TITRE else {}),
                **(
                    {
                        "culture": {
                            "amount": _named(choice_lists[line.amount_list_id], "name"),
                            "identification": _named(
                                choice_lists[line.identification_list_id], "name"
                            ),
                        }
                    }
                    if line.kind == ResultKind.CULTURE
                    else {}
                ),
                **({"calculation": line.calculation} if line.calculation else {}),
            }
            for line in lines
        ],
    }


def approved_method_id(test):
    """The id of `test`'s approved method, or None (catalog.method_models). Read under the test's
    row lock, which every change to a method's status holds (catalog.methods), so it needs no lock
    of its own."""
    return (
        Method.objects.filter(test_id=test.pk, status=MethodStatus.APPROVED)
        .values_list("pk", flat=True)
        .first()
    )


def freeze(
    test, *, actor, reason="", held=None, pool_member_limit=_UNCHANGED, official_form=INHERIT
):
    """Write a new revision of `test` when what it is differs from its current revision, and make
    it current. Call it with `test` as read under its row lock (SELECT ... FOR UPDATE), after the
    change is saved, in the change's transaction. The current revision compared with is read here,
    after the lock, never from an earlier reading. `held` is the change's References (step 5 of
    the lock order), so that no reference record is locked twice or out of order. The revision
    names the test's approved method (TestRevision.method), and a change of that method alone
    writes a revision too. Returns the new revision, or None when nothing a result depends on
    changed."""
    now = content(test, held)
    if pool_member_limit is None:
        now["test"].pop("pool_member_limit", None)
    elif pool_member_limit is not _UNCHANGED:
        if type(pool_member_limit) is not int or not 2 <= pool_member_limit <= 2**31 - 1:
            raise ValidationError(
                {"pool_member_limit": "Give a whole number for multiple members or leave it blank."}
            )
        now["test"]["pool_member_limit"] = pool_member_limit
    method_id = approved_method_id(test)
    current = (
        TestRevision.objects.filter(pk=test.current_revision_id).first()
        if test.current_revision_id is not None
        else None
    )
    # Read under the test lock. Never silently clear the policy on a component change.
    if official_form is INHERIT:
        official_form = current.official_form if current is not None else None
    if official_form is None:
        now["test"].pop("official_form", None)
    else:
        now["test"]["official_form"] = policy(official_form)
    # Only the transition carries this evidence. A component change by an old writer
    # would otherwise silently turn official work into ordinary work.
    if current is not None:
        comparable = dict(current.content)
        comparable.pop("official_form_removed_from", None)
        if comparable == now and current.method_id == method_id:
            return None
        if current.official_form is not None and official_form is None:
            now["official_form_removed_from"] = current.pk
    last = test.revisions.aggregate(last=Max("number"))["last"] or 0
    revision = TestRevision.objects.create(
        test=test,
        number=last + 1,
        content=now,
        reason=(reason or "").strip(),
        created_by=actor,
        created_at=timezone.now(),
        method_id=method_id,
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
    titre: dict | None = None
    calculation: dict | None = None
    culture: dict | None = None

    @property
    def kind_label(self):
        return ResultKind(self.kind).label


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
                titre=line.get("titre"),
                calculation=line.get("calculation"),
                culture=line.get("culture"),
            )
        )
    return lines
