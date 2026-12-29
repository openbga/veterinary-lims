"""Save a test's mapping, and preview and import a result file onto a run, each change audited.

Who: a mapping is kept by the catalog keepers (catalog.permissions.KEEPER_ROLES); a file is
imported by the roles that enter results (results.permissions.ENTRY_ROLES).

A file sets a line on an open order of the run, of the test revision ordered, that has no result
yet, or whose value was saved on a run the order then left without that run's acceptance: the value
is entered again with the reason runs.entry.AGAIN, naming both runs (runs.evidence). A decided run
takes no file. Each order's values are saved through results.services.save_results, as
entry by hand does, so the same checks apply (the person's current authorization for the order's
test or section, the number's form and places, a choice offered, a hold, the reference interval).
An order the person is not authorized to enter is refused on its rows, and the other orders
import. A line save_results refuses is left out and the order's other lines are tried again. A
preview does exactly what the import does, then rolls it back, so it says what each
row will set and why a row is refused. The import repeats it under the same locks and goes ahead
only when the outcome and everything it was read from (the run, the orders, units and choices
shown, the mapping and the file's checksum) still agree with the preview the person saw; then the
original file, its checksum and each value's row commit with the results and the audit event.

The file is parsed before the run is locked. Locks, in this order: the acting account, the run
FOR SHARE (adding or removing positions waits), the accessions of its orders FOR UPDATE in
ascending id, their animals FOR SHARE (as runs.entry.save_column), then what save_results takes. A
mapping is saved under its test's row FOR UPDATE, so two saves of one test are numbered one after
the other.
"""

import hashlib
import json
from dataclasses import dataclass, field

from django.core import signing
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accessions.models import Accession
from accessions.order_models import OPEN_STATUSES, OrderStatus
from accounts.acting import holding
from animals.models import Animal
from attachments.inspection import clean_name
from authorizations.permissions import NOT_AUTHORIZED, evidence
from catalog.models import Component, ResultKind, Test, Unit
from catalog.permissions import require_catalog_keeper
from catalog.revisions import revision_components
from catalog.selectors import offered_choice_values
from core.audit import record_event
from jobs.locks import share_lock
from results.bulk import enterable
from results.models import Result, ResultRevision
from results.permissions import require_entrant
from results.services import Line, ShownClaim, closure, save_results
from results.values import storable
from runs.entry import AGAIN
from runs.evidence import left_with, reentry
from runs.models import Run, position_of
from runs.selectors import places
from runs.services import DECIDED

from . import reading
from .models import (
    COLUMN_MAX,
    REASON_MAX,
    DecimalMark,
    Identifies,
    ImportedValue,
    Mapping,
    MappingLine,
    ResultFile,
    ResultFileBlob,
    Separator,
    Shape,
)

SALT = "imports.preview"
MAX_AGE = 30 * 60
STALE = (
    "The run, its orders, the mapping or the file changed since the preview, or the preview "
    "expired. Nothing was imported. Preview the file again."
)
NOTHING = "No row of this file sets a value. Nothing was imported."
NO_MAPPING = "This test has no result file mapping. A supervisor sets one up first."
MAPPING_CHANGED = "The mapping changed meanwhile. Nothing was saved. Check it again."
UNCHANGED = "The mapping is the same as the one in use. Nothing was saved."


# --- Mappings ------------------------------------------------------------------------------------


def mapping_of(test_id):
    """The mapping in use for the test (its newest version), or None."""
    return Mapping.objects.filter(test_id=test_id).order_by("-version").first()


def mappable_components(test):
    """The lines of the test's current revision typed by hand: a number, a choice or text. A test
    with no current revision has none."""
    if test.current_revision_id is None:
        return []
    return [c for c in revision_components(test.current_revision) if enterable(c)]


def _column(value, field, *, label, required=True):
    if not isinstance(value, str):
        raise ValidationError({field: "Enter text."})
    value = storable(value).strip()
    if required and not value:
        raise ValidationError({field: f"Name {label}."})
    if len(value) > COLUMN_MAX:
        raise ValidationError({field: f"Use at most {COLUMN_MAX} characters."})
    return value


FIELDS = (
    "separator",
    "decimal_mark",
    "header_row",
    "identifier_column",
    "identifies",
    "shape",
    "line_column",
    "value_column",
)


def _settings(mapping):
    return {
        **{name: getattr(mapping, name) for name in FIELDS},
        "lines": {str(line.component_id): line.name for line in mapping.lines.all()},
    }


