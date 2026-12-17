import csv
import hashlib
import io
import json

import pytest

from reports import report_data

RESULT = '=2+2,"quoted"\nDeuxième ligne'
COMMENT = "'Recorded apostrophe; next line\nA second line"
HIDDEN = "Private synthetic metadata"


@pytest.fixture
def snapshot():
    def record(**fields):
        return {"internal_id": HIDDEN, "email_private": HIDDEN, **fields}

    release = record(
        code="26-000123-R2",
        number=2,
        kind="final",
        released_at="2026-12-09T10:02:03.456789-05:00",
        released_by="Synthetic Pathologist",
        replaces=["26-000123-R1"],
        replaced_kinds=["preliminary"],
    )
    content = record(
        format=1,
        laboratory=record(
            name="Example Veterinary Lab",
            address=["120 Synthetic Way", "Example, NY 10001"],
            phone="555-0100",
            email="lab@example.invalid",
        ),
        accession=record(
            number="26-000123",
            client_reference="CL-001",
            purpose="Diagnostic",
            priority="Routine",
            collected_on="2026-12-08",
            received_at="2026-12-09T09:30:10-05:00",
        ),
        submitter=record(
            organization="Example Clinic",
            site="Small animal clinic",
            veterinarian="Synthetic Veterinarian",
            licence="EX-001",
        ),
        owner="Synthetic Owner",
        premises=record(
            site_name="Example Farm",
            premises_number="ZZEX001",
            location_identifier="ZZ-A",
            demonstration=True,
        ),
        animals=[
            record(
                place=1,
                number="AN-000001",
                name="Biscuit",
                species="Dog",
                breed="Beagle",
                sex="Female",
                age="5 years",
            ),
        ],
        specimens=[
            record(
                code="26-000123-1",
                animal=1,
                type="Serum",
                collected_on="2026-12-08",
                received_at="2026-12-09T09:30:10-05:00",
                decision="deviation",
                decision_label="Accepted with deviation",
                statement="Arrived warm.",
                rejection_reason="",
                tests=[],
            ),
            record(
                code="26-000123-1-1",
                animal=1,
                type="Serum",
                collected_on="2026-12-08",
                received_at="2026-12-09T09:30:10-05:00",
                decision="",
                decision_label="",
                statement="",
                rejection_reason="",
                derived="Aliquot",
                parent="26-000123-1",
                made_on="2026-12-09",
                received="26-000123-1",
                received_statement="Arrived warm.",
                tests=[
                    record(
                        order=213,
                        code="BIO",
                        name="Biochemistry",
                        state="reviewed",
                        panel="WELL",
                        panel_name="Wellness",
                        comment=COMMENT,
                        reviewed_by="Synthetic Pathologist",
                        reviewed_at="2026-12-09T10:00:11-05:00",
                        lines=[
                            record(code="NOTE", name="Observation", value=RESULT, demo=False),
                            record(
                                code="ALB",
                                name="Albumin",
                                value="<1.500",
                                unit="g/L",
                                flag="Low",
                                interval="2.00–8.00 g/L (demonstration interval)",
                                note="Synthetic comparison note.",
                                demo=True,
                            ),
                            record(
                                code="NOTDONE",
                                name="Not done example",
                                value="Not done: Insufficient volume",
                            ),
                        ],
                    ),
                    record(
                        order=214,
                        code="PENDING",
                        name="Pending test",
                        state="pending",
                        lines=[{"value": HIDDEN}],
                        comment=HIDDEN,
                        reviewed_by=HIDDEN,
                    ),
                    record(
                        order=215,
                        code="CANCELLED",
                        name="Cancelled test",
                        state="cancelled",
                        lines=[{"value": HIDDEN}],
                        comment=HIDDEN,
                    ),
                ],
            ),
        ],
    )
    return content, release


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def unescape(cell):
    return cell.removeprefix("'")


