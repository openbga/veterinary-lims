"""One locked reading of all the catalog records a file uses, before its first service call.

Lock in the order of catalog.panels and catalog.lab_tests, across the *whole* file. A later
service call only relocks records this transaction already holds or created. In particular, the
old references a revision might freeze are held even when the file replaces them. A creation
racing a missing target goes through the same unique constraints as manual entry.
"""

import hashlib
import json
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import connection
from django.db.models import Q
from django.db.models.functions import Lower

from animals.models import Breed, Species
from jobs.locks import share_lock

from . import intervals
from .models import (
    ChoiceList,
    ChoiceValue,
    Component,
    Panel,
    ReferenceInterval,
    Section,
    SpecimenType,
    Test,
    Unit,
)


def _held(query, *, write=False):
    if write:
        return list(query.order_by("pk").select_for_update(of=("self",)))
    ids = share_lock(query.model, query.values_list("pk", flat=True))
    return list(query.filter(pk__in=ids).order_by("pk"))


def _by_code(records):
    return {obj.code: obj for obj in records}


def _lower_names(names):
    # Match the database constraint on (species, Lower(name)), including non-ASCII names.
    if not names:
        return {}
    with connection.cursor() as cursor:
        cursor.execute("SELECT name, lower(name) FROM unnest(%s::text[]) AS n(name)", [list(names)])
        return dict(cursor.fetchall())


def dependency_order(records, values, field):
    """Release a unique name or symbol before the next row takes it, regardless of file order.

    Return indexes into the incoming values so duplicate codes still reach row validation.
    A cycle would need a temporary, unaudited value. Refuse it instead.
    """
    if not records or len(values) < 2:
        return range(len(values))
    symbols = field == "symbol"
    labels = {v[field] for v in values} | {getattr(obj, field) for obj in records.values()}
    key = {label: label for label in labels} if symbols else _lower_names(labels)
    owners = {}
    for index, v in enumerate(values):
        old = records.get(v["code"])
        if old and (symbols or old.is_active):
            owners[key[getattr(old, field)]] = index
    order = TopologicalSorter()
    for index, v in enumerate(values):
        owner = owners.get(key[v[field]])
        order.add(index)
        if (symbols or v["is_active"]) and owner is not None and owner != index:
            order.add(index, owner)
    try:
        return list(order.static_order())
    except CycleError as exc:
        first = values[exc.args[1][0]]["code"]
        raise ValidationError(
            f"The changes involving {first} exchange names or symbols. "
            "Free one in a separate correction before importing."
        ) from None


def _ids(records, name):
    return {getattr(obj, name) for obj in records if getattr(obj, name) is not None}


def _relations(records, field):
    return {obj.pk: sorted(getattr(obj, field).values_list("pk", flat=True)) for obj in records}


