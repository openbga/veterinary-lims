"""Code maps imported from a CSV file the laboratory prepares: a preview, then all rows or none.

The mechanism is OpenBGA Environmental LIMS's setup import (dataimport/importing.py), rewritten
for code maps. Every row goes through terminology.services.create_map, so the role check, the
overlap rule, the key's lock and the audit event are those of a map added by hand. This module
reads the file, converts the cells and puts the service's refusals on the row; it never writes a
map itself.

Preview runs the same service calls as the import inside a transaction that is always rolled
back, so it says exactly what the import would do and stores nothing. The import reads the file
again, refuses it if the maps of the keys it names changed since the preview (a signed claim the
preview issued, compared under the keys' locks), writes every row in one transaction and records
one summary event for the file with its checksum and counts. Any refused row writes nothing.

The file is untrusted input. It is read as UTF-8 (a byte-order mark allowed) or as UTF-16 with a
byte-order mark, at most MAX_BYTES and MAX_ROWS rows; anything else is refused with a message,
never a server error. Cells are text: one that looks like a spreadsheet formula (=, +, -, @) is
stored and shown as the text it is and never evaluated. The file's name and path are not read and
the file is not kept: the summary event records its SHA-256 and the counts, not the rows.

Locks, in the app's order (terminology.services): the acting account, then the advisory locks of
the buckets of every key the file names (never more than services.KEY_BUCKETS), in ascending
order, before the first row is written. Each row's own change then takes nothing new. A database
error (the server busy or out of a resource) rolls the whole file back and is a message.
"""

import base64
import binascii
import csv
import hashlib
import io
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, connection, transaction

from accounts.acting import holding
from catalog.contention import CONTENTION
from core.models import AuditEvent

from . import services
from .local_codes import clean_kind, clean_local_code
from .models import LocalKind
from .permissions import require_map_keeper

MAX_BYTES = 1024 * 1024
MAX_ROWS = 2000
SUMMARY_ACTION = "codemap.file_imported"
SUMMARY_TYPE = "terminology.import"
TOKEN_SALT = "terminology.import.preview"
TOKEN_MAX_AGE = 24 * 60 * 60  # seconds: a preview older than a day is read again
SHOWN_MAX = 40  # characters of a cell repeated in a message
NAMES_SHOWN = 5  # names a message lists before "and N more"
MAX_COLUMNS = 30  # cells in a row; a code map file has nine columns
MAX_CELL = 2000  # characters in a cell; the longest field, the note, takes 1000

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Column:
    name: str
    help: str
    required: bool = False


COLUMNS = (
    Column(
        "kind",
        "The kind of record: " + ", ".join(LocalKind.values) + ".",
        True,
    ),
    Column(
        "local_code",
        "The laboratory's code of the record. A breed, a test component and a result choice are "
        "written with the code they belong to first and a slash: DOG/BEAGLE, CBC/WBC, "
        "POS-NEG/POS.",
        True,
    ),
    Column("system", "The external code system, as on the code map pages.", True),
    Column("code", "The code in that system, exactly as the system writes it.", True),
    Column("display", "Optional. The system's display text for the code."),
    Column("release", "Optional. The release or version of the system the code comes from."),
    Column("valid_from", "The first day the map applies, as YYYY-MM-DD.", True),
    Column(
        "valid_to",
        "Optional. The first day the map no longer applies, as YYYY-MM-DD. Leave empty for no end.",
    ),
    Column("note", "Optional. Why this code was chosen, or a reference the laboratory keeps."),
)
NAMES = tuple(column.name for column in COLUMNS)
REQUIRED = tuple(column.name for column in COLUMNS if column.required)
# Service error keys and the column they come from.
FIELD_COLUMNS = {
    "local_kind": "kind",
    "local_code": "local_code",
    "system": "system",
    "code": "code",
    "display": "display",
    "system_release": "release",
    "valid_from": "valid_from",
    "valid_to": "valid_to",
    "note": "note",
}
ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)

STALE = (
    "The code maps of these records changed since the preview, or the preview is too old. Check "
    "the new preview and import again."
)
NOTHING_NEW = "Nothing to import: every row is already in the code maps. Nothing was changed."
ROW_ERRORS = "The file has {count} refused row(s) or problem(s). Nothing was imported."
DATABASE_FAILED = (
    "The database could not take this file just now. Nothing was imported. Try again in a few "
    "minutes, and report it if it happens again."
)


