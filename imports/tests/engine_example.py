"""The example in docs/examples/interface-engine/: OpenBGA Interface Engine's simulator scenario,
the file the engine wrote when it ran, and the mapping docs/interface-engine.md gives for it.
Shared by imports/tests/test_interface_engine.py and the browser journey."""

from pathlib import Path

from imports.models import DecimalMark, Identifies, Separator, Shape

EXAMPLES = Path(__file__).resolve().parents[2] / "docs" / "examples" / "interface-engine"
SCENARIO = EXAMPLES / "vet-lims-chemistry-analyzer-file.json"
(EXAMPLE,) = EXAMPLES.glob("*.csv")
SPECIMEN = b"26-000123-1"  # the synthetic specimen the scenario's analyzer sends

# The mapping docs/interface-engine.md gives for the channel's file.
DOCUMENTED = {
    "separator": Separator.COMMA,
    "decimal_mark": DecimalMark.POINT,
    "header_row": 1,
    "identifier_column": "Specimen",
    "identifies": Identifies.SPECIMEN,
    "shape": Shape.LONG,
    "line_column": "Test",
    "value_column": "Result",
}
