"""Portable current catalog records. A file has one shape and never uses database ids.

Only the CSV envelope is shared. Each shape lists exactly the fields it can transfer, including
retired records. References use local codes except for breeds (a name within a species) and
units (the exact symbol). The creator of a file names its source separately from the source of
an interval's limits. No spreadsheet expressions are evaluated.
"""

import csv
import hashlib
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from django.core.exceptions import ValidationError
from django.db.models import Prefetch

from animals.models import Breed, Species
from animals.services import BREED_FIELDS, SPECIES_FIELDS, normalise_code

from . import intervals
from .models import Component, Panel, ReferenceInterval, SpecimenType, Test, Unit
from .services import SPECIMEN_TYPE_FIELDS, UNIT_FIELDS

MAX_BYTES = 1024 * 1024
MAX_ROWS = 1000
MAX_COMPONENTS = 1000
STARTER_SOURCE = "OpenBGA Veterinary LIMS invented example"
EXPORT_SOURCE = "OpenBGA Veterinary LIMS catalog export"
COMPONENT_FIELDS = ("code", "name", "kind", "unit", "decimals", "choice_list", "order", "is_active")


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    fields: tuple
    requires: str
    example: tuple

    @property
    def schema(self):
        return f"vl.catalog.{self.key}/1"

    @property
    def columns(self):
        return ("schema", "file_source", *self.fields)


FORMATS = {
    fmt.key: fmt
    for fmt in (
        Format(
            "species",
            "Species",
            ("code", *SPECIES_FIELDS),
            "None",
            ("EX-SP", "Example species", "", "other", False, True),
        ),
        Format(
            "breeds",
            "Breeds",
            ("species", *BREED_FIELDS),
            "Species",
            ("EX-SP", "Example breed", "", True),
        ),
        Format(
            "specimen-types",
            "Specimen types",
            ("code", *SPECIMEN_TYPE_FIELDS),
            "None",
            ("EX-TYPE", "Example type", "", "ambient", False, True),
        ),
        Format(
            "units",
            "Units",
            ("code", *UNIT_FIELDS),
            "None",
            ("EX-U", "exU", "", "Invented unit", True),
        ),
        Format(
            "tests",
            "Tests",
            (
                "code",
                "name",
                "section",
                "species",
                "specimen_types",
                "turnaround",
                "submitter_note",
                "is_active",
                "components",
            ),
            "Sections, specimen types and any named species, units or choice lists",
            (
                "EX-TEST",
                "Example test",
                "EXAMPLE",
                ["EX-SP"],
                ["EX-TYPE"],
                "",
                "",
                True,
                [
                    {
                        "code": "A",
                        "name": "Example A",
                        "kind": "numeric",
                        "unit": "exU",
                        "decimals": 2,
                        "choice_list": None,
                        "order": 1,
                        "is_active": True,
                    },
                ],
            ),
        ),
        Format(
            "panels",
            "Panels",
            ("code", "name", "tests", "species", "is_active"),
            "Tests and any named species",
            ("EX-PANEL", "Example panel", ["EX-TEST"], ["EX-SP"], True),
        ),
        Format(
            "intervals",
            "Reference intervals",
            (
                "test",
                "component",
                "species",
                "breed",
                "sex",
                "age_from",
                "age_from_unit",
                "age_under",
                "age_under_unit",
                "low",
                "high",
                "unit",
                "source",
                "valid_from",
                "valid_to",
                "is_demo",
                "occurrence",
            ),
            "Tests, species and any named breeds and units",
            (
                "EX-TEST",
                "A",
                "EX-SP",
                "Example breed",
                "",
                "",
                "",
                "",
                "",
                "0.50",
                "",
                "exU",
                STARTER_SOURCE,
                "2000-01-01",
                "2000-01-01",
                True,
                1,
            ),
        ),
    )
}


def interval_key(values):
    """Match immutable subject and first day. Withdrawals can share both with a replacement."""
    return tuple(
        values[name]
        for name in (
            "test",
            "component",
            "species",
            "breed",
            "sex",
            "age_from",
            "age_from_unit",
            "age_under",
            "age_under_unit",
            "valid_from",
        )
    )