def shown(text):
    """A cell as a message repeats it: at most SHOWN_MAX characters. Pages escape it."""
    return text if len(text) <= SHOWN_MAX else text[: SHOWN_MAX - 1] + "…"


def listed(names):
    """Names as a message lists them: the first NAMES_SHOWN, each shortened, then "and N more"."""
    names = list(names)
    text = ", ".join(shown(name) for name in names[:NAMES_SHOWN])
    if len(names) > NAMES_SHOWN:
        text += f" and {len(names) - NAMES_SHOWN} more"
    return text


def _too_wide(cells):
    """A message when a row has more cells than MAX_COLUMNS or a cell longer than MAX_CELL."""
    if len(cells) > MAX_COLUMNS:
        return f"{len(cells)} cells; a code map file has at most {MAX_COLUMNS}."
    longest = max((len(cell) for cell in cells), default=0)
    if longest > MAX_CELL:
        return f"a cell of {longest} characters; a cell has at most {MAX_CELL}."
    return ""


@dataclass
class Row:
    line: int
    values: dict
    errors: list = field(default_factory=list)
    action: str = ""  # "create" | "unchanged"; "" when refused
    fields: dict = field(default_factory=dict)  # create_map's arguments

    @property
    def ok(self):
        return not self.errors

    @property
    def key(self):
        return (self.fields["local_kind"], self.fields["local_code"], self.fields["system"])


@dataclass
class Preview:
    sha256: str = ""
    size: int = 0
    rows: list = field(default_factory=list)
    file_errors: list = field(default_factory=list)
    token: str = ""

    @property
    def ok(self):
        return not self.file_errors and bool(self.rows) and all(row.ok for row in self.rows)

    @property
    def refused_rows(self):
        return [row for row in self.rows if row.errors]

    @property
    def error_count(self):
        return len(self.file_errors) + len(self.refused_rows)

    @property
    def counts(self):
        counted = Counter(row.action for row in self.rows if row.ok)
        return {
            "rows": len(self.rows),
            "created": counted["create"],
            "unchanged": counted["unchanged"],
            "refused": len(self.refused_rows),
        }

    @property
    def ordered_rows(self):
        """Refused rows first, so the first problem is at the top; then file order."""
        return self.refused_rows + [row for row in self.rows if row.ok]


def template_bytes():
    """The header row of a blank file, UTF-8 with a byte-order mark for spreadsheet programs."""
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n").writerow(NAMES)
    return ("﻿" + out.getvalue()).encode("utf-8")


def encode_payload(data):
    """The file's bytes as ASCII for a hidden form field between preview and import."""
    return base64.b64encode(data).decode("ascii")


def decode_payload(text):
    """The bytes a hidden field carries, or a ValidationError (never a server error)."""
    if not isinstance(text, str) or len(text) > (MAX_BYTES * 4) // 3 + 8:
        raise ValidationError("The file could not be read again. Choose it and preview it again.")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except binascii.Error, UnicodeEncodeError, ValueError:
        raise ValidationError(
            "The file could not be read again. Choose it and preview it again."
        ) from None


def decode(data):
    """The file's text: UTF-8 (a byte-order mark allowed), or UTF-16 with its byte-order mark.
    Raises ValidationError with a message for anything else."""
    if len(data) > MAX_BYTES:
        raise ValidationError(f"The file is larger than {MAX_BYTES // 1024} KiB. Split it.")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        raise ValidationError(
            "The file is not UTF-8 text. Save it from the spreadsheet as CSV UTF-8 and try again."
        ) from None
    if "\x00" in text:
        raise ValidationError("The file contains NUL characters: it is not a text CSV file.")
    return text


def _day(row, name, *, required):
    text = row.values.get(name, "")
    if not text:
        if required:
            row.errors.append(f"{name}: required.")
        return None
    if not ISO_DAY.fullmatch(text):
        row.errors.append(f"{name}: '{shown(text)}' is not a date written as YYYY-MM-DD.")
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        row.errors.append(f"{name}: '{shown(text)}' is not a date in the calendar.")
        return None


def _messages(exc):
    """A service's refusal as row messages, each naming its column."""
    if hasattr(exc, "error_dict"):
        return [
            message if name == "__all__" else f"{FIELD_COLUMNS.get(name, name)}: {message}"
            for name, messages in exc.message_dict.items()
            for message in messages
        ]
    return list(exc.messages)


