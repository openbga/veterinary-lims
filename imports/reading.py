"""Read an instrument's result file into rows of text, within fixed limits.

A delimited text file is UTF-8 (a byte order mark is ignored) split by the mapping's separator. An
Excel workbook (XLSX) is read from its first worksheet: shared and inline strings as written, and a
number as the workbook stores it, written out in full without an exponent. Formulas are not
worked out: a cell gives the value the workbook last saved. Office never writes a DTD, so any
DOCTYPE or ENTITY in a part is refused before it is parsed, as attachments.inspection does. Rows
are numbered as a spreadsheet shows them, from 1.

Port of the bounded table reading in OpenBGA Environmental LIMS `analytical/workbook_import.py`
(the reading only; its vocabulary and import profiles are that product's).
"""

import csv
import io
import posixpath
import re
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

from django.core.exceptions import ValidationError

from .models import FileKind

MAX_BYTES = 1024 * 1024
MAX_ROWS = 5_000
MAX_COLUMNS = 256
MAX_CELL = 2_000
MAX_PARTS = 200
MAX_EXPANDED = 4 * 1024 * 1024  # all parts, uncompressed: ElementTree holds a whole part

SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_DTD = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)
_CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?")

TOO_LARGE = f"Choose a file of at most {MAX_BYTES // 1024} KiB."
TOO_MANY_ROWS = f"The file has more than {MAX_ROWS:,} rows. Split it and import each part."
TOO_MANY_COLUMNS = f"The file has more than {MAX_COLUMNS} columns."
CELL_TOO_LONG = f"A cell holds more than {MAX_CELL:,} characters."
NOT_UTF8 = "Save the file as UTF-8 text, or as an Excel workbook (XLSX)."
NOT_XLSX = "This is not an Excel workbook (XLSX), or it is damaged or protected."
EMPTY = "The file is empty."


@dataclass
class Table:
    kind: str
    rows: list = field(default_factory=list)  # each a list of cell text; row 1 is rows[0]
    numbers: set = field(default_factory=set)  # (row, column) of cells a workbook stores as numbers
    errors: set = field(default_factory=set)  # (row, column) of a workbook's error cells (#DIV/0!)


def read(data, *, name, delimiter):
    """The rows of `data` (bytes): a workbook by its content, otherwise delimited text."""
    if not data:
        raise ValidationError(EMPTY)
    if len(data) > MAX_BYTES:
        raise ValidationError(TOO_LARGE)
    if data.startswith(b"PK\x03\x04"):
        return _workbook(data)
    if name.lower().endswith((".xlsx", ".xlsm", ".xls")):
        raise ValidationError(NOT_XLSX)
    return _text(data, delimiter)


def _check_row(cells, rows):
    if len(rows) >= MAX_ROWS:
        raise ValidationError(TOO_MANY_ROWS)
    if len(cells) > MAX_COLUMNS:
        raise ValidationError(TOO_MANY_COLUMNS)
    if any(len(cell) > MAX_CELL for cell in cells):
        raise ValidationError(CELL_TOO_LONG)


def _text(data, delimiter):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError(NOT_UTF8) from None
    if "\x00" in text:
        raise ValidationError(NOT_UTF8)
    table = Table(FileKind.TEXT)
    try:
        for cells in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True):
            _check_row(cells, table.rows)
            table.rows.append(cells)
    except csv.Error:
        raise ValidationError(
            "A quoted cell is not closed, or a quote is misplaced. Check the file's quoting."
        ) from None
    if not table.rows:
        raise ValidationError(EMPTY)
    return table


def _part(package, name):
    try:
        info = package.getinfo(name)
    except KeyError:
        raise ValidationError(NOT_XLSX) from None
    raw = package.read(info)
    # Only UTF-8 parts are read: another encoding (UTF-16 without a byte order mark passes a
    # UTF-8 decode) could hide a DOCTYPE from the check below.
    if b"\x00" in raw or not raw.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
        raise ValidationError(NOT_XLSX)
    if _DTD.search(raw):
        raise ValidationError(NOT_XLSX)
    try:
        raw.decode("utf-8")
        return ElementTree.fromstring(raw)
    except UnicodeDecodeError, ElementTree.ParseError:
        raise ValidationError(NOT_XLSX) from None


def _target(base, target):
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), target))