def interval_values(obj):
    return {
        "test": obj.component.test.code,
        "component": obj.component.code,
        "species": obj.species.code,
        "breed": obj.breed.name if obj.breed_id else "",
        "sex": obj.sex,
        "age_from": intervals.age_amount(obj, "from") or "",
        "age_from_unit": obj.age_from_unit,
        "age_under": intervals.age_amount(obj, "under") or "",
        "age_under_unit": obj.age_under_unit,
        "low": obj.low,
        "high": obj.high,
        "unit": obj.unit.symbol if obj.unit_id else "",
        "source": obj.source,
        "valid_from": obj.valid_from,
        "valid_to": obj.valid_to,
        "is_demo": obj.is_demo,
    }


def component_values(obj):
    return {
        "code": obj.code,
        "name": obj.name,
        "kind": obj.kind,
        "unit": obj.unit.symbol if obj.unit_id else None,
        "decimals": obj.decimals,
        "choice_list": obj.choice_list.code if obj.choice_list_id else None,
        "order": obj.order,
        "is_active": obj.is_active,
    }


def _codes(manager):
    return sorted(obj.code for obj in manager.all())


def _records(kind):
    if kind == "breeds":
        for obj in Breed.objects.select_related("species").order_by("species__code", "name"):
            yield {
                "species": obj.species.code,
                "name": obj.name,
                "code": obj.code,
                "is_active": obj.is_active,
            }
    elif kind == "tests":
        components = Component.objects.select_related("unit", "choice_list").order_by(
            "order", "code"
        )
        for obj in (
            Test.objects.order_by("code")
            .select_related("section")
            .prefetch_related(
                "species", "specimen_types", Prefetch("components", queryset=components)
            )
        ):
            yield {
                "code": obj.code,
                "name": obj.name,
                "section": obj.section.code,
                "species": _codes(obj.species),
                "specimen_types": _codes(obj.specimen_types),
                "turnaround": obj.turnaround,
                "submitter_note": obj.submitter_note,
                "is_active": obj.is_active,
                "components": [component_values(line) for line in obj.components.all()],
            }
    elif kind == "panels":
        for obj in Panel.objects.order_by("code").prefetch_related("tests", "species"):
            yield {
                "code": obj.code,
                "name": obj.name,
                "tests": _codes(obj.tests),
                "species": _codes(obj.species),
                "is_active": obj.is_active,
            }
    elif kind == "intervals":
        counts = Counter()
        for obj in ReferenceInterval.objects.select_related(
            "component__test", "species", "breed", "unit"
        ).order_by("component__test__code", "component__code", "species__code", "valid_from", "pk"):
            values = interval_values(obj)
            key = interval_key(values)
            counts[key] += 1
            yield {**values, "occurrence": counts[key]}
    else:
        model = {"species": Species, "specimen-types": SpecimenType, "units": Unit}[kind]
        yield from model.objects.order_by("code").values(*FORMATS[kind].fields)


# Apostrophe quotes are themselves escaped, so a literal leading quote survives any number
# of exports. Negative limits are Decimal values, never interpreted as a text expression.
QUOTE_PREFIXES = ("'", "=", "+", "-", "@", "\t", "\r", "\n", "＝", "＋", "－", "＠")


def _cell(value):
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str) and value.lstrip().startswith(QUOTE_PREFIXES):
        return "'" + value
    return value


def write_file(kind, *, starter=False):
    fmt = FORMATS[kind]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(fmt.columns)
    if starter:
        writer.writerow([fmt.schema, STARTER_SOURCE, *map(_cell, fmt.example)])
    else:
        for values in _records(kind):
            writer.writerow([fmt.schema, EXPORT_SOURCE, *(_cell(values[n]) for n in fmt.fields)])
    return stream.getvalue().encode("utf-8-sig")