@transaction.atomic
def save_mapping(
    *,
    actor,
    test_id,
    expected_version,
    separator,
    decimal_mark,
    header_row,
    identifier_column,
    identifies,
    shape,
    line_column="",
    value_column="",
    lines,
    reason="",
):
    """Save the next version of the test's mapping. `lines` maps a component's id to its name in
    the file; a line left out is not read. `expected_version` is the version the person saw (0
    when there was none). A change of an existing mapping needs a reason."""
    require_catalog_keeper(actor)
    with holding(actor) as current:
        if current is None:
            raise PermissionDenied
        require_catalog_keeper(current)
        if type(test_id) is not int or type(expected_version) is not int:
            raise ValidationError(MAPPING_CHANGED)
        test = Test.objects.select_for_update().filter(pk=test_id).first()
        if test is None or test.current_revision_id is None:
            raise ValidationError(MAPPING_CHANGED)
        before = mapping_of(test.pk)
        if (before.version if before else 0) != expected_version:
            raise ValidationError(MAPPING_CHANGED)
        errors = {}
        if separator not in Separator.values:
            errors["separator"] = "Choose a separator from the list."
        if decimal_mark not in DecimalMark.values:
            errors["decimal_mark"] = "Choose a decimal mark from the list."
        if identifies not in Identifies.values:
            errors["identifies"] = "Choose what the column names."
        if shape not in Shape.values:
            errors["shape"] = "Choose a layout from the list."
        if type(header_row) is not int or not 1 <= header_row <= 50:
            errors["header_row"] = "Enter a row from 1 to 50."
        if errors:
            raise ValidationError(errors)
        identifier_column = _column(identifier_column, "identifier_column", label="the column")
        if shape == Shape.LONG:
            line_column = _column(line_column, "line_column", label="the column naming the line")
            value_column = _column(value_column, "value_column", label="the value's column")
            used = [identifier_column, line_column, value_column]
            if len({name.casefold() for name in used}) != 3:
                raise ValidationError("Use a different column for each of the three.")
        else:
            line_column = value_column = ""
        offered = {c.component_id: c for c in mappable_components(test)}
        if not isinstance(lines, dict):
            raise ValidationError({"lines": "Name the lines to read."})
        named = {}
        for pk, name in lines.items():
            if type(pk) is not int or pk not in offered:
                raise ValidationError(MAPPING_CHANGED)
            name = _column(name, f"line_{pk}", label="the line", required=False)
            if name:
                named[pk] = name
        if not named:
            raise ValidationError("Name at least one line to read from the file.")
        folded = [name.casefold() for name in named.values()]
        if len(set(folded)) != len(folded):
            raise ValidationError("Give each line a different name.")
        if shape == Shape.WIDE and identifier_column.casefold() in folded:
            raise ValidationError("A line's column cannot be the identifier column.")
        if not isinstance(reason, str) or len(reason) > REASON_MAX:
            raise ValidationError({"reason": f"Use at most {REASON_MAX} characters."})
        reason = storable(reason).strip() if before else ""
        if before and not reason:
            raise ValidationError({"reason": "Give a reason for the change."})
        share_lock(Component, sorted(named))
        mapping = Mapping(
            test=test,
            version=(before.version if before else 0) + 1,
            separator=separator,
            decimal_mark=decimal_mark,
            header_row=header_row,
            identifier_column=identifier_column,
            identifies=identifies,
            shape=shape,
            line_column=line_column,
            value_column=value_column,
            reason=reason,
            created_by=current,
            created_at=timezone.now(),
        )
        after = {
            **{name: getattr(mapping, name) for name in FIELDS},
            "lines": {str(pk): name for pk, name in sorted(named.items())},
        }
        if before is not None and _settings(before) == after:
            raise ValidationError(UNCHANGED)
        mapping.save()
        MappingLine.objects.bulk_create(
            MappingLine(mapping=mapping, component_id=pk, name=name)
            for pk, name in sorted(named.items())
        )
        record_event(
            actor=current,
            action="imports.mapping_saved",
            obj=mapping,
            before=_settings(before) if before else None,
            after={"test": test.pk, "version": mapping.version, **after},
            reason=reason,
        )
        return mapping


# --- Reading a file onto a run ------------------------------------------------------------------


