"""One declaration for each look-up: its input, every field it can return with that field's
class, and the description an assistant reads (docs/assistant-access.md).

A field without a class cannot be declared, and an answer with a field its look-up does not
declare is refused before it leaves (assistants.tests.test_lookups checks every look-up). The
wording and the declarations are fixed text in the code; nothing from a record or a client
becomes part of them.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import KW_ONLY, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from functools import cached_property

from django.urls import reverse
from django.utils import timezone

from .base import origin
from .models import Disclosure, Group

PAGE_LIMIT = 50
DEFAULT_LIMIT = 25
_MAX_OFFSET = 2_147_483_647
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class Unavailable(Exception):
    """The same answer for a missing record and one the person may not open."""


class InvalidArguments(Exception):
    """Arguments outside the look-up's declared input. Never carries what was sent."""


@dataclass(frozen=True)
class Context:
    user: object
    classes: frozenset[str]
    groups: frozenset[str] = frozenset()
    tools: tuple[str, ...] = ()

    def url(self, route, *args):
        return origin() + reverse(route, args=args)


@dataclass(frozen=True)
class Result:
    data: dict | list[dict]
    _: KW_ONLY
    record: object = None  # the record a look-up opened, kept by its type and id
    next_offset: int | None = None


def page(rows, offset, limit):
    """At most `limit` rows from `offset`, and the offset of the next page or None."""
    found = list(rows[offset : offset + limit + 1])
    return found[:limit], (offset + limit if len(found) > limit else None)