def _read_row(row, seen):
    values = row.values
    for name in REQUIRED:
        if name not in ("valid_from",) and not values.get(name):
            row.errors.append(f"{name}: required.")
    kind = local = None
    if values.get("kind"):
        try:
            kind = clean_kind(values["kind"].lower())
        except ValidationError:
            row.errors.append(
                f"kind: '{shown(values['kind'])}' is not one of: {', '.join(LocalKind.values)}."
            )
    if kind is not None and values.get("local_code"):
        try:
            local = clean_local_code(kind, values["local_code"])
        except ValidationError as exc:
            row.errors += _messages(exc)
    valid_from = _day(row, "valid_from", required=True)
    valid_to = _day(row, "valid_to", required=False)
    if row.errors:
        return
    system = services.system_name(values["system"])
    row.fields = {
        "local_kind": kind.value,
        "local_code": local,
        "system": system,
        "code": values["code"],
        "display": values.get("display", ""),
        "system_release": values.get("release", ""),
        "valid_from": valid_from,
        "valid_to": valid_to,
        "note": values.get("note", ""),
    }
    identity = (kind.value, local, system.lower(), valid_from)
    if identity in seen:
        row.errors.append(
            f"Duplicate of line {seen[identity]}: one row per record, system and first day."
        )
        return
    seen[identity] = row.line