@dataclass
class Row:
    """One value a row of the file gives, or a row refused as a whole."""

    row: int
    identifier: str
    place: str = ""
    order: object = None
    component: object = None  # catalog.revisions.RevisionComponent
    line_name: str = ""
    text: str = ""  # the value as the file gives it
    value: object = None  # what save_results is given
    left: tuple = ()  # entered again: the runs the line's saved value was left on, unaccepted
    refusal: list = field(default_factory=list)

    @property
    def sets(self):
        return not self.refusal and self.order is not None


@dataclass
class Outcome:
    run: Run
    mapping: Mapping
    rows: list
    file_errors: list
    sha256: str
    kind: str = ""
    row_count: int = 0
    token: str = ""
    fingerprint: str = ""
    saved: dict = field(default_factory=dict)

    @property
    def setting(self):
        return [row for row in self.rows if row.sets]

    @property
    def refused(self):
        return [row for row in self.rows if not row.sets]


def _cell(cells, index):
    return cells[index].strip() if index is not None and index < len(cells) else ""


def _number(text, row_index, column, table, mapping):
    """The number as save_results reads it: a workbook's number as stored, text with the mapping's
    decimal mark."""
    if (row_index, column + 1) in table.numbers or mapping.decimal_mark == DecimalMark.POINT:
        return text, ""
    if "." in text:
        return text, "This mapping reads a comma as the decimal mark: the value has a point."
    return text.replace(",", "."), ""


def _choice(text, offered):
    """The one value offered whose label or code is the text; None when none or several are."""
    folded = text.casefold()
    found = {
        value.pk
        for value in offered
        if value.label.casefold() == folded or value.code.casefold() == folded
    }
    return found.pop() if len(found) == 1 else None


def _place_text(text):
    """A well as plate readers write it, A01 as A1; a position number as typed."""
    head, digits = text[:1], text[1:]
    if head.isalpha() and digits.isdecimal() and digits.startswith("0"):
        return head + (digits.lstrip("0") or "0")
    return text


