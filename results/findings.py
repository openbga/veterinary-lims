"""Passive records of supplied findings on existing numbered references.

Only the immutable reference number and the laboratory's own labels are displayed.
A missing identification is an explicit pending state, independent of local terms.
"""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_noop

from accessions.specimen_models import DerivedKind, Specimen
from catalog.models import ResultKind
from jobs.locks import share_lock

from .models import Result

GROWTH = "Growth"
NO_GROWTH = "No growth"
PENDING = "Identification pending"
UNKNOWN = "Choose an existing reference on this order's specimen."
AMOUNT_NEEDED = "Give the supplied amount for each referenced finding."
NOT_OFFERED = "Choose an active value from this field's list."
CHANGED = "This local code changed. Check the value and save again."
# Worded on the derived specimen's form (core.language).
KIND_IN_USE = gettext_noop("A current result refers to this record. Keep its kind.")
FIELDS = ("amount", "identification")


@dataclass(frozen=True)
class Reference:
    specimen: int
    amount: int
    identification: int | None = None


def references(order):
    """The caller has authorized the order. Its own immediate children only."""
    return Specimen.objects.filter(
        accession_id=order.accession_id,
        parent_id=order.specimen_id,
        kind=DerivedKind.ISOLATE,
    ).order_by("sequence")


def keep_reference_kind(specimen, previous):
    """Under the accession lock, refuse reclassification while a finding uses the record."""
    if (
        previous == DerivedKind.ISOLATE
        and Result.objects.filter(
            order__specimen_id=specimen.parent_id, findings__contains=[{"specimen": specimen.pk}]
        ).exists()
    ):
        raise ValidationError({"kind": KIND_IN_USE})


def _key(value):
    return type(value) is int and 0 < value < 2**63


def validate(line, given):
    """Refuse mismatched fields and malformed or duplicate references before locking."""
    if line.kind != ResultKind.CULTURE:
        if given.findings:
            raise ValidationError("Only a culture result takes numbered references.")
        return
    if given.value not in ("", None, GROWTH, NO_GROWTH):
        raise ValidationError("Choose Growth or No growth.")
    if given.value == GROWTH and not given.findings:
        raise ValidationError("Growth needs an existing reference and its supplied amount.")
    if given.value != GROWTH and given.findings:
        raise ValidationError(
            "Only Growth can include a reference. Clear the amount and identification."
        )
    seen = set()
    for item in given.findings:
        if not isinstance(item, Reference) or not _key(item.specimen) or item.specimen in seen:
            raise ValidationError(UNKNOWN)
        seen.add(item.specimen)
        if not _key(item.amount):
            raise ValidationError(AMOUNT_NEEDED)
        if item.identification is not None and not _key(item.identification):
            raise ValidationError(NOT_OFFERED)


def saved_rows(result):
    return {row["specimen"]: row for row in (result.findings or [])} if result else {}


def selected(row, field):
    return (row.get(field) or {}).get("id")


def changed(given, result):
    saved = saved_rows(result)
    return len(given) != len(saved) or any(
        item.specimen not in saved
        or any(selected(saved[item.specimen], field) != getattr(item, field) for field in FIELDS)
        for item in given
    )


def held_references(order, given_lines, given, errors, *, claims_only=False):
    """Lock eligible references. Compare selected terms even on an otherwise invalid line."""
    by_line = {}
    for line in given_lines:
        entry = given[line.component_id]
        if not claims_only:
            try:
                validate(line, entry)
            except ValidationError as exc:
                errors.setdefault(f"line-{line.component_id}", []).extend(exc.messages)
        if line.kind == ResultKind.CULTURE and entry.findings:
            by_line[line.component_id] = tuple(
                item
                for item in entry.findings
                if isinstance(item, Reference) and _key(item.specimen)
            )
    ids = {item.specimen for items in by_line.values() for item in items}
    if not ids:
        return {}, {}
    rows = references(order).filter(pk__in=ids)
    share_lock(Specimen, rows.values_list("pk", flat=True))
    held = {row.pk: row for row in rows}
    for pk, items in by_line.items():
        if any(item.specimen not in held for item in items):
            errors.setdefault(f"line-{pk}", []).append(UNKNOWN)
    return held, by_line


def choice_ids(by_line):
    return {
        code
        for items in by_line.values()
        for item in items
        for code in (item.amount, item.identification)
        if _key(code)
    }


def choice_errors(line, items, choices, saved, shown):
    """Compare the selected codes in the locked save or the page's final reading."""
    previous = saved_rows(saved)
    for item in items:
        old = previous.get(item.specimen, {})
        for field in FIELDS:
            code = getattr(item, field)
            if not _key(code):
                continue
            name = f"line-{line.component_id}-{item.specimen}-{field}"
            choice = choices.get(code)
            if choice is None or choice.choice_list_id != line.culture[field]["id"]:
                yield name, NOT_OFFERED
                continue
            if not choice.is_active and selected(old, field) != code:
                yield name, NOT_OFFERED
            if shown.values.get(code) != choice.revision:
                yield name, CHANGED


def snapshot(items, held, choices, result):
    """Changing one selection never relabels the other saved selections."""
    if not items:
        return None
    previous = saved_rows(result)
    rows = []
    for item in sorted(items, key=lambda row: held[row.specimen].sequence):
        old = previous.get(item.specimen, {})
        row = {"specimen": item.specimen, "reference": held[item.specimen].display_code}
        for field in FIELDS:
            code = getattr(item, field)
            if code is None:
                row[field] = None
            elif selected(old, field) == code:
                row[field] = old[field]
            else:
                value = choices[code]
                row[field] = {
                    "id": code,
                    "code": value.code,
                    "label": value.label,
                    "revision": value.revision,
                }
        rows.append(row)
    return rows


def label(value):
    return f"{value['label']} ({value['code']})"


def describe(row):
    identification = row["identification"]
    text = f"Identification {label(identification)}" if identification else PENDING
    return f"{row['reference']} · Amount {label(row['amount'])} · {text}"