def export_warning(kind, data):
    """The complete download may need several imports, or a single record entered by hand."""
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    components = rows = 0
    try:
        for row in reader:
            rows += 1
            if kind == "tests":
                count = len(json.loads(row["components"]))
                if count > MAX_COMPONENTS:
                    return (
                        f"Test {row['code']} exceeds {MAX_COMPONENTS} components. "
                        "Transfer this test by hand before importing dependent files."
                    )
                components += count
    except csv.Error:
        return (
            f"A cell near line {reader.reader.line_num} exceeds {csv.field_size_limit():,} "
            "characters. Transfer that record by hand and split the rest between records."
        )
    if rows > MAX_ROWS or components > MAX_COMPONENTS or len(data) > MAX_BYTES:
        return (
            f"Split this file between complete records before importing. Keep the header "
            f"and file order. Use at most {MAX_ROWS:,} rows, {MAX_COMPONENTS:,} components "
            f"and {MAX_BYTES // 1024} KiB per file."
        )
    return ""


def component_details(line):
    return ", ".join(
        f"{key} = {value}" for key, value in line.items() if key != "code" and value is not None
    )


@dataclass
class Row:
    line: int
    values: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    action: str = ""
    changes: list = field(default_factory=list)

    @property
    def details(self):
        for key, value in self.values.items():
            if value is None or value == "":
                continue
            if key == "components":
                for line in value:
                    yield line["code"], component_details(line)
            elif isinstance(value, list):
                yield key, ", ".join(value) or "Every species"
            else:
                yield key, str(value).lower() if isinstance(value, bool) else str(value)

    @property
    def identifier(self):
        v = self.values
        if "component" in v:
            parts = [
                f"{v['test']}/{v['component']}",
                v["species"],
                v["breed"] or "Every breed",
                v["sex"] or "Every sex",
            ]
            if v["age_from"]:
                parts.append(f"from {v['age_from']} {v['age_from_unit']}")
            if v["age_under"]:
                parts.append(f"under {v['age_under']} {v['age_under_unit']}")
            if not v["age_from"] and not v["age_under"]:
                parts.append("Every age")
            parts.extend((str(v["valid_from"]), f"Occurrence {v['occurrence']}"))
            return " · ".join(parts)
        if "species" in v and "code" in v and "components" not in v and "tests" not in v:
            return f"{v['species']} · {v['name']}"
        return v.get("code", "")


@dataclass
class Preview:
    kind: str
    sha256: str
    size: int
    source: str = ""
    rows: list = field(default_factory=list)
    file_errors: list = field(default_factory=list)
    token: str = ""

    @property
    def counts(self):
        counts = Counter(row.action if not row.errors else "refused" for row in self.rows)
        return {name: counts[name] for name in ("created", "updated", "unchanged", "refused")}

    @property
    def ordered_rows(self):
        return sorted(self.rows, key=lambda row: not row.errors)

    @property
    def ok(self):
        return bool(self.rows) and not self.file_errors and not any(row.errors for row in self.rows)

    @property
    def ready(self):
        return self.ok and any(row.action != "unchanged" for row in self.rows)


def _text(value):
    if not isinstance(value, str) or "\0" in value or re.search("[\ud800-\udfff]", value):
        raise ValueError
    return value.strip()


def _object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _components(items):
    seen = set()
    for index, line in enumerate(items, 1):
        if not isinstance(line, dict) or line.keys() != set(COMPONENT_FIELDS):
            raise ValidationError(
                f"Component {index} needs exactly these fields: {', '.join(COMPONENT_FIELDS)}."
            )
        try:
            for key in ("code", "name", "kind", "unit", "choice_list"):
                if key in ("unit", "choice_list") and line[key] is None:
                    continue
                value = _text(line[key])
                if not value:
                    raise ValueError
                line[key] = normalise_code(value) if key in ("code", "choice_list") else value
            if type(line["is_active"]) is not bool or type(line["order"]) is not int:
                raise ValueError
            if line["decimals"] is not None and type(line["decimals"]) is not int:
                raise ValueError
        except ValueError:
            raise ValidationError(
                f"Component {index} needs text, whole numbers and a true or false status. "
                "Use null for an absent unit, choice list or decimal count."
            ) from None
        if line["code"] in seen:
            raise ValidationError(f"Component {index} repeats a component code.")
        seen.add(line["code"])
    return items


