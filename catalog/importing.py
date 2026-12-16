"""Catalog CSV preview and save, following the code map import's transaction pattern.

A preview runs the actual services in a transaction which is always rolled back. Confirmation
takes the same ordered locks, checks the claim before any service call, and keeps the changes
and the attributed file summary in the same transaction. Nothing persists the uploaded file.
"""

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, connection, transaction

from accounts.acting import holding
from accounts.models import User
from animals import services as animals
from animals.permissions import require_species_keeper
from core.concurrency import one_reading
from core.models import AuditEvent
from core.preferences import WRITABLE_ISOLATION

from . import csv_format, intervals, lab_tests, panels, services
from .contention import CONTENTION
from .csv_state import State, dependency_order, lookup
from .permissions import require_catalog_keeper

SUMMARY_ACTION = "catalog.file_imported"
TOKEN_SALT = "catalog.csv.preview"
TOKEN_MAX_AGE = 30 * 60
# File imports alone take this transaction lock. Single-record edits use the regular row locks.
IMPORT_LOCK = (19581, 0)
STALE = "The file or a record it uses changed, or this preview expired. Preview the file again."
FAILED = "The database could not save this file. Nothing was imported. Please try again."
REASON_REQUIRED = "Give a reason for changing existing records."
SIMPLE = {
    "species": (animals.create_species, animals.update_species, "species_id"),
    "specimen-types": (
        services.create_specimen_type,
        services.update_specimen_type,
        "specimen_type_id",
    ),
    "units": (services.create_unit, services.update_unit, "unit_id"),
}


def _require(actor):
    if actor is None:
        raise PermissionDenied
    require_catalog_keeper(actor)
    require_species_keeper(actor)


def download(*, actor, kind, starter=False):
    _require(actor)
    with one_reading():
        _require(User.objects.filter(pk=actor.pk).first())
        return csv_format.write_file(kind, starter=starter)


def _display(value):
    if isinstance(value, list):
        return ", ".join(_display(obj) for obj in value)
    if hasattr(value, "code"):
        return f"{value.code} ({value})"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return "" if value is None else str(value)


def _differences(row, obj, fields, *, prefix="", relations=None):
    changes = {}
    relations = relations or {}
    for key, value in fields.items():
        if key in relations:
            different = relations[key] != sorted(item.pk for item in value)
            before = list(getattr(obj, key).order_by("code")) if different else []
        else:
            before = getattr(obj, key)
            different = before != value
        if different:
            row.changes.append((prefix + key, _display(before), _display(value)))
            changes[key] = value
    return changes


def _existing(row, obj, fields, update, id_name, actor, reason, *, relations=None):
    changes = _differences(row, obj, fields, relations=relations)
    if changes:
        return update(
            actor=actor,
            expected_revision=obj.revision,
            reason=reason,
            **{id_name: obj.pk},
            **changes,
        )
    return None


def _simple(row, state, actor, reason, kind):
    values = row.values
    if kind == "breeds":
        species = lookup(state.species, values["species"], "species")
        obj = state.breeds.get((species.pk, state.names[values["name"]]))
        fields = {k: v for k, v in values.items() if k != "species"}
        if obj is None:
            animals.add_breed(actor=actor, species_id=species.pk, reason=reason, **fields)
        else:
            _existing(row, obj, fields, animals.update_breed, "breed_id", actor, reason)
    else:
        create, update, id_name = SIMPLE[kind]
        obj = state.targets.get(values["code"])
        if obj is None:
            create(actor=actor, reason=reason, **values)
        else:
            _existing(row, obj, values, update, id_name, actor, reason)
    return obj


def _many(records, values, field):
    return [lookup(records, code, field) for code in values[field]]


def _panel(row, state, actor, reason):
    v = row.values
    obj = state.targets.get(v["code"])
    fields = {
        **v,
        "tests": _many(state.tests, v, "tests"),
        "species": _many(state.species, v, "species"),
    }
    if obj is None:
        panels.create_panel(actor=actor, reason=reason, **fields)
    else:
        _existing(
            row,
            obj,
            fields,
            panels.update_panel,
            "panel_id",
            actor,
            reason,
            relations={"tests": state.test_ids[obj.pk], "species": state.species_ids[obj.pk]},
        )
    return obj


def _component(state, line):
    unit = line["unit"]
    choices = line["choice_list"]
    return {
        **line,
        "unit": lookup(state.units, unit, f"{line['code']} unit") if unit else None,
        "choice_list": lookup(state.lists, choices, f"{line['code']} choice list")
        if choices
        else None,
    }