def _plan(run, mapping, table, current):
    """Rows of the file matched to the run's places and the mapping's lines, each with what it
    gives or why it is refused, before anything is saved; and the file's own errors."""
    header_index = mapping.header_row - 1
    if header_index >= len(table.rows):
        return [], [f"The file has no row {mapping.header_row} naming its columns."]
    headers = [cell.strip().casefold() for cell in table.rows[header_index]]
    errors, repeated = [], set()

    def column(name):
        folded = name.casefold()
        if headers.count(folded) > 1:
            repeated.add(folded)
            errors.append(
                f"Row {mapping.header_row} names the column “{name}” more than once, so it is "
                "not clear which to read."
            )
            return None
        return headers.index(folded) if folded in headers else None

    identifier = column(mapping.identifier_column)
    if identifier is None and mapping.identifier_column.casefold() not in repeated:
        errors.append(
            f"Row {mapping.header_row} has no column named “{mapping.identifier_column}”."
        )
    lines = list(mapping.lines.all())
    by_name = {line.name.casefold(): line for line in lines}
    if mapping.shape == Shape.LONG:
        line_column, value_column = column(mapping.line_column), column(mapping.value_column)
        for name, index in (
            (mapping.line_column, line_column),
            (mapping.value_column, value_column),
        ):
            if index is None and name.casefold() not in repeated:
                errors.append(f"Row {mapping.header_row} has no column named “{name}”.")
        wide = []
    else:
        wide = [(line, column(line.name)) for line in lines]
        wide = [(line, index) for line, index in wide if index is not None]
        if not wide and not repeated:
            errors.append(
                f"Row {mapping.header_row} names none of the mapping's lines: "
                + ", ".join(f"“{line.name}”" for line in lines)
                + "."
            )
    if errors:
        return [], errors

    by_number = {place.number: place for place in current}
    by_specimen = {}
    for place in current:  # an order still taking results comes before a cancelled one
        if place.order:
            key = place.order.specimen.code.casefold()
            known = by_specimen.get(key)
            if known is None or known.order.status == OrderStatus.CANCELLED:
                by_specimen[key] = place
    components = {}  # (revision id) -> {component id: RevisionComponent}
    offered = {}
    order_ids = [place.order.pk for place in current if place.order]
    saved = set(
        Result.objects.filter(order_id__in=order_ids).values_list("order_id", "component_id")
    )
    again = reentry(order_ids)
    unaccepted = [
        result
        for result in Result.objects.filter(order_id__in=list(again)).only(
            "pk", "order_id", "component_id", "changed_at"
        )
        if result.component_id in again[result.order_id]
    ]
    runs_of = left_with(unaccepted)
    left = {(r.order_id, r.component_id): tuple(runs_of[r.pk]) for r in unaccepted}
    rows, seen = [], {}
    for index in range(header_index + 1, len(table.rows)):
        cells, number = table.rows[index], index + 1
        if not any(cell.strip() for cell in cells):
            continue
        given = _cell(cells, identifier)
        if not given:
            rows.append(Row(number, "", refusal=["The row names no specimen or well."]))
            continue
        if mapping.identifies == Identifies.PLACE:
            place = by_number.get(position_of(run.layout, _place_text(given)))
            missing = f"Nothing is at {given} on this run."
        else:
            place = by_specimen.get(given.casefold())
            missing = f"Specimen {given} is not on this run."
        if place is None:
            rows.append(Row(number, given, refusal=[missing]))
            continue
        if place.order is None:
            rows.append(
                Row(
                    number,
                    given,
                    place=place.place,
                    refusal=[f"A control is at {place.place}. Control values are not imported."],
                )
            )
            continue
        order = place.order
        if mapping.shape == Shape.LONG:
            name = _cell(cells, line_column)
            values = [
                (by_name.get(name.casefold()), name, _cell(cells, value_column), value_column)
            ]
        else:
            values = [
                (line, line.name, _cell(cells, index), index)
                for line, index in wide
                if _cell(cells, index)
            ]
        for line, name, text, column_index in values:
            row = Row(number, given, place=place.place, order=order, line_name=name, text=text)
            rows.append(row)
            if line is None:
                row.refusal.append(
                    f"No line of the mapping is named “{name}”." if name else "No line is named."
                )
                continue
            if order.test_revision_id not in components:
                components[order.test_revision_id] = {
                    c.component_id: c for c in revision_components(order.test_revision)
                }
            revision = components[order.test_revision_id]
            component = revision.get(line.component_id)
            if component is None or not enterable(component):
                row.refusal.append("The test revision ordered has no such line to enter.")
                continue
            row.component = component
            if order.accession.is_cancelled or order.status == OrderStatus.CANCELLED:
                row.refusal.append("The order is cancelled.")
            elif order.status not in OPEN_STATUSES or closure(order) is not None:
                row.refusal.append("The order no longer takes results.")
            elif (order.pk, component.component_id) in saved and not left.get(
                (order.pk, component.component_id)
            ):
                row.refusal.append(
                    "This line already has a result. Change it on the order, with a reason."
                )
            elif not text:
                row.refusal.append("The row gives no value.")
            elif (order.pk, component.component_id) in seen:
                row.refusal.append(
                    f"Row {seen[order.pk, component.component_id]} already gives this line."
                )
            if row.refusal:
                continue
            seen[order.pk, component.component_id] = number
            row.left = left.get((order.pk, component.component_id), ())
            if (number, column_index + 1) in table.errors:
                row.refusal.append(f"The workbook cell holds an error ({text}).")
            elif component.kind == ResultKind.NUMERIC:
                row.value, problem = _number(text, number, column_index, table, mapping)
                if problem:
                    row.refusal.append(problem)
            elif component.kind == ResultKind.CHOICE:
                if component.choice_list_id not in offered:  # one query per list, not per row
                    offered[component.choice_list_id] = list(
                        offered_choice_values(component.choice_list_id)
                    )
                choices = offered[component.choice_list_id]
                row.value = _choice(text, choices)
                if row.value is None:
                    row.refusal.append(f"“{text}” is not a choice of {component.name}.")
            else:
                row.value = text
    return rows, []


def _shown(rows):
    """The units and choice values the import draws, with their revisions now."""
    unit_ids, list_ids = set(), set()
    for row in rows:
        if row.order is None:
            continue
        for component in revision_components(row.order.test_revision):
            if component.unit_id:
                unit_ids.add(component.unit_id)
            if component.choice_list_id:
                list_ids.add(component.choice_list_id)
    units = dict(Unit.objects.filter(pk__in=unit_ids).values_list("pk", "revision"))
    values = {}
    for list_id in sorted(list_ids):
        values.update({value.pk: value.revision for value in offered_choice_values(list_id)})
    return ShownClaim(units, values)


