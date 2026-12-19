"""The file OpenBGA Interface Engine writes from an analyzer's results, read by the result file
import with the mapping docs/interface-engine.md gives.

docs/examples/interface-engine/ holds the engine's simulator scenario and the file the engine wrote
when it ran (packie-sim run, Interface Engine develop 69f9b326). The scenario asserts those bytes,
so a change to either shows here; the specimen number is the only thing a test replaces."""

import fnmatch
import json

import pytest

from imports import reading
from imports.models import SEPARATORS

from .conftest import imported, lines_of, mapping_for, new_run
from .engine_example import DOCUMENTED, EXAMPLE, SCENARIO, SPECIMEN
from .test_imports import saved

pytestmark = pytest.mark.django_db


def scenario():
    return json.loads(SCENARIO.read_text())


def destination():
    (channel,) = scenario()["engine"]["runtime"]["channels"]
    (lims_file,) = channel["destinations"]
    return lims_file


def written_file_step():
    return next(step for step in scenario()["steps"] if step["do"] == "expect_file")


def test_the_example_file_is_the_one_the_scenario_asserts_the_engine_wrote():
    step = written_file_step()
    assert EXAMPLE.read_bytes() == step["equals"]["text"].encode()
    assert fnmatch.fnmatch(EXAMPLE.name, step["pattern"])


def test_the_example_channel_writes_a_file_the_documented_mapping_reads():
    lims_file = destination()
    settings = lims_file["settings"]
    assert lims_file["protocol"] == "delimited_file"
    assert settings["delimiter"] == SEPARATORS[DOCUMENTED["separator"]]
    assert settings["charset"] == "utf8"
    assert settings["header_row"] is True
    assert settings.get("quote", '"') == '"'
    assert settings["on_exists"] != "append"  # appending repeats the header row in one file
    assert settings["max_file_bytes"] == reading.MAX_BYTES  # larger files fail in the engine
    headers = [column["header"] for column in settings["columns"]]
    for name in ("identifier_column", "line_column", "value_column"):
        assert DOCUMENTED[name] in headers
    # A batch upload of several specimens is refused rather than written under the first one.
    assert lims_file["mapping"]["require_single_group"] is True


def test_the_engine_file_imports_with_the_documented_mapping(sup, tech, order, panel):
    run = new_run(tech, panel)
    mapping_for(sup, panel, **DOCUMENTED, lines=lines_of(panel, GLU="GLU", ALB="ALB"))
    data = EXAMPLE.read_bytes().replace(SPECIMEN, order.specimen.code.encode())

    outcome, result_file = imported(tech, run, data, name=EXAMPLE.name)

    assert [(row.row, row.refusal) for row in outcome.rows] == [(2, []), (3, [])]
    # Only the specimen, test and result columns are read: the Units column says mg/dL, and the
    # panel's GLU line is in mmol/L (docs/interface-engine.md, "Units").
    assert saved(order) == {"GLU": "98", "ALB": "3.1"}
    assert result_file.original_name == EXAMPLE.name
    assert bytes(result_file.blob.data) == data


@pytest.mark.parametrize("ending", [b"\r\n", b"\n", b"\r"], ids=["crlf", "lf", "cr"])
@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"], ids=["no-bom", "bom"])
def test_the_file_reads_the_same_whatever_its_line_endings_and_byte_order_mark(ending, bom):
    """The engine's `line_ending` (crlf or lf) and `write_bom` change nothing that is read; a
    bare CR, which the engine's writer also has, reads the same too."""
    data = bom + EXAMPLE.read_bytes().replace(b"\r\n", ending)
    table = reading.read(data, name=EXAMPLE.name, delimiter=",")
    assert table.rows == [
        ["Specimen", "Test", "Result", "Units", "Flag"],
        ["26-000123-1", "GLU", "98", "mg/dL", "N"],
        ["26-000123-1", "ALB", "3.1", "g/dL", "N"],
    ]


def test_a_file_the_engine_appended_to_repeats_its_header_which_is_refused(sup, tech, order, panel):
    """`on_exists: append` adds each delivery's header again: that row names no specimen on the
    run, and the second delivery's lines are already given by the first."""
    run = new_run(tech, panel)
    mapping_for(sup, panel, **DOCUMENTED, lines=lines_of(panel, GLU="GLU", ALB="ALB"))
    once = EXAMPLE.read_bytes().replace(SPECIMEN, order.specimen.code.encode())

    outcome, _ = imported(tech, run, once + once, name=EXAMPLE.name)

    assert [(row.row, row.refusal) for row in outcome.rows] == [
        (2, []),
        (3, []),
        (4, ["Specimen Specimen is not on this run."]),
        (5, ["Row 2 already gives this line."]),
        (6, ["Row 3 already gives this line."]),
    ]
    assert saved(order) == {"GLU": "98", "ALB": "3.1"}