def _test(row, state, actor, reason):
    values = dict(row.values)
    incoming = values.pop("components")
    lines = [_component(state, line) for line in incoming]
    obj = state.tests.get(values["code"])
    fields = {
        **values,
        "section": lookup(state.sections, values["section"], "section"),
        "species": _many(state.species, values, "species"),
        "specimen_types": _many(state.types, values, "specimen_types"),
    }
    if obj is None:
        lab_tests.create_test(actor=actor, reason=reason, components=lines, **fields)
        return None
    existing = state.components[obj.pk]
    missing = existing.keys() - {line["code"] for line in lines}
    if missing:
        raise ValidationError(
            f"Include every existing component, including {min(missing)}. Set is_active to false "
            "to retire a component."
        )
    # A retired test refuses new and reactivated components, so a row that also retires the test
    # applies the retirement after its components.
    retiring = obj.is_active and fields.get("is_active") is False
    changes_at = len(row.changes)
    updated = _existing(
        row,
        obj,
        {**fields, "is_active": True} if retiring else fields,
        lab_tests.update_test,
        "test_id",
        actor,
        reason,
        relations={"species": state.species_ids[obj.pk], "specimen_types": state.type_ids[obj.pk]},
    )
    if retiring:
        row.changes.insert(changes_at, ("is_active", _display(True), _display(False)))
    for index in dependency_order(existing, incoming, "name"):
        line = lines[index]
        code = line["code"]
        current = existing.get(code)
        try:
            if current is None:
                lab_tests.add_component(actor=actor, test_id=obj.pk, reason=reason, **line)
                details = csv_format.component_details(incoming[index])
                row.changes.append((f"{code} component", "", details))
            else:
                changes = _differences(row, current, line, prefix=f"{code} · ")
                if changes:
                    lab_tests.update_component(
                        actor=actor,
                        component_id=current.pk,
                        expected_revision=current.revision,
                        reason=reason,
                        **changes,
                    )
        except ValidationError as exc:
            raise ValidationError([f"{code}: {msg}" for msg in csv_format.messages(exc)]) from exc
    if retiring:
        lab_tests.update_test(
            actor=actor,
            test_id=obj.pk,
            expected_revision=(updated or obj).revision,
            reason=reason,
            is_active=False,
        )
    return obj


class _IntervalChange:
    """Resolve all subjects before closing old periods and then adding new occurrences."""

    def __init__(self, row, state, seen):
        values = dict(row.values)
        test = lookup(state.tests, values.pop("test"), "test")
        self.component = lookup(state.components[test.pk], values.pop("component"), "component")
        self.species = lookup(state.species, values.pop("species"), "species")
        name = values.pop("breed")
        self.breed = state.breeds.get((self.species.pk, state.names[name])) if name else None
        if name and not self.breed:
            raise ValidationError("Add this breed to the named species first.")
        self.symbol = values.pop("unit") or None
        self.index = values.pop("occurrence") - 1
        self.values = values
        key, self.matches = state.interval_target(values, self.component, self.species, self.breed)
        _unique(seen, (key, self.index), row)
        # Shorten periods before extending others. Preserve occurrence order for new rows,
        # including withdrawals whose first day and subject match another row's.
        if self.index < len(self.matches):
            old_end = self.matches[self.index].valid_to
            end = values["valid_to"]
            shortening = end is not None and (old_end is None or end < old_end)
            self.priority = (0 if shortening else 1, self.index)
        else:
            self.priority = (2, self.index)

    def apply(self, row, actor, reason):
        if self.index > len(self.matches):
            raise ValidationError(
                "Use consecutive occurrence numbers starting at 1 for this interval."
            )
        if self.index == len(self.matches):
            added = intervals.create_interval(
                actor=actor,
                component=self.component,
                species=self.species,
                breed=self.breed,
                unit_shown=intervals.UnitWritten(self.symbol),
                restore_ended=True,
                reason=reason,
                **self.values,
            )
            self.matches.append(added)
            return None
        obj = self.matches[self.index]
        if (
            self.symbol != (obj.unit.symbol if obj.unit_id else None)
            or str(self.values["low"]) != str(obj.low)
            or str(self.values["high"]) != str(obj.high)
            or self.values["is_demo"] != obj.is_demo
        ):
            raise ValidationError(intervals.FIXED + " The demonstration marker is also fixed.")
        _existing(
            row,
            obj,
            {name: self.values[name] for name in intervals.UPDATE_FIELDS},
            intervals.update_interval,
            "interval_id",
            actor,
            reason,
        )
        return obj


