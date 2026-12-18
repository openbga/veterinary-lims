"""Versioned public JSON and results CSV generated from the frozen report alone."""

import csv
import io
import json
import unicodedata
from datetime import datetime

from .models import ReportedState

SCHEMA = "vl.report-data/1"
AMENDMENT_SCHEMA = "vl.report-data/2"
IMAGE_SCHEMA = "vl.report-data/5"
CASE_SCHEMA = "vl.report-data/7"
SUSCEPTIBILITY_SCHEMA = "vl.report-data/8"
CSV_COLUMNS = (
    "report_number",
    "version",
    "kind",
    "released_at",
    "accession_number",
    "animal_place",
    "animal_number",
    "animal_name",
    "species",
    "specimen",
    "specimen_type",
    "collected_on",
    "received_at",
    "parent_specimen",
    "panel_code",
    "panel_name",
    "test_code",
    "test_name",
    "component_code",
    "component_name",
    "result",
    "unit",
    "reference_interval",
    "flag",
    "note",
    "demonstration",
    "comment",
    "reviewed_by",
    "reviewed_at",
)


def _pick(record, *fields):
    return {field: record.get(field, "") for field in fields}


def _line(line):
    data = {
        **_pick(line, "code", "name", "value", "unit", "interval", "flag", "note"),
        "demo": line.get("demo", False),
    }
    if table := line.get("susceptibility"):
        data["susceptibility"] = {
            **_pick(table, "isolate", "organism", "measure", "unit"),
            "rows": [
                _pick(row, "drug", "value", "interpretation", "breakpoint", "note")
                for row in table["rows"]
            ],
        }
    return data


def _test(test):
    data = _pick(test, "code", "name", "state")
    data["panel"] = (
        {"code": test["panel"], "name": test["panel_name"]} if test.get("panel") else None
    )
    if test["state"] == ReportedState.REVIEWED:
        data.update(
            _pick(test, "comment", "reviewed_by", "reviewed_at"),
            lines=[_line(line) for line in test["lines"]],
        )
        if case := test.get("case"):
            summary = case["summary"]
            data["case"] = {
                "first_recorded_at": case["first_recorded_at"],
                "summary": _pick(summary, "text", "signed_by", "signed_at") if summary else None,
            }
        if test.get("images"):
            data["images"] = [_pick(image, "caption") for image in test["images"]]
    return data


def _lineage(specimen):
    if not specimen.get("derived"):
        return None
    deviation = None
    if specimen["tests"] and specimen.get("received_statement"):
        deviation = {"specimen": specimen["received"], "statement": specimen["received_statement"]}
    return {
        "kind": specimen["derived"],
        **_pick(specimen, "parent", "made_on"),
        "received_deviation": deviation,
    }


def _specimen(specimen):
    return {
        **_pick(specimen, "code", "animal", "type", "collected_on", "received_at"),
        **_pick(specimen, "decision", "decision_label", "statement", "rejection_reason"),
        "lineage": _lineage(specimen),
        "tests": [_test(test) for test in specimen["tests"]],
    }