def text(value):
    """Dates, times and exact quantities as text: a Decimal keeps the places it was typed with."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return timezone.localtime(value).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


_TYPES = {"string": str, "integer": int, "boolean": bool, "object": dict}


@dataclass(frozen=True)
class Field:
    label: str
    disclosure: str
    kind: str = "string"
    _: KW_ONLY
    many: bool = False
    children: Mapping[str, Field] | None = None
    nullable: bool = False

    def __post_init__(self):
        if self.disclosure not in Disclosure.values or not self.label:
            raise ValueError("Every field a look-up returns needs a label and a class.")
        if self.kind not in _TYPES:
            raise ValueError("Choose a supported field type.")
        if (self.kind == "object") != (self.children is not None):
            raise ValueError("Only an object field has fields of its own.")
        if self.children is not None:
            _check(self.children)

    def schema(self, classes):
        if self.children is not None:
            schema = _object(self.children, classes)
        else:
            schema = {"type": self.kind}
        if self.many:
            schema = {"type": "array", "items": schema, "maxItems": PAGE_LIMIT}
        if self.nullable:
            schema["type"] = [schema["type"], "null"]
        return {**schema, "description": self.label}

    def holds(self, value):
        if value is None:
            return self.nullable
        if self.many:
            return isinstance(value, list) and all(self._one(item) for item in value)
        return self._one(value)

    def _one(self, value):
        kind = _TYPES[self.kind]
        # A boolean is an int in Python; never accept one for the other.
        return isinstance(value, kind) and (kind is bool or not isinstance(value, bool))


def _check(fields):
    if not fields or not all(
        isinstance(name, str) and name and isinstance(item, Field) for name, item in fields.items()
    ):
        raise ValueError("A look-up must declare every field it returns.")


def _object(fields, classes):
    return {
        "type": "object",
        "properties": {
            name: item.schema(classes)
            for name, item in fields.items()
            if item.disclosure in classes
        },
        "additionalProperties": False,
    }


def labels(fields, classes, nested=False):
    """The labels of the fields returned under `classes`, a nested record's fields listed with
    it: "Sites: Site code, Site kind", deeper ones in brackets."""
    for item in fields.values():
        if item.disclosure not in classes:
            continue
        inner = list(labels(item.children, classes, True)) if item.children else []
        if not inner:
            yield item.label
        elif nested:
            yield f"{item.label} ({', '.join(inner)})"
        else:
            yield f"{item.label}: {', '.join(inner)}"


def offered_classes(fields, classes):
    for item in fields.values():
        if item.disclosure in classes:
            yield item.disclosure
            if item.children:
                yield from offered_classes(item.children, classes)


def _project(fields, row, classes, sent):
    if not isinstance(row, dict) or not row.keys() <= fields.keys():
        raise ValueError("A look-up returned an undeclared field.")
    if row.keys() != fields.keys():
        raise ValueError("A look-up left out a declared field.")
    data = {}
    for name, value in row.items():
        item = fields[name]
        if item.disclosure not in classes:
            continue
        if item.children is not None and value is not None:
            if item.many:
                value = [_project(item.children, child, classes, sent) for child in value]
            else:
                value = _project(item.children, value, classes, sent)
        elif not item.holds(value):
            raise ValueError("A look-up returned a value of another type than declared.")
        if item.many and value is not None and len(value) > PAGE_LIMIT:
            raise ValueError("A look-up returned more rows than a page holds.")
        sent.add(item.disclosure)
        data[name] = value
    return data


def _valid(schema, value):
    kind = schema["type"]
    if kind == "string":
        if not isinstance(value, str) or "\x00" in value:
            return False
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            return False
        if "enum" in schema:
            return value in schema["enum"]
        if schema.get("format") == "date":
            if not _DATE.fullmatch(value):
                return False
            try:
                date.fromisoformat(value)
            except ValueError:
                return False
        return schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 200)
    if kind == "integer":
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and schema.get("minimum", 0) <= value <= schema.get("maximum", _MAX_OFFSET)
        )
    if kind == "boolean":
        return isinstance(value, bool)
    raise ValueError("Choose a supported argument type.")


def string(description, *, max_length=80, choices=None):
    schema = {"type": "string", "description": description}
    if choices is not None:
        schema["enum"] = list(choices)
    else:
        schema.update(minLength=1, maxLength=max_length)
    return schema


def day(description):
    return {"type": "string", "format": "date", "description": description}


def integer(description):
    return {
        "type": "integer",
        "minimum": 1,
        "maximum": 9_223_372_036_854_775_807,
        "description": description,
    }


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    groups: tuple[str, ...]
    audience: str  # "staff", "portal" or "all"
    arguments: dict[str, dict]
    fields: dict[str, Field]
    handler: Callable[[Context, dict], Result]
    _: KW_ONLY
    required: tuple[str, ...] = ()
    many: bool = False
    record_type: str = ""  # the model label kept with the record a look-up opened
    order: str = field(default="")  # the stated order of a list's rows, in its description

    def __post_init__(self):
        if not set(self.groups) <= set(Group.values) or (not self.groups and self.name != "whoami"):
            raise ValueError("Every look-up belongs to a group of look-ups.")
        if self.audience not in {"staff", "portal", "all"}:
            raise ValueError("Choose who may use a look-up.")
        if not set(self.required) <= set(self.arguments):
            raise ValueError("Every required argument needs a declaration.")
        if {"offset", "limit"} & set(self.arguments):
            raise ValueError("A list declares its page by many=True.")
        for schema in self.arguments.values():
            if schema["type"] not in {"string", "integer", "boolean"}:
                raise ValueError("Choose a supported argument type.")
        _check(self.fields)
        if self.many and not self.order:
            raise ValueError("A list states the order of its rows.")

    @cached_property
    def input_schema(self):
        properties = dict(self.arguments)
        if self.many:
            properties.update(
                offset={
                    "type": "integer",
                    "minimum": 0,
                    "maximum": _MAX_OFFSET,
                    "default": 0,
                    "description": "Skip this many rows; use next_offset from the last page.",
                },
                limit={
                    "type": "integer",
                    "minimum": 1,
                    "maximum": PAGE_LIMIT,
                    "default": DEFAULT_LIMIT,
                    "description": f"Rows per page, at most {PAGE_LIMIT}.",
                },
            )
        return {
            "type": "object",
            "properties": properties,
            "required": list(self.required),
            "additionalProperties": False,
        }

    def full_description(self):
        if self.many:
            return f"{self.description} {self.order} At most {PAGE_LIMIT} rows a page."
        return self.description

    def arguments_of(self, raw):
        """The arguments as declared, with a list's page filled in; InvalidArguments otherwise."""
        if raw is None:
            raw = {}
        properties = self.input_schema["properties"]
        if not isinstance(raw, dict) or not raw.keys() <= properties.keys():
            raise InvalidArguments
        if not set(self.required) <= raw.keys():
            raise InvalidArguments
        args = {}
        for name, value in raw.items():
            schema = properties[name]
            # JSON Schema treats 1.0 as an integer; a slice or an id needs an actual one.
            if schema["type"] == "integer" and isinstance(value, float) and value.is_integer():
                value = int(value)
            if not _valid(schema, value):
                raise InvalidArguments
            args[name] = value
        if self.many:
            args.setdefault("offset", 0)
            args.setdefault("limit", DEFAULT_LIMIT)
        return args

    def output_schema(self, classes):
        row = _object(self.fields, classes)
        if not self.many:
            return row
        return {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": row, "maxItems": PAGE_LIMIT},
                "next_offset": {"type": ["integer", "null"], "minimum": 0},
            },
            "required": ["items", "next_offset"],
            "additionalProperties": False,
        }

    def describe(self, classes):
        return {
            "name": self.name,
            "title": self.title,
            "description": self.full_description(),
            "inputSchema": self.input_schema,
            "outputSchema": self.output_schema(classes),
            "annotations": {"readOnlyHint": True, "openWorldHint": False},
        }

    def project(self, result, classes):
        """The answer with only the fields of `classes`, and the classes it carries."""
        sent = set()
        if self.many:
            if not isinstance(result.data, list) or len(result.data) > PAGE_LIMIT:
                raise ValueError("A list returned more rows than a page holds.")
            data = {
                "items": [_project(self.fields, row, classes, sent) for row in result.data],
                "next_offset": result.next_offset,
            }
        else:
            data = _project(self.fields, result.data, classes, sent)
        return data, tuple(key for key in Disclosure.values if key in sent)