def _unique(seen, key, row):
    if key in seen:
        raise ValidationError(f"Duplicate of line {seen[key]}. Include each record once.")
    seen[key] = row.line


def _apply(actor, preview, state, reason):
    kind = preview.kind
    seen = {}

    rows = [row for row in preview.rows if not row.errors]
    if kind == "intervals":
        changes = {}
        for row in rows:
            try:
                changes[row.line] = _IntervalChange(row, state, seen)
            except ValidationError as exc:
                row.errors.extend(csv_format.messages(exc))
        rows = [row for row in rows if not row.errors]
        rows.sort(key=lambda row: changes[row.line].priority)
    elif kind != "breeds":
        field = {"species": "common_name", "units": "symbol"}.get(kind, "name")
        records = state.tests if kind == "tests" else state.targets
        try:
            indexes = dependency_order(records, [row.values for row in rows], field)
        except ValidationError as exc:
            preview.file_errors.extend(exc.messages)
            return
        rows = [rows[i] for i in indexes]

    for row in rows:
        try:
            with transaction.atomic():
                v = row.values
                if kind == "intervals":
                    obj = changes[row.line].apply(row, actor, reason)
                else:
                    key = (v["species"], state.names[v["name"]]) if kind == "breeds" else v["code"]
                    _unique(seen, key, row)
                    if kind == "tests":
                        obj = _test(row, state, actor, reason)
                    elif kind == "panels":
                        obj = _panel(row, state, actor, reason)
                    else:
                        obj = _simple(row, state, actor, reason, kind)
                row.action = "created" if obj is None else "updated" if row.changes else "unchanged"
        except ValidationError as exc:
            row.errors.extend(csv_format.messages(exc))
        except DatabaseError as exc:
            if getattr(exc.__cause__, "sqlstate", None) in CONTENTION:
                raise
            row.errors.append("The database refused this row. Check the fields and try again.")


def _hold_import():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("CSV imports require READ COMMITTED isolation.")
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", IMPORT_LOCK)


def _claim(actor, preview, state):
    return {
        "actor": actor.pk,
        "kind": preview.kind,
        "sha256": preview.sha256,
        "state": state.fingerprint(),
    }


def _check(token, expected):
    try:
        claim = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature, TypeError, ValueError, AttributeError:
        raise ValidationError(STALE) from None
    if claim != expected:
        raise ValidationError(STALE)


def _process(actor, kind, data, *, commit=False, token="", reason=""):
    _require(actor)
    if kind not in csv_format.FORMATS or not isinstance(data, bytes):
        raise ValidationError("Choose a catalog CSV file.")
    if not isinstance(reason, str) or "\0" in reason or len(reason) > 500:
        raise ValidationError("Use a reason of at most 500 characters.")
    reason = reason.strip()
    preview = csv_format.parse(kind, data)
    try:
        with transaction.atomic(), holding(actor) as current:
            _require(current)
            if preview.file_errors:
                if commit:
                    raise ValidationError(STALE)
                return preview
            _hold_import()
            state = State(preview)
            _require(current)
            claim = _claim(current, preview, state)
            if commit:
                _check(token, claim)
            _apply(
                current, preview, state, reason or f"Catalog CSV import, SHA-256 {preview.sha256}"
            )
            if not commit:
                if preview.ready:
                    preview.token = signing.dumps(claim, salt=TOKEN_SALT)
                transaction.set_rollback(True)
            else:
                if not preview.ready:
                    raise ValidationError(STALE)
                if preview.counts["updated"] and not reason:
                    raise ValidationError(REASON_REQUIRED)
                AuditEvent.objects.create(
                    actor=current,
                    action=SUMMARY_ACTION,
                    object_type="catalog.import",
                    object_id=preview.sha256,
                    reason=reason,
                    after={
                        "schema": csv_format.FORMATS[kind].schema,
                        "file_source": preview.source,
                        "file_sha256": preview.sha256,
                        "file_bytes": preview.size,
                        "rows": len(preview.rows),
                        **preview.counts,
                    },
                )
    except DatabaseError as exc:
        message = STALE if getattr(exc.__cause__, "sqlstate", None) in CONTENTION else FAILED
        raise ValidationError(message) from exc
    return preview


def preview_file(*, actor, kind, data):
    return _process(actor, kind, data)


def commit_file(*, actor, kind, data, token, reason=""):
    return _process(actor, kind, data, commit=True, token=token, reason=reason)