def project(content, release):
    """Project only the report facts that the PDF presents, in frozen order."""
    if content["format"] != 1:
        raise ValueError("Unsupported frozen report content format.")
    submitter = _pick(content["submitter"], "organization", "site", "veterinarian", "licence")
    if not submitter["veterinarian"]:
        submitter["licence"] = ""
    premises = content.get("premises")
    data = {
        "schema": SCHEMA,
        "report": {
            **_pick(release, "code", "number", "kind"),
            "released_at": datetime.fromisoformat(release["released_at"]).isoformat(
                timespec="seconds"
            ),
            "released_by": release["released_by"],
            "replaces": [
                {"code": code, "kind": kind}
                for code, kind in zip(release["replaces"], release["replaced_kinds"], strict=True)
            ],
        },
        "laboratory": _pick(content["laboratory"], "name", "address", "phone", "email"),
        "accession": _pick(
            content["accession"],
            "number",
            "client_reference",
            "purpose",
            "priority",
            "collected_on",
            "received_at",
        ),
        "submitter": submitter,
        "owner": content["owner"],
        "premises": (
            _pick(premises, "site_name", "premises_number", "location_identifier", "demonstration")
            if premises is not None
            else None
        ),
        "animals": [
            _pick(animal, "place", "number", "name", "species", "breed", "sex", "age")
            for animal in content["animals"]
        ],
        "specimens": [_specimen(specimen) for specimen in content["specimens"]],
    }

    if "amendment" in content:
        amendment = content["amendment"]
        # An amendment also has internal attribution, primary keys and revision
        # links. Only the three fields printed on the report are public.
        changes = amendment["changes"]
        if not isinstance(changes, list) or not all(
            isinstance(item, str) for item in (amendment["base"], amendment["reason"], *changes)
        ):
            raise ValueError("An amendment has text labels for its changes.")
        data["schema"] = AMENDMENT_SCHEMA
        data["report"]["amendment"] = _pick(amendment, "base", "reason", "changes")
    if any(test.get("images") for row in data["specimens"] for test in row["tests"]):
        data["schema"] = IMAGE_SCHEMA
    if any("case" in test for row in data["specimens"] for test in row["tests"]):
        data["schema"] = CASE_SCHEMA
    if any(
        "susceptibility" in line
        for row in data["specimens"]
        for test in row["tests"]
        for line in test.get("lines", ())
    ):
        data["schema"] = SUSCEPTIBILITY_SCHEMA
    return data


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _result_rows(data):
    report = data["report"]
    common = (
        report["code"],
        report["number"],
        report["kind"],
        report["released_at"],
        data["accession"]["number"],
    )
    animals = {animal["place"]: animal for animal in data["animals"]}
    for specimen in data["specimens"]:
        # The animal as the report's Animals table prints it, or blank cells if none matches.
        animal = animals.get(specimen["animal"], {})
        specimen_cells = (
            animal.get("place", ""),
            animal.get("number", ""),
            animal.get("name", ""),
            animal.get("species", ""),
            specimen["code"],
            specimen["type"],
            specimen["collected_on"],
            specimen["received_at"],
            specimen["lineage"]["parent"] if specimen["lineage"] else "",
        )
        for test in specimen["tests"]:
            if test["state"] != ReportedState.REVIEWED:
                continue
            panel = test["panel"] or {}
            test_cells = (panel.get("code", ""), panel.get("name", ""), test["code"], test["name"])
            for line in test["lines"]:
                yield (
                    *common,
                    *specimen_cells,
                    *test_cells,
                    line["code"],
                    line["name"],
                    line["value"],
                    line["unit"],
                    line["interval"],
                    line["flag"],
                    line["note"],
                    "true" if line["demo"] else "false",
                    test["comment"],
                    test["reviewed_by"],
                    test["reviewed_at"],
                )
                for row in line.get("susceptibility", {}).get("rows", ()):
                    # One row per drug after its line: the interpretation in the flag column and
                    # the breakpoint used, or why there is none, in the interval column.
                    yield (
                        *common,
                        *specimen_cells,
                        *test_cells,
                        line["code"],
                        row["drug"],
                        row["value"],
                        line["susceptibility"]["unit"],
                        row["breakpoint"] or row["note"],
                        row["interpretation"],
                        "",
                        "true" if line["demo"] else "false",
                        "",
                        test["reviewed_by"],
                        test["reviewed_at"],
                    )
            if summary := test.get("case", {}).get("summary"):
                yield (
                    *common,
                    *specimen_cells,
                    *test_cells,
                    "",
                    "Case summary",
                    summary["text"],
                    "",
                    "",
                    "",
                    "",
                    "true" if test["lines"][0]["demo"] else "false",
                    "",
                    summary["signed_by"],
                    summary["signed_at"],
                )


def _spreadsheet_cell(value):
    if not isinstance(value, str):
        return value
    visible = value.lstrip()
    leading = value[: len(value) - len(visible) + 1]
    if (
        value.startswith("'")
        or visible.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
        or any(unicodedata.category(character) in {"Cc", "Cf"} for character in leading)
    ):
        return "'" + value
    return value


def csv_bytes(data):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    writer.writerows(map(_spreadsheet_cell, row) for row in _result_rows(data))
    return output.getvalue().encode("utf-8-sig")
