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
MAX_TEXT = 2 * 1024 * 1024  # characters in all cells together, however the cells were written
MAX_EXPONENT = 330  # a stored number's power of ten either way; Excel's doubles stay within it
MAX_PARTS = 200
MAX_EXPANDED = 4 * 1024 * 1024  # all parts, uncompressed; a part is parsed as a stream
MAX_DEPTH = 32  # elements open at once in a streamed part; spreadsheet XML nests under ten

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
TOO_MUCH_TEXT = f"The file's cells hold more than {MAX_TEXT // (1024 * 1024)} million characters."
NUMBER_OUT_OF_RANGE = "The workbook stores a number too large or too small to write out."
NOT_UTF8 = "Save the file as UTF-8 text, or as an Excel workbook (XLSX)."
NOT_XLSX = "This is not an Excel workbook (XLSX), or it is damaged or protected."
EMPTY = "The file is empty."


@dataclass
class Table:
    kind: str
    rows: list = field(default_factory=list)  # each a list of cell text; row 1 is rows[0]
    characters: int = 0  # in all cells read so far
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


def _add_row(table, cells):
    if len(table.rows) >= MAX_ROWS:
        raise ValidationError(TOO_MANY_ROWS)
    if len(cells) > MAX_COLUMNS:
        raise ValidationError(TOO_MANY_COLUMNS)
    if any(len(cell) > MAX_CELL for cell in cells):
        raise ValidationError(CELL_TOO_LONG)
    table.characters += sum(len(cell) for cell in cells)
    if table.characters > MAX_TEXT:
        raise ValidationError(TOO_MUCH_TEXT)
    table.rows.append(cells)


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
            _add_row(table, cells)
    except csv.Error:
        raise ValidationError(
            "A quoted cell is not closed, or a quote is misplaced. Check the file's quoting."
        ) from None
    if not table.rows:
        raise ValidationError(EMPTY)
    return table


def _raw(package, name):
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
    except UnicodeDecodeError:
        raise ValidationError(NOT_XLSX) from None
    return raw


def _part(package, name):
    """A small part (the workbook and its relationships), parsed whole."""
    try:
        return ElementTree.fromstring(_raw(package, name))
    except ElementTree.ParseError:
        raise ValidationError(NOT_XLSX) from None


def _stream(package, name, keep, handle):
    """Parse a part as a stream: `handle` gets each element whose tag is `keep` once it ends,
    and every element is dropped once it has ended outside a kept one, so a part of many small
    elements never sits whole in memory."""
    stack = []
    try:
        for event, element in ElementTree.iterparse(
            io.BytesIO(_raw(package, name)), events=("start", "end")
        ):
            if event == "start":
                if len(stack) >= MAX_DEPTH:
                    raise ValidationError(NOT_XLSX)
                stack.append(element)
                continue
            stack.pop()
            inside = any(open_.tag == keep for open_ in stack)
            if element.tag == keep:
                handle(element)
            elif inside:
                continue
            if stack:
                stack[-1].remove(element)
    except ElementTree.ParseError:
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
    strings = []
    if "xl/sharedStrings.xml" in package.namelist():
        _stream(
            package,
            "xl/sharedStrings.xml",
            f"{{{SHEET_NS}}}si",
            lambda item: strings.append(_inline(item)),
        )
    return strings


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
    if abs(number.adjusted()) > MAX_EXPONENT:
        raise ValidationError(NUMBER_OUT_OF_RANGE)
    return format(number, "f")


def _cell_text(cell, strings):
    """The text of a cell element and the kind the workbook gave it."""
    kind = cell.get("t", "n")
    value = cell.find(f"{{{SHEET_NS}}}v")
    raw = "" if value is None or value.text is None else value.text
    if kind == "s":
        try:
            return strings[int(raw)], kind
        except ValueError, IndexError:
            raise ValidationError(NOT_XLSX) from None
    if kind == "inlineStr":
        inline = cell.find(f"{{{SHEET_NS}}}is")
        return ("" if inline is None else _inline(inline)), kind
    if kind == "b":
        return {"1": "TRUE", "0": "FALSE"}.get(raw, raw), kind
    if kind == "n":
        return _plain(raw), kind
    return raw, kind  # str (a formula's text), e (an error) and d (a date as text)


def _row_index(row, table):
    number = row.get("r")
    if number and number.isdecimal():
        # A spreadsheet has at most seven digits of rows; a longer number is not one.
        index = int(number) if len(number) <= 7 else MAX_ROWS + 1
    else:
        index = len(table.rows) + 1
    if index > MAX_ROWS or index <= len(table.rows):
        raise ValidationError(TOO_MANY_ROWS if index > MAX_ROWS else NOT_XLSX)
    return index


def _sheet(package, name, strings):
    """The first worksheet's rows, read as a stream: each cell is read when it ends and then
    dropped, so neither the part nor a row of many cells is held as elements."""
    table = Table(FileKind.XLSX)
    sheet_data, row_tag, cell_tag = (f"{{{SHEET_NS}}}{tag}" for tag in ("sheetData", "row", "c"))
    stack, found, index, cells = [], False, 0, None
    try:
        for event, element in ElementTree.iterparse(
            io.BytesIO(_raw(package, name)), events=("start", "end")
        ):
            parent = stack[-1] if stack else None
            if event == "start":
                if element.tag == sheet_data:
                    found = True
                elif element.tag == row_tag and parent is not None and parent.tag == sheet_data:
                    index = _row_index(element, table)
                    while len(table.rows) < index - 1:
                        table.rows.append([])
                    cells = []
                if len(stack) >= MAX_DEPTH:
                    raise ValidationError(NOT_XLSX)
                stack.append(element)
                continue
            stack.pop()
            parent = stack[-1] if stack else None
            if element.tag == cell_tag and cells is not None and parent.tag == row_tag:
                match = _CELL.fullmatch(element.get("r", ""))
                column = _column(match.group(1)) if match else len(cells) + 1
                if column > MAX_COLUMNS:
                    raise ValidationError(TOO_MANY_COLUMNS)
                if column <= len(cells):
                    raise ValidationError(NOT_XLSX)
                while len(cells) < column - 1:
                    cells.append("")
                text, kind = _cell_text(element, strings)
                if kind == "n" and text:
                    table.numbers.add((index, column))
                elif kind == "e" and text:
                    table.errors.add((index, column))
                cells.append(text)
            elif element.tag == row_tag and cells is not None and parent.tag == sheet_data:
                _add_row(table, cells)
                cells = None
            elif any(open_.tag == cell_tag for open_ in stack):
                continue  # a cell's own value, read when the cell ends
            if parent is not None:
                parent.remove(element)
    except ElementTree.ParseError:
        raise ValidationError(NOT_XLSX) from None
    if not found:
        raise ValidationError(EMPTY)
    return table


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
            table = _sheet(package, _first_sheet(package), strings)
    except ValidationError:
        raise
    except zipfile.BadZipFile, OSError, ValueError, EOFError, NotImplementedError:
        raise ValidationError(NOT_XLSX) from None
    if not table.rows:
        raise ValidationError(EMPTY)
    return table