def parse(data):
    """Read the uploaded bytes into rows. Reads nothing from the database."""
    preview = Preview(sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    try:
        text = decode(data)
    except ValidationError as exc:
        preview.file_errors += exc.messages
        return preview
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        header = next(reader, None)
    except csv.Error:
        preview.file_errors.append("Line 1: the header row could not be read as CSV.")
        return preview
    if header is None:
        preview.file_errors.append("The file is empty.")
        return preview
    if problem := _too_wide(header):
        preview.file_errors.append(f"Line 1: the header has {problem}")
        return preview
    names = [name.strip().lower() for name in header]
    counted = Counter(names)
    unknown = [name for name in counted if name not in NAMES]
    duplicate = sorted(name for name in NAMES if counted[name] > 1)
    missing = [name for name in REQUIRED if name not in counted]
    if unknown:
        preview.file_errors.append(
            f"Line 1: unknown column(s) {listed(unknown)}. Allowed: {', '.join(NAMES)}."
        )
    if duplicate:
        preview.file_errors.append(f"Line 1: column(s) named twice: {', '.join(duplicate)}.")
    if missing:
        preview.file_errors.append(f"Line 1: missing column(s) {', '.join(missing)}.")
    if preview.file_errors:
        return preview
    seen = {}
    line = reader.line_num + 1
    try:
        for cells in reader:
            start, line = line, reader.line_num + 1
            if not any(cell.strip() for cell in cells):
                continue
            if len(preview.rows) >= MAX_ROWS:
                preview.file_errors.append(f"More than {MAX_ROWS} rows. Split the file.")
                break
            row = Row(start, {})
            if problem := _too_wide(cells):
                row.errors.append(f"The row has {problem}")
            elif len(cells) != len(names):
                row.errors.append(f"Expected {len(names)} cells, found {len(cells)}.")
            else:
                row.values = {name: cell.strip() for name, cell in zip(names, cells, strict=True)}
                _read_row(row, seen)
            preview.rows.append(row)
    except csv.Error:
        preview.file_errors.append(
            f"Line {reader.line_num}: the file is not well-formed CSV here (a quote may be open, "
            "or a cell is too long)."
        )
    if not preview.rows and not preview.file_errors:
        preview.file_errors.append("The file has a header but no rows.")
    return preview


def _same(existing, fields):
    return (
        existing.code == fields["code"].strip()
        and existing.display == fields["display"].strip()
        and existing.system_release == fields["system_release"].strip()
        and existing.valid_to == fields["valid_to"]
        and existing.note == fields["note"].strip()
    )


def _state(keys):
    """A fingerprint of every map of these keys (id and revision): what the preview saw."""
    parts = []
    for key in sorted(set(keys)):
        parts += [
            f"{pk}:{revision}"
            for pk, revision in services.key_maps(*key).values_list("pk", "revision")
        ]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def _apply(actor, preview):
    """Hold every key of the file, then run each readable row through create_map in its own
    savepoint, inside the caller's transaction. Returns the state fingerprint read under the
    keys' locks, before any row is written."""
    keys = [row.key for row in preview.rows if row.ok]
    services.hold_keys(keys)
    state = _state(keys)
    reason = f"Imported from a CSV file, SHA-256 {preview.sha256}"
    for row in preview.rows:
        if row.errors:
            continue
        fields = row.fields
        existing = services.key_maps(*row.key).filter(valid_from=fields["valid_from"]).first()
        if existing is not None and _same(existing, fields):
            row.action = "unchanged"
            continue
        try:
            with transaction.atomic():
                services.create_map(actor=actor, reason=reason, **fields)
        except ValidationError as exc:
            row.errors += _messages(exc)
        except PermissionDenied:
            raise
        except DatabaseError:
            row.errors.append("The database refused this row. Check its values and try again.")
        except Exception:  # one row never answers with a server error: the file is refused
            logger.exception("Code map import: line %s failed unexpectedly", row.line)
            row.errors.append(
                "This row could not be saved because of an unexpected error. Nothing was "
                "imported; check the row's values or report the problem."
            )
        else:
            row.action = "create"
    return state


def _contention(exc):
    return getattr(exc.__cause__, "sqlstate", None) in CONTENTION


def _token(actor, preview, state):
    """The preview's claim, signed: the account it was drawn for, the file and what it saw."""
    return signing.dumps(
        {"actor": actor.pk, "sha256": preview.sha256, "state": state}, salt=TOKEN_SALT
    )


def preview_file(*, actor, data):
    """What importing the file would do, row by row, with a signed claim of what it saw (the
    import compares it). Always rolled back: stores nothing."""
    require_map_keeper(actor)
    if not isinstance(data, bytes):
        raise TypeError("The file is read as bytes.")
    try:
        with transaction.atomic():
            with holding(actor) as current:
                if current is None:
                    raise PermissionDenied("Your role does not permit this action.")
                require_map_keeper(current)
                preview = parse(data)
                if not preview.file_errors:
                    preview.token = _token(current, preview, _apply(current, preview))
            transaction.set_rollback(True)
    except DatabaseError as exc:
        # Rolled back to before the preview: a busy or failing database is a message, not a
        # server error. A deadlock or serialization failure goes to the page, which answers that
        # another change was saved at the same moment.
        if _contention(exc):
            raise
        logger.exception("Code map import: the preview failed in the database")
        return Preview(
            sha256=hashlib.sha256(data).hexdigest(), size=len(data), file_errors=[DATABASE_FAILED]
        )
    return preview


def commit_file(*, actor, data, token):
    """Read the file again and add every map it holds, or none. Returns the preview it wrote.

    Raises ValidationError with a message, writing nothing, when the claim does not match the
    file or the maps it names changed since the preview, when any row is refused, or when every
    row is already in the code maps."""
    require_map_keeper(actor)
    if not isinstance(data, bytes):
        raise TypeError("The file is read as bytes.")
    try:
        claim = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature, TypeError:
        raise ValidationError(STALE) from None
    try:
        return _commit(actor, data, claim)
    except DatabaseError as exc:
        # Rolled back: nothing of the file is kept. Contention goes to the page, as above.
        if _contention(exc):
            raise
        logger.exception("Code map import: the import failed in the database")
        raise ValidationError(DATABASE_FAILED) from None


def _commit(actor, data, claim):
    with transaction.atomic():
        with holding(actor) as current:
            if current is None:
                raise PermissionDenied("Your role does not permit this action.")
            require_map_keeper(current)
            preview = parse(data)
            if (
                not isinstance(claim, dict)
                or claim.get("actor") != current.pk
                or claim.get("sha256") != preview.sha256
            ):
                raise ValidationError(STALE)
            if preview.file_errors or not preview.ok:
                raise ValidationError(ROW_ERRORS.format(count=preview.error_count))
            state = _apply(current, preview)
            if state != claim.get("state"):
                transaction.set_rollback(True)
                raise ValidationError(STALE)
            if not preview.ok:
                transaction.set_rollback(True)
                raise ValidationError(ROW_ERRORS.format(count=preview.error_count))
            counts = preview.counts
            if not counts["created"]:
                transaction.set_rollback(True)
                raise ValidationError(NOTHING_NEW)
            # No model owns an uploaded file: the summary is keyed by the file's SHA-256, and
            # holds the counts, not the rows.
            assert connection.in_atomic_block
            AuditEvent.objects.create(
                actor=current,
                action=SUMMARY_ACTION,
                object_type=SUMMARY_TYPE,
                object_id=preview.sha256,
                after={"file_sha256": preview.sha256, "file_bytes": preview.size, **counts},
            )
    return preview