class State:
    def __init__(self, preview):
        kind = preview.kind
        values = [row.values for row in preview.rows if not row.errors]
        self._snapshot = {}

        def hold(query, *, write=False):
            records = _held(query, write=write)
            fields = [f.attname for f in query.model._meta.concrete_fields]
            self._snapshot[query.model._meta.label_lower] = [
                [getattr(obj, name) for name in fields] for obj in records
            ]
            return records

        def codes(name):
            return {v[name] for v in values}

        def listed(name):
            return {code for v in values for code in v[name]}

        if kind in {"species", "specimen-types", "units"}:
            model = {"species": Species, "specimen-types": SpecimenType, "units": Unit}[kind]
            self.targets = _by_code(hold(model.objects.filter(code__in=codes("code")), write=True))
            return

        if kind in {"breeds", "intervals"}:
            name = "name" if kind == "breeds" else "breed"
            self.names = _lower_names(codes(name))
        if kind == "breeds":
            self.species = _by_code(hold(Species.objects.filter(code__in=codes("species"))))
            self.breeds = self._breeds(hold, write=True)
            return

        # First the panels, then the tests. A parent's row lock holds its lists steady.
        if kind == "panels":
            panels = hold(Panel.objects.filter(code__in=codes("code")), write=True)
            self.targets = _by_code(panels)
            self.species_ids = _relations(panels, "species")
            self.test_ids = _relations(panels, "tests")
            self._snapshot.update(species=self.species_ids, tests=self.test_ids)
            old_tests = {pk for pks in self.test_ids.values() for pk in pks}
            self.tests = _by_code(
                hold(Test.objects.filter(Q(code__in=listed("tests")) | Q(pk__in=old_tests)))
            )
            old_species = {pk for pks in self.species_ids.values() for pk in pks}
            self.species = _by_code(
                hold(Species.objects.filter(Q(code__in=listed("species")) | Q(pk__in=old_species)))
            )
            return

        tests = hold(
            Test.objects.filter(code__in=codes("code" if kind == "tests" else "test")),
            write=kind == "tests",
        )
        self.tests = _by_code(tests)
        self.species_ids = _relations(tests, "species")
        self._snapshot["species"] = self.species_ids
        components = Component.objects.filter(test__in=tests)
        if kind == "intervals":
            components = components.filter(code__in=codes("component"))
        components = hold(components, write=True)
        self.components = defaultdict(dict)
        for component in components:
            self.components[component.test_id][component.code] = component
        existing = hold(
            ReferenceInterval.objects.filter(component__in=components), write=kind == "intervals"
        )
        self.intervals = defaultdict(list)
        for obj in existing:
            self.intervals[self.interval_key(obj)].append(obj)

        # Reference records are last, in the order declared by catalog.revisions.
        if kind == "intervals":
            self.species = _by_code(hold(Species.objects.filter(code__in=codes("species"))))
            self.breeds = self._breeds(hold)
            hold(
                Unit.objects.filter(pk__in=_ids(components, "unit_id") | _ids(existing, "unit_id"))
            )
            return

        self.type_ids = _relations(tests, "specimen_types")
        self._snapshot["types"] = self.type_ids
        old_species = {pk for pks in self.species_ids.values() for pk in pks}
        old_types = {pk for pks in self.type_ids.values() for pk in pks}
        lines = [line for v in values for line in v["components"]]
        self.sections = _by_code(
            hold(
                Section.objects.filter(
                    Q(code__in=codes("section")) | Q(pk__in=_ids(tests, "section_id"))
                )
            )
        )
        self.species = _by_code(
            hold(Species.objects.filter(Q(code__in=listed("species")) | Q(pk__in=old_species)))
        )
        self.types = _by_code(
            hold(
                SpecimenType.objects.filter(
                    Q(code__in=listed("specimen_types")) | Q(pk__in=old_types)
                )
            )
        )
        units = hold(
            Unit.objects.filter(
                Q(symbol__in={line["unit"] for line in lines})
                | Q(pk__in=_ids(components, "unit_id"))
            )
        )
        self.units = {obj.symbol: obj for obj in units}
        lists = hold(
            ChoiceList.objects.filter(
                Q(code__in={line["choice_list"] for line in lines})
                | Q(pk__in=_ids(components, "choice_list_id"))
            )
        )
        self.lists = _by_code(lists)
        hold(ChoiceValue.objects.filter(choice_list__in=lists))

    def _breeds(self, hold, *, write=False):
        records = hold(
            Breed.objects.filter(species__in=self.species.values())
            .annotate(key=Lower("name"))
            .filter(key__in=self.names.values()),
            write=write,
        )
        return {(obj.species_id, obj.key): obj for obj in records}

    @staticmethod
    def interval_key(obj):
        return (
            obj.component_id,
            obj.species_id,
            obj.breed_id,
            obj.sex,
            obj.age_from_days,
            obj.age_from_unit,
            obj.age_under_days,
            obj.age_under_unit,
            obj.valid_from,
        )

    def fingerprint(self):
        content = json.dumps(self._snapshot, cls=DjangoJSONEncoder, sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()

    def interval_target(self, values, component, species, breed):
        key = (
            component.pk,
            species.pk,
            breed.pk if breed else None,
            values["sex"],
            *intervals._age_days(values["age_from"], values["age_from_unit"], "age_from"),
            *intervals._age_days(values["age_under"], values["age_under_unit"], "age_under"),
            values["valid_from"],
        )
        return key, self.intervals[key]


def lookup(records, key, field):
    try:
        return records[key]
    except KeyError:
        raise ValidationError({field: f"Unknown reference {key[:80]!r}. Add it first."}) from None