def _fingerprint(actor, run, mapping, sha256, name, rows, shown):
    state = [
        actor.pk,
        name,
        run.pk,
        run.revision,
        mapping.pk,
        sha256,
        sorted(shown.units.items()),
        sorted(shown.values.items()),
        [
            [
                row.row,
                row.identifier,
                row.order.pk if row.order else None,
                row.order.revision if row.order else None,
                row.order.accession.revision if row.order else None,
                row.order.specimen.revision if row.order else None,
                row.order.specimen.subject_id if row.order else None,
                row.order.specimen.subject.animal_id if row.order else None,
                getattr(row.order.specimen.subject.animal, "revision", None) if row.order else None,
                row.component.component_id if row.component else None,
                row.text,
                list(row.left),
                row.refusal,
            ]
            for row in rows
        ],
    ]
    return hashlib.sha256(json.dumps(state, sort_keys=True, default=str).encode()).hexdigest()


def _messages(error):
    if hasattr(error, "message_dict"):
        return error.message_dict
    return {NON_FIELD_ERRORS: error.messages}


def _save(current, run, rows, shown):
    """Save each order's values: its first values together, and the values it enters again
    together for each set of runs they were left on, with the reason naming them. A line
    save_results refuses is left out and the rest of its group tried again. Every refusal is
    written on its row. Returns {order id: {component id: the Result saved}}."""
    groups = {}
    for row in rows:
        if row.sets:
            groups.setdefault((row.order.accession_id, row.order.pk), {}).setdefault(
                row.left, []
            ).append(row)
    done = {}
    for accession, pk in sorted(groups):
        order = next(iter(groups[accession, pk].values()))[0].order
        if evidence(current, order, "entry") is None:
            _not_authorized(groups[accession, pk])
            continue
        try:
            # One savepoint per order. save_results checks the grant again; if it refuses (a
            # grant that ends as the laboratory's day changes in between), this order's rows are
            # refused, none of its values are kept and the other orders are imported.
            with transaction.atomic():
                saved = _save_order(current, run, groups[accession, pk], shown)
        except PermissionDenied:
            _not_authorized(groups[accession, pk])
        else:
            if saved:
                done[pk] = saved
    return done


def _not_authorized(by_left):
    """save_results refuses the order: say so on each of its rows not refused already."""
    for pending in by_left.values():
        for row in pending:
            if not row.refusal:
                row.refusal.append(NOT_AUTHORIZED)


def _save_order(current, run, by_left, shown):
    """Save one order's rows, grouped by the runs they were left on. Returns {component id:
    the Result saved}."""
    done = {}
    revision = None
    for left, pending in sorted(by_left.items()):
        reason = AGAIN.format(run=run.number, left=", ".join(left)) if left else ""
        while pending:
            order = pending[0].order
            try:
                saved = save_results(
                    actor=current,
                    order_id=order.pk,
                    expected_revision=order.revision if revision is None else revision,
                    lines={row.component.component_id: Line(value=row.value) for row in pending},
                    shown=shown,
                    reason=reason,
                )
            except ValidationError as exc:
                problems = _messages(exc)
                refused = []
                for row in pending:
                    messages = problems.get(f"line-{row.component.component_id}")
                    if messages:
                        row.refusal.extend(messages)
                        refused.append(row)
                if not refused:  # nothing names a line: the whole group is refused
                    general = [m for messages in problems.values() for m in messages]
                    for row in pending:
                        row.refusal.extend(general)
                    refused = pending
                pending = [row for row in pending if row not in refused]
            else:
                revision = saved.order.revision
                done.update({r.component_id: r for r in saved.results})
                break
    return done


def _locks(run, current):
    accessions = sorted({place.order.accession_id for place in current if place.order})
    list(Accession.objects.select_for_update().filter(pk__in=accessions).order_by("pk"))
    share_lock(
        Animal,
        sorted(
            {
                place.order.specimen.subject.animal_id
                for place in current
                if place.order and place.order.specimen.subject.animal_id
            }
        ),
    )


class _RolledBack(Exception):
    pass