def test_json_projects_pdf_facts_in_frozen_order_and_preserves_frozen_text(snapshot):
    content, release = snapshot
    encoded = report_data.json_bytes(report_data.project(content, release))
    data = json.loads(encoded)
    assert HIDDEN.encode() not in encoded
    assert data["schema"] == "vl.report-data/1"
    assert data["report"] == {
        "code": "26-000123-R2",
        "number": 2,
        "kind": "final",
        "released_at": "2026-12-09T10:02:03-05:00",
        "released_by": "Synthetic Pathologist",
        "replaces": [{"code": "26-000123-R1", "kind": "preliminary"}],
    }
    assert data["premises"]["demonstration"] is True
    assert [specimen["code"] for specimen in data["specimens"]] == [
        "26-000123-1",
        "26-000123-1-1",
    ]
    parent, aliquot = data["specimens"]
    assert parent["lineage"] is None
    assert aliquot["animal"] == data["animals"][0]["place"] == 1
    assert aliquot["lineage"] == {
        "kind": "Aliquot",
        "parent": parent["code"],
        "made_on": "2026-12-09",
        "received_deviation": {"specimen": parent["code"], "statement": "Arrived warm."},
    }
    reviewed, pending, cancelled = aliquot["tests"]
    assert reviewed["panel"] == {"code": "WELL", "name": "Wellness"}
    for test, code, state in (
        (pending, "PENDING", "pending"),
        (cancelled, "CANCELLED", "cancelled"),
    ):
        assert set(test) == {"code", "name", "state", "panel"}
        assert (test["code"], test["state"], test["panel"]) == (code, state, None)
    assert "order" not in reviewed
    assert reviewed["comment"] == COMMENT
    assert [line["value"] for line in reviewed["lines"]] == [
        RESULT,
        "<1.500",
        "Not done: Insufficient volume",
    ]
    albumin = reviewed["lines"][1]
    assert albumin == {
        "code": "ALB",
        "name": "Albumin",
        "value": "<1.500",
        "unit": "g/L",
        "interval": "2.00–8.00 g/L (demonstration interval)",
        "flag": "Low",
        "note": "Synthetic comparison note.",
        "demo": True,
    }
    scrambled = tuple(json.loads(json.dumps(part, sort_keys=True)) for part in snapshot)
    assert report_data.json_bytes(report_data.project(*scrambled)) == encoded


def test_only_visible_personal_details_and_lineage_are_projected(snapshot):
    content, release = snapshot
    content["submitter"]["veterinarian"] = ""
    content["submitter"]["licence"] = HIDDEN
    content["specimens"][1]["tests"] = []
    content["specimens"][1]["received_statement"] = HIDDEN
    content["premises"] = None
    data = report_data.project(content, release)
    assert data["submitter"]["licence"] == ""
    assert data["specimens"][1]["lineage"]["received_deviation"] is None
    assert data["premises"] is None
    assert HIDDEN.encode() not in report_data.json_bytes(data)


def test_an_unknown_frozen_format_is_not_silently_exported_as_version_one(snapshot):
    content, release = snapshot
    content["format"] = 2
    with pytest.raises(ValueError, match="Unsupported frozen report content format"):
        report_data.project(content, release)


def test_csv_quotes_embedded_text_and_only_lists_reviewed_components(snapshot):
    encoded = report_data.csv_bytes(report_data.project(*snapshot))
    assert encoded.startswith(b"\xef\xbb\xbfreport_number,version,kind,")
    assert encoded.endswith(b"\r\n")
    assert b'"\'=2+2,""quoted""\nDeuxi' in encoded
    assert HIDDEN.encode() not in encoded
    [header] = csv.reader(io.StringIO(encoded.decode("utf-8-sig").split("\r\n")[0]))
    assert tuple(header) == report_data.CSV_COLUMNS
    assert header[4:10] == [
        "accession_number",
        "animal_place",
        "animal_number",
        "animal_name",
        "species",
        "specimen",
    ]
    results = rows(encoded)
    assert [row["component_code"] for row in results] == ["NOTE", "ALB", "NOTDONE"]
    first, second, third = results
    for row in results:
        assert (row["animal_place"], row["animal_number"], row["animal_name"], row["species"]) == (
            "1",
            "AN-000001",
            "Biscuit",
            "Dog",
        )
        assert row["specimen"] == "26-000123-1-1"
    assert unescape(first["result"]) == RESULT
    assert first["comment"].startswith("''")
    assert unescape(first["comment"]) == COMMENT
    assert first["panel_code"] == "WELL"
    assert first["parent_specimen"] == "26-000123-1"
    assert (second["result"], second["unit"], second["demonstration"]) == ("<1.500", "g/L", "true")
    assert third["result"] == "Not done: Insufficient volume"