def _array(name, text):
    try:
        items = json.loads(text, object_pairs_hook=_object)
        if not isinstance(items, list):
            raise ValueError
        if name == "components":
            return _components(items)
        codes = [normalise_code(_text(code)) for code in items]
        if "" in codes or len(codes) != len(set(codes)):
            raise ValueError
        return sorted(codes)
    except ValueError, RecursionError:
        raise ValidationError(
            f"{name} needs a JSON array of distinct codes or components."
        ) from None


def _convert(kind, name, text):
    text = text.strip()
    if text.startswith("'") and text[1:].lstrip().startswith(QUOTE_PREFIXES):
        text = text[1:]
    if name in ("is_active", "neutered_sex_values", "divisible", "is_demo"):
        if text.lower() not in {"true", "false"}:
            raise ValidationError(f"{name} must be true or false.")
        return text.lower() == "true"
    if name in ("tests", "components", "specimen_types") or (
        name == "species" and kind in {"tests", "panels"}
    ):
        return _array(name, text)
    if name in ("code", "test", "component", "species", "section"):
        return normalise_code(text)
    if name in ("valid_from", "valid_to"):
        if name == "valid_to" and not text:
            return None
        try:
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
                raise ValueError
            return date.fromisoformat(text)
        except ValueError:
            raise ValidationError(f"{name} must be a date written as YYYY-MM-DD.") from None
    if name == "occurrence":
        if not re.fullmatch(r"[1-9][0-9]{0,8}", text):
            raise ValidationError("occurrence must be a whole number from 1.")
        return int(text)
    if name in ("low", "high", "age_from", "age_under"):
        if text and not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", text):
            raise ValidationError(f"{name} needs a decimal number or a blank cell.")
        if name in ("low", "high"):
            return intervals._limit(text, name)
    return text


def messages(exc):
    if hasattr(exc, "error_dict"):
        return [
            message if key == "__all__" else f"{key}: {message}"
            for key, errors in exc.message_dict.items()
            for message in errors
        ]
    return list(exc.messages)


def parse(kind, data):
    fmt = FORMATS[kind]
    preview = Preview(kind, hashlib.sha256(data).hexdigest(), len(data))
    if len(data) > MAX_BYTES:
        preview.file_errors.append(f"Split the file into parts of at most {MAX_BYTES // 1024} KiB.")
        return preview
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        preview.file_errors.append("Save the CSV as UTF-8 and choose it again.")
        return preview
    if "\0" in text:
        preview.file_errors.append("Remove NUL characters from the CSV.")
        return preview
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        names = next(reader, [])
        if len(names) != len(fmt.columns) or sorted(names) != sorted(fmt.columns):
            preview.file_errors.append(
                f"Line 1 needs each {fmt.label.lower()} column once: {', '.join(fmt.columns)}."
            )
            return preview
        count = 0
        while True:
            line = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            if not cells:
                continue
            if len(preview.rows) >= MAX_ROWS:
                preview.file_errors.append(f"Split the file into parts of at most {MAX_ROWS} rows.")
                break
            row = Row(line)
            preview.rows.append(row)
            if len(cells) != len(names):
                row.errors.append(f"Expected {len(names)} cells, found {len(cells)}.")
                continue
            values = dict(zip(names, cells, strict=True))
            if values["schema"] != fmt.schema:
                row.errors.append(f"Use the {fmt.schema} format.")
            source = values["file_source"].strip()
            if not source or len(source) > 120 or (preview.source and source != preview.source):
                row.errors.append("Give the same file_source of 1 to 120 characters on every row.")
            else:
                preview.source = source
            for name in fmt.fields:
                try:
                    row.values[name] = _convert(kind, name, values[name])
                except ValidationError as exc:
                    row.errors.extend(messages(exc))
                    row.values[name] = ""
            count += len(row.values.get("components", []))
            if count > MAX_COMPONENTS:
                preview.file_errors.append(f"Use at most {MAX_COMPONENTS} components per file.")
                break
    except csv.Error:
        preview.file_errors.append(
            f"Check CSV quoting and cell length near line {reader.line_num}. "
            f"A cell holds at most {csv.field_size_limit()} characters."
        )
    if not preview.rows and not preview.file_errors:
        preview.file_errors.append("Add at least one row below the header.")
    return preview
