# ruff: noqa: E501  (the minimal workbook parts are kept on one line each)
"""Synthetic result files on the runs tests' panel (runs/tests/conftest.py): `order` is the panel
(ALB g/L 1 place, GLU mmol/L 2 places, RATIO, HW positive or negative, NOTE text) on the dog's
accepted serum."""

import io
import zipfile

import pytest

from imports.models import DecimalMark, Identifies, Separator, Shape
from imports.services import import_file, mappable_components, preview, save_mapping
from runs.tests.conftest import *  # noqa: F403
from runs.tests.conftest import new_run  # noqa: F401


def lines_of(test, **names):
    """{component id: name in the file} for the components named by code."""
    by_code = {c.code: c.component_id for c in mappable_components(test)}
    return {by_code[code]: name for code, name in names.items()}


def mapping_for(actor, test, *, expected_version=0, reason="", **values):
    settings = {
        "separator": Separator.COMMA,
        "decimal_mark": DecimalMark.POINT,
        "header_row": 1,
        "identifier_column": "Well",
        "identifies": Identifies.PLACE,
        "shape": Shape.WIDE,
        "line_column": "",
        "value_column": "",
        "lines": lines_of(test, ALB="Albumin", GLU="Glucose", HW="Heartworm", NOTE="Note"),
    }
    settings.update(values)
    return save_mapping(
        actor=actor,
        test_id=test.pk,
        expected_version=expected_version,
        reason=reason,
        **settings,
    )


def csv_bytes(*rows, separator=","):
    return "\r\n".join(separator.join(row) for row in rows).encode() + b"\r\n"


def imported(actor, run, data, name="plate.csv"):
    """Preview `data` onto the run and import it as the person who previewed it would."""
    outcome = preview(actor=actor, run_id=run.pk, data=data, name=name)
    assert outcome.token, [row.refusal for row in outcome.rows] or outcome.file_errors
    return outcome, import_file(
        actor=actor, run_id=run.pk, data=data, name=name, token=outcome.token
    )


def workbook(rows, *, numbers=(), extra_parts=None, sheet_prefix=""):
    """A minimal XLSX: `rows` of text as shared strings, except cells in `numbers` ((row, column)
    from 1) written as stored numbers."""
    strings, xml_rows = [], []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, text in enumerate(row, start=1):
            ref = f"{chr(64 + c)}{r}"
            if (r, c) in numbers:
                cells.append(f'<c r="{ref}"><v>{text}</v></c>')
            else:
                strings.append(text)
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        xml_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    parts = {
        "[Content_Types].xml": '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        "_rels/.rels": '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>',
        "xl/workbook.xml": f'<?xml version="1.0"?><workbook xmlns="{ns}" xmlns:r="{rel}"><sheets><sheet name="Plate" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
        "xl/sharedStrings.xml": f'<?xml version="1.0"?><sst xmlns="{ns}">'
        + "".join(f"<si><t>{s}</t></si>" for s in strings)
        + "</sst>",
        "xl/worksheets/sheet1.xml": f'<?xml version="1.0"?>{sheet_prefix}<worksheet xmlns="{ns}"><sheetData>{"".join(xml_rows)}</sheetData></worksheet>',
    }
    parts.update(extra_parts or {})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        for name, text in parts.items():
            package.writestr(name, text)
    return buffer.getvalue()


@pytest.fixture
def plate_run(tech, order, panel):  # noqa: F811
    """A 96-well run of the panel holding `order` in A1."""
    from runs.models import Layout

    return new_run(tech, panel, layout=Layout.PLATE_96)