def test_csv_rows_name_the_animal_of_their_own_specimen(snapshot):
    content, release = snapshot
    content["animals"].append(
        {
            "place": 2,
            "number": "AN-000002",
            "name": "@Pepper",
            "species": "Cat",
            "breed": "Synthetic breed",
            "sex": "Male",
            "age": "3 years",
            "internal_id": HIDDEN,
        }
    )
    content["specimens"].append(
        {
            "code": "26-000123-2",
            "animal": 2,
            "type": "Whole blood",
            "collected_on": "2026-12-08",
            "received_at": "2026-12-09T09:30:10-05:00",
            "decision": "accepted",
            "decision_label": "Accepted",
            "statement": "",
            "rejection_reason": "",
            "internal_id": HIDDEN,
            "tests": [
                {
                    "order": 216,
                    "code": "PCV",
                    "name": "Packed cell volume",
                    "state": "reviewed",
                    "comment": "",
                    "reviewed_by": "Synthetic Pathologist",
                    "reviewed_at": "2026-12-09T10:01:12-05:00",
                    "lines": [
                        {"code": "PCV", "name": "Packed cell volume", "value": "38", "unit": "%"}
                    ],
                }
            ],
        }
    )
    encoded = report_data.csv_bytes(report_data.project(content, release))
    assert HIDDEN.encode() not in encoded
    named = [
        (
            row["specimen"],
            row["animal_place"],
            row["animal_number"],
            row["animal_name"],
            row["species"],
            row["component_code"],
        )
        for row in rows(encoded)
    ]
    assert named == [
        ("26-000123-1-1", "1", "AN-000001", "Biscuit", "Dog", "NOTE"),
        ("26-000123-1-1", "1", "AN-000001", "Biscuit", "Dog", "ALB"),
        ("26-000123-1-1", "1", "AN-000001", "Biscuit", "Dog", "NOTDONE"),
        # The new cells are escaped like every other text cell.
        ("26-000123-2", "2", "AN-000002", "'@Pepper", "Cat", "PCV"),
    ]
    assert b"Synthetic breed" not in encoded and b"3 years" not in encoded


@pytest.mark.parametrize(
    "cell",
    [
        "=1+1",
        " +1",
        "-12.450",
        "@text",
        "＠text",
        "＝text",
        "＋text",
        "－text",
        "\tplain",
        "\nplain",
        "\rplain",
        "\ufeff=1",
        "\u00a0=1",
        "'literal",
    ],
)
def test_csv_escapes_every_formula_like_start_and_recovers_exact_text(snapshot, cell):
    content, release = snapshot
    content["specimens"][1]["tests"][0]["lines"][0]["value"] = cell
    [first, _, _] = rows(report_data.csv_bytes(report_data.project(content, release)))
    assert first["result"] == "'" + cell
    assert unescape(first["result"]) == cell


def test_original_v1_attachments_remain_byte_identical(snapshot):
    # Digests of the synthetic example as exported before amendment support. The CSV's digest
    # includes the animal columns every results CSV has carried since they were added.
    data = report_data.project(*snapshot)
    assert hashlib.sha256(report_data.json_bytes(data)).hexdigest() == (
        "7ddab4f1d9fa1b452ed5ff8618faa880decf191944a68574f17802d2f25449e8"
    )
    assert hashlib.sha256(report_data.csv_bytes(data)).hexdigest() == (
        "5b77ec7c658d0ae47472877915d6851a94ad9a41ed5370c6fc64436ac30f3fc4"
    )


def test_only_the_printed_amendment_changes_the_public_version(snapshot):
    content, release = snapshot
    ordinary = report_data.project(*snapshot)
    printed = {
        "base": release["replaces"][-1],
        "reason": "Correction to the reference.",
        "changes": ["Accession — client reference"],
    }
    content["amendment"] = {
        **printed,
        "opened_by": HIDDEN,
        "opened_at": HIDDEN,
        "id": HIDDEN,
        "results": [[1234, 3]],
        "reviews": [[4567, 8]],
        "details": {"client_reference": HIDDEN},
    }
    data = report_data.project(*snapshot)
    assert data == {
        **ordinary,
        "schema": "vl.report-data/2",
        "report": {**ordinary["report"], "amendment": printed},
    }
    assert HIDDEN.encode() not in report_data.json_bytes(data)
    assert report_data.csv_bytes(data) == report_data.csv_bytes(ordinary)
    content["amendment"]["changes"] = [{"private": HIDDEN}]
    with pytest.raises(ValueError, match="text labels"):
        report_data.project(*snapshot)