def _first_sheet(package):
    workbook = _part(package, "xl/workbook.xml")
    sheets = workbook.find(f"{{{SHEET_NS}}}sheets")
    first = None if sheets is None else sheets.find(f"{{{SHEET_NS}}}sheet")
    if first is None:
        raise ValidationError(NOT_XLSX)
    rel_id = first.get(f"{{{DOC_REL_NS}}}id")
    rels = _part(package, "xl/_rels/workbook.xml.rels")
    for rel in rels.findall(f"{{{REL_NS}}}Relationship"):
        if rel.get("Id") == rel_id and rel.get("TargetMode") != "External":
            return _target("xl/workbook.xml", rel.get("Target", ""))
    raise ValidationError(NOT_XLSX)


def _strings(package):
    if "xl/sharedStrings.xml" not in package.namelist():
        return []
    root = _part(package, "xl/sharedStrings.xml")
    return [_inline(item) for item in root.findall(f"{{{SHEET_NS}}}si")]


def _inline(element):
    """The text of a string item: its plain text, or its runs joined, phonetic guides left out."""
    text = f"{{{SHEET_NS}}}t"
    direct = element.find(text)
    if direct is not None:
        return direct.text or ""
    runs = (run.find(text) for run in element.findall(f"{{{SHEET_NS}}}r"))
    return "".join(node.text or "" for node in runs if node is not None)


def _column(letters):
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number


def _plain(text):
    """A stored number written in full: 1E-3 as 0.001, 12.50 kept as written. An exponent that
    would write more than a cell holds is refused before the number is written out."""
    if not _NUMBER.fullmatch(text):
        return text
    if "e" not in text.lower():
        return text
    try:
        number = Decimal(text)
    except InvalidOperation:
        return text
    if abs(number.adjusted()) > MAX_CELL:
        raise ValidationError(CELL_TOO_LONG)
    return format(number, "f")


def _workbook(data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            infos = package.infolist()
            if (
                len(infos) > MAX_PARTS
                or sum(info.file_size for info in infos) > MAX_EXPANDED
                or any(info.flag_bits & 0x1 for info in infos)
            ):
                raise ValidationError(NOT_XLSX)
            if any(info.filename.lower().endswith("vbaproject.bin") for info in infos):
                raise ValidationError("Save the workbook without macros, as XLSX.")
            strings = _strings(package)
            sheet = _part(package, _first_sheet(package))
    except ValidationError:
        raise
    except zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError:
        raise ValidationError(NOT_XLSX) from None
    table = Table(FileKind.XLSX)
    data_element = sheet.find(f"{{{SHEET_NS}}}sheetData")
    if data_element is None:
        raise ValidationError(EMPTY)
    for row in data_element.findall(f"{{{SHEET_NS}}}row"):
        number = row.get("r")
        index = int(number) if number and number.isdecimal() else len(table.rows) + 1
        if index > MAX_ROWS or index <= len(table.rows):
            raise ValidationError(TOO_MANY_ROWS if index > MAX_ROWS else NOT_XLSX)
        while len(table.rows) < index - 1:
            table.rows.append([])
        cells = []
        for cell in row.findall(f"{{{SHEET_NS}}}c"):
            match = _CELL.fullmatch(cell.get("r", ""))
            column = _column(match.group(1)) if match else len(cells) + 1
            if column > MAX_COLUMNS:
                raise ValidationError(TOO_MANY_COLUMNS)
            if column <= len(cells):
                raise ValidationError(NOT_XLSX)
            while len(cells) < column - 1:
                cells.append("")
            kind = cell.get("t", "n")
            value = cell.find(f"{{{SHEET_NS}}}v")
            raw = "" if value is None or value.text is None else value.text
            if kind == "s":
                try:
                    text = strings[int(raw)]
                except ValueError, IndexError:
                    raise ValidationError(NOT_XLSX) from None
            elif kind == "inlineStr":
                inline = cell.find(f"{{{SHEET_NS}}}is")
                text = "" if inline is None else _inline(inline)
            elif kind == "b":
                text = {"1": "TRUE", "0": "FALSE"}.get(raw, raw)
            elif kind == "n":
                text = _plain(raw)
                if text:
                    table.numbers.add((index, column))
            else:  # str (a formula's text), e (an error) and d (a date as text)
                text = raw
                if kind == "e" and text:
                    table.errors.add((index, column))
            cells.append(text)
        _check_row(cells, table.rows)
        table.rows.append(cells)
    if not table.rows:
        raise ValidationError(EMPTY)
    return table