def _evaluate(current, run_id, data, name, *, keep):
    """Read the file onto the run and save what it sets; roll it all back unless `keep`. The file
    is parsed before the run is locked (a run's test and a saved mapping never change)."""
    run = Run.objects.filter(pk=run_id).only("test_id", "decision").first()
    if run is None:
        raise ValidationError(STALE)
    if run.decision:
        raise ValidationError(DECIDED)
    mapping = mapping_of(run.test_id)
    if mapping is None:
        raise ValidationError(NO_MAPPING)
    sha256 = hashlib.sha256(data).hexdigest()
    try:
        table = reading.read(data, name=name, delimiter=mapping.delimiter)
    except ValidationError as exc:
        table, file_errors = None, exc.messages
    share_lock(Run, [run_id])
    run = Run.objects.select_related("test").filter(pk=run_id).first()
    if run is None:
        raise ValidationError(STALE)
    if run.decision:
        raise ValidationError(DECIDED)
    if table is None:
        return Outcome(run, mapping, [], file_errors, sha256)
    current_places = places(run)
    _locks(run, current_places)
    current_places = places(run)  # read again under the locks
    rows, file_errors = _plan(run, mapping, table, current_places)
    outcome = Outcome(run, mapping, rows, file_errors, sha256, table.kind, len(table.rows))
    if file_errors:
        return outcome
    shown = _shown(rows)
    # save_results reads each order again under its own lock: the rows keep the revisions read
    # here, before saving, which the fingerprint binds.
    if keep:
        outcome.saved = _save(current, run, rows, shown)
    else:
        try:
            with transaction.atomic():
                _save(current, run, rows, shown)
                raise _RolledBack
        except _RolledBack:
            pass
    outcome.fingerprint = _fingerprint(current, run, mapping, sha256, name, rows, shown)
    return outcome


def _entrant(actor):
    require_entrant(actor)
    return holding(actor)


@transaction.atomic
def preview(*, actor, run_id, data, name):
    """What importing `data` onto the run would set, row by row, saving nothing. Its token, when
    something would be set, is what import_file needs."""
    if type(run_id) is not int or not isinstance(data, bytes):
        raise ValidationError(STALE)
    with _entrant(actor) as current:
        if current is None:
            raise PermissionDenied
        require_entrant(current)
        outcome = _evaluate(current, run_id, data, name, keep=False)
        if outcome.setting and not outcome.file_errors:
            outcome.token = signing.dumps(
                {"fingerprint": outcome.fingerprint, "sha256": outcome.sha256},
                salt=SALT,
            )
        return outcome


@transaction.atomic
def import_file(*, actor, run_id, data, name, token):
    """Import the file the preview read: everything it said, or nothing."""
    if type(run_id) is not int or not isinstance(data, bytes) or not isinstance(name, str):
        raise ValidationError(STALE)
    try:
        claim = signing.loads(token, salt=SALT, max_age=MAX_AGE)
    except signing.BadSignature, TypeError:
        raise ValidationError(STALE) from None
    with _entrant(actor) as current:
        if current is None:
            raise PermissionDenied
        require_entrant(current)
        outcome = _evaluate(current, run_id, data, name, keep=True)
        if outcome.file_errors or claim.get("sha256") != outcome.sha256:
            raise ValidationError(STALE)
        if claim.get("fingerprint") != outcome.fingerprint:
            raise ValidationError(STALE)
        if not outcome.setting:
            raise ValidationError(NOTHING)
        now = timezone.now()
        result_file = ResultFile.objects.create(
            run=outcome.run,
            mapping=outcome.mapping,
            original_name=clean_name(name) or "result file",
            kind=outcome.kind,
            size=len(data),
            sha256=outcome.sha256,
            row_count=outcome.row_count,
            imported_by=current,
            imported_at=now,
        )
        ResultFileBlob.objects.create(file=result_file, data=data)
        values = []
        for row in outcome.setting:
            values.append((row, outcome.saved[row.order.pk][row.component.component_id]))
        revisions = {
            (r.result_id, r.number): r.pk
            for r in ResultRevision.objects.filter(
                result_id__in=[result.pk for _, result in values]
            )
        }
        ImportedValue.objects.bulk_create(
            ImportedValue(
                file=result_file,
                row=row.row,
                order=row.order,
                component_id=row.component.component_id,
                revision_id=revisions[result.pk, result.revision],
                value_text=row.text,
            )
            for row, result in values
        )
        record_event(
            actor=current,
            action="imports.file_imported",
            obj=result_file,
            after={
                "run": outcome.run.pk,
                "mapping": outcome.mapping.pk,
                "mapping_version": outcome.mapping.version,
                "name": result_file.original_name,
                "sha256": outcome.sha256,
                "size": len(data),
                "rows": outcome.row_count,
                "values": len(values),
                "refused": len(outcome.refused),
                "orders": sorted({row.order.pk for row in outcome.setting}),
            },
        )
        return result_file
