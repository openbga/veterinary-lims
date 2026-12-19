"""Mappings, reading files and importing them onto runs, and the database's own rules."""

import hashlib

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, InternalError, transaction

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import cancel
from authorizations.permissions import NOT_AUTHORIZED
from authorizations.services import withdraw
from authorizations.tests.helpers import authorize
from core.models import AuditEvent
from imports import reading, services
from imports.models import (
    DecimalMark,
    FileKind,
    Identifies,
    ImportedValue,
    Mapping,
    ResultFile,
    Separator,
    Shape,
)
from imports.selectors import origins
from imports.services import (
    MAPPING_CHANGED,
    NO_MAPPING,
    STALE,
    UNCHANGED,
    import_file,
    mappable_components,
    preview,
    save_mapping,
)
from results.models import Result
from results.tests.conftest import enter
from runs.models import Layout
from runs.selectors import places

from .conftest import csv_bytes, imported, lines_of, mapping_for, new_run, workbook

pytestmark = pytest.mark.django_db

HEADER = ("Well", "Albumin", "Glucose", "Heartworm", "Note")


def saved(order):
    return {
        r.component.code: r.value_text
        for r in Result.objects.filter(order=order).select_related("component")
    }


# --- Mappings ------------------------------------------------------------------------------------


def test_a_mapping_is_saved_in_versions_with_a_reason_for_each_change(sup, panel):
    first = mapping_for(sup, panel)
    assert first.version == 1 and first.reason == ""
    assert sorted(line.name for line in first.lines.all()) == [
        "Albumin",
        "Glucose",
        "Heartworm",
        "Note",
    ]
    event = AuditEvent.objects.get(action="imports.mapping_saved", object_id=str(first.pk))
    assert event.actor == sup and event.after["version"] == 1
    with pytest.raises(ValidationError) as missing:
        mapping_for(sup, panel, expected_version=1, separator=Separator.SEMICOLON)
    assert "reason" in missing.value.message_dict
    with pytest.raises(ValidationError) as same:
        mapping_for(sup, panel, expected_version=1, reason="No change really.")
    assert same.value.messages == [UNCHANGED]
    second = mapping_for(
        sup,
        panel,
        expected_version=1,
        separator=Separator.SEMICOLON,
        reason="The reader now exports with semicolons.",
    )
    assert second.version == 2
    assert Mapping.objects.filter(test=panel).count() == 2
    event = AuditEvent.objects.get(action="imports.mapping_saved", object_id=str(second.pk))
    assert event.before["separator"] == Separator.COMMA
    assert event.reason == "The reader now exports with semicolons."
    with pytest.raises(ValidationError) as stale:
        mapping_for(sup, panel, expected_version=1, reason="Drawn before version 2.")
    assert stale.value.messages == [MAPPING_CHANGED]


def test_only_catalog_keepers_save_a_mapping(tech, panel):
    with pytest.raises(PermissionDenied):
        mapping_for(tech, panel)
    assert not Mapping.objects.exists()


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"lines": {}}, "Name at least one line to read from the file."),
        ({"shape": Shape.LONG}, "Name the column naming the line."),
        (
            {"shape": Shape.LONG, "line_column": "Test", "value_column": "well"},
            "Use a different column for each of the three.",
        ),
        ({"identifier_column": "Albumin"}, "A line's column cannot be the identifier column."),
        ({"header_row": 51}, "Enter a row from 1 to 50."),
    ],
)
def test_a_mapping_that_cannot_be_read_is_refused(sup, panel, values, message):
    with pytest.raises(ValidationError) as refused:
        mapping_for(sup, panel, **values)
    assert message in refused.value.messages
    assert not Mapping.objects.exists()


def test_a_mapping_reads_only_its_test_lines(sup, panel, chem):
    other = chem.components.first().pk
    with pytest.raises(ValidationError) as refused:
        mapping_for(sup, panel, lines={other: "X"})
    assert refused.value.messages == [MAPPING_CHANGED]


def test_two_lines_cannot_share_a_name(sup, panel):
    with pytest.raises(ValidationError) as refused:
        mapping_for(sup, panel, lines=lines_of(panel, ALB="Value", GLU="value"))
    assert refused.value.messages == ["Give each line a different name."]


# --- Reading files -------------------------------------------------------------------------------


def test_text_files_are_read_with_the_separator_and_a_byte_order_mark_ignored():
    table = reading.read('﻿Well;Albumin\r\nA1;"3,1"\r\n'.encode(), name="a.csv", delimiter=";")
    assert table.kind == FileKind.TEXT
    assert table.rows == [["Well", "Albumin"], ["A1", "3,1"]]
    assert reading.read(b"Well\tAlbumin\nA1\t31\n", name="a.tsv", delimiter="\t").rows[1] == [
        "A1",
        "31",
    ]


@pytest.mark.parametrize(
    ("data", "name", "message"),
    [
        (b"", "a.csv", reading.EMPTY),
        (b"Well,Albumin\r\nA1,\xe9\r\n", "a.csv", reading.NOT_UTF8),
        (b"x" * (reading.MAX_BYTES + 1), "a.csv", reading.TOO_LARGE),
        (b"not a workbook", "a.xlsx", reading.NOT_XLSX),
        (b'Well,"A1\r\n', "a.csv", None),
    ],
)
def test_files_that_cannot_be_read_are_refused(data, name, message):
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name=name, delimiter=",")
    if message:
        assert refused.value.messages == [message]


def test_too_many_rows_or_columns_are_refused():
    rows = b"a\n" * (reading.MAX_ROWS + 1)
    with pytest.raises(ValidationError, match="more than"):
        reading.read(rows, name="a.csv", delimiter=",")
    wide = ",".join(["a"] * (reading.MAX_COLUMNS + 1)).encode()
    with pytest.raises(ValidationError, match="columns"):
        reading.read(wide, name="a.csv", delimiter=",")


def test_a_workbook_gives_its_first_sheet_with_numbers_as_stored():
    data = workbook(
        [("Well", "Albumin", "Glucose"), ("A1", "31.5", "1E-2")],
        numbers={(2, 2), (2, 3)},
    )
    table = reading.read(data, name="plate.xlsx", delimiter=",")
    assert table.kind == FileKind.XLSX
    assert table.rows == [["Well", "Albumin", "Glucose"], ["A1", "31.5", "0.01"]]
    assert table.numbers == {(2, 2), (2, 3)}


def test_a_workbook_with_a_document_type_is_refused_before_parsing():
    data = workbook(
        [("Well",)],
        sheet_prefix='<!DOCTYPE x [<!ENTITY a "aaaa">]>',
    )
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.NOT_XLSX]


# --- Importing onto a run ------------------------------------------------------------------------


def test_a_wide_plate_file_sets_first_values_and_records_its_rows(
    sup, tech, order, more_orders, panel, value
):
    second = more_orders(1)[0]
    run = new_run(tech, panel, layout=Layout.PLATE_96)
    from runs.tests.conftest import add_ctrl

    add_ctrl(tech, run, place="H12")
    mapping_for(sup, panel)
    data = csv_bytes(
        HEADER,
        ("A1", "31.5", "5.25", "negative", "Synthetic note"),
        ("B1", "28.1", "", "POS", ""),
        ("H12", "1.0", "", "", ""),
        ("C5", "1.0", "", "", ""),
    )
    outcome, result_file = imported(tech, run, data)
    assert [(row.row, row.place, row.sets) for row in outcome.rows] == [
        (2, "A1", True),
        (2, "A1", True),
        (2, "A1", True),
        (2, "A1", True),
        (3, "B1", True),
        (3, "B1", True),
        (4, "H12", False),
        (5, "", False),
    ]
    assert outcome.rows[6].refusal == ["A control is at H12. Control values are not imported."]
    assert outcome.rows[7].refusal == ["Nothing is at C5 on this run."]
    assert saved(order) == {
        "ALB": "31.5",
        "GLU": "5.25",
        "HW": "Negative",
        "NOTE": "Synthetic note",
    }
    assert saved(second) == {"ALB": "28.1", "HW": "Positive"}
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.IN_PROGRESS
    assert result_file.sha256 == hashlib.sha256(data).hexdigest()
    assert bytes(result_file.blob.data) == data
    assert result_file.row_count == 5 and result_file.kind == FileKind.TEXT
    values = list(result_file.values.order_by("row", "component__code"))
    assert [(v.row, v.component.code, v.value_text) for v in values] == [
        (2, "ALB", "31.5"),
        (2, "GLU", "5.25"),
        (2, "HW", "negative"),
        (2, "NOTE", "Synthetic note"),
        (3, "ALB", "28.1"),
        (3, "HW", "POS"),
    ]
    assert all(v.revision.number == 1 for v in values)
    event = AuditEvent.objects.get(action="imports.file_imported")
    assert event.actor == tech
    assert event.after["values"] == 6 and event.after["refused"] == 2
    assert event.after["sha256"] == result_file.sha256
    found = origins(order)
    assert len(found) == 4
    assert {label for label, _ in found.values()} == {"From plate.csv, row 2"}


def test_a_line_save_results_refuses_is_left_out_and_the_order_other_lines_are_set(
    sup, tech, order, plate_run, panel
):
    mapping_for(sup, panel)
    data = csv_bytes(HEADER, ("A1", "31.55", "5.25", "Maybe", ""))
    outcome = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    by_line = {row.line_name: row for row in outcome.rows}
    assert by_line["Albumin"].refusal == ["This line reports 1 decimal place: enter at most 1."]
    assert by_line["Heartworm"].refusal == ["“Maybe” is not a choice of Hw line."]
    assert by_line["Glucose"].sets
    assert not Result.objects.exists()  # a preview saves nothing
    import_file(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv", token=outcome.token)
    assert saved(order) == {"GLU": "5.25"}


def test_a_line_with_a_result_already_is_refused_and_kept(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    enter(tech, order, {"ALB": "30.0"})
    data = csv_bytes(HEADER, ("A1", "31.5", "5.25", "", ""))
    outcome, _ = imported(tech, plate_run, data)
    assert outcome.rows[0].refusal == [
        "This line already has a result. Change it on the order, with a reason."
    ]
    assert saved(order) == {"ALB": "30.0", "GLU": "5.25"}


def test_a_long_file_by_specimen_reads_the_comma_decimal_mark(sup, tech, order, panel):
    run = new_run(tech, panel)
    mapping_for(
        sup,
        panel,
        separator=Separator.SEMICOLON,
        decimal_mark=DecimalMark.COMMA,
        header_row=2,
        identifier_column="Sample",
        identifies=Identifies.SPECIMEN,
        shape=Shape.LONG,
        line_column="Analyte",
        value_column="Result",
        lines=lines_of(panel, ALB="ALB", GLU="GLU"),
    )
    code = order.specimen.code
    data = csv_bytes(
        ("Example analyser 1 export", "", ""),
        ("Sample", "Analyte", "Result"),
        (code.lower(), "alb", "31,5"),
        (code, "GLU", "5,30"),
        (code, "GLU", "5.25"),
        (code, "CHOL", "4,0"),
        ("26-999999-1", "ALB", "1,0"),
        separator=";",
    )
    outcome, _ = imported(tech, run, data)
    assert [(row.row, row.refusal) for row in outcome.rows] == [
        (3, []),
        (4, []),
        # A second value for a line is refused, even when it could not be read.
        (5, ["Row 4 already gives this line."]),
        (6, ["No line of the mapping is named “CHOL”."]),
        (7, ["Specimen 26-999999-1 is not on this run."]),
    ]
    assert saved(order) == {"ALB": "31.5", "GLU": "5.30"}


def test_a_row_giving_a_line_twice_is_refused(sup, tech, order, panel):
    run = new_run(tech, panel)
    mapping_for(
        sup,
        panel,
        identifier_column="Position",
        shape=Shape.LONG,
        line_column="Analyte",
        value_column="Result",
        lines=lines_of(panel, ALB="ALB"),
    )
    data = csv_bytes(("Position", "Analyte", "Result"), ("1", "ALB", "31.5"), ("1", "ALB", "32"))
    outcome, _ = imported(tech, run, data)
    assert outcome.rows[1].refusal == ["Row 2 already gives this line."]
    assert saved(order) == {"ALB": "31.5"}


def test_a_workbook_number_is_read_as_stored_whatever_the_decimal_mark(
    sup, tech, order, plate_run, panel
):
    mapping_for(sup, panel, decimal_mark=DecimalMark.COMMA)
    data = workbook([HEADER[:3], ("A1", "31.5", "5,25")], numbers={(2, 2)})
    imported(tech, plate_run, data, name="plate.xlsx")
    assert saved(order) == {"ALB": "31.5", "GLU": "5.25"}
    assert ResultFile.objects.get().kind == FileKind.XLSX


def test_a_file_the_mapping_cannot_read_sets_nothing(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    outcome = preview(
        actor=tech, run_id=plate_run.pk, data=csv_bytes(("Sample", "ALB")), name="x.csv"
    )
    assert outcome.file_errors[0] == "Row 1 has no column named “Well”."
    assert not outcome.token
    outcome = preview(
        actor=tech, run_id=plate_run.pk, data=csv_bytes(("Well", "Other")), name="x.csv"
    )
    assert outcome.file_errors[0].startswith("Row 1 names none of the mapping's lines")


def test_a_test_without_a_mapping_cannot_import(tech, order, plate_run):
    with pytest.raises(ValidationError) as refused:
        preview(actor=tech, run_id=plate_run.pk, data=b"Well\r\n", name="x.csv")
    assert refused.value.messages == [NO_MAPPING]


def test_only_entrants_import(sup, make_user, order, plate_run, panel):
    mapping_for(sup, panel)
    desk = make_user("desk", "client_services")
    with pytest.raises(PermissionDenied):
        preview(actor=desk, run_id=plate_run.pk, data=csv_bytes(HEADER), name="x.csv")


def test_an_order_needs_the_entrant_personal_authorization(
    sup, make_user, order, plate_run, panel, clinpath
):
    mapping_for(sup, panel)
    newcomer = make_user("newcomer", "technologist")  # the role, but no personal grant yet
    data = csv_bytes(HEADER, ("A1", "31.5", "5.25", "", ""))
    outcome = preview(actor=newcomer, run_id=plate_run.pk, data=data, name="plate.csv")
    assert [row.refusal for row in outcome.rows] == [[NOT_AUTHORIZED], [NOT_AUTHORIZED]]
    assert not outcome.token and not Result.objects.exists()
    granted = authorize(sup, newcomer, clinpath)
    outcome = preview(actor=newcomer, run_id=plate_run.pk, data=data, name="plate.csv")
    assert all(row.sets for row in outcome.rows)
    withdraw(actor=sup, authorization=granted, reason="Synthetic: training lapsed.")
    with pytest.raises(ValidationError) as stale:
        import_file(
            actor=newcomer, run_id=plate_run.pk, data=data, name="plate.csv", token=outcome.token
        )
    assert stale.value.messages == [STALE]
    assert not Result.objects.exists() and not ResultFile.objects.exists()


def test_an_authorization_withdrawn_before_the_save_refuses_the_order_rows(
    sup, make_user, order, plate_run, panel, monkeypatch
):
    """The order's check passed, then save_results finds no grant (withdrawn in between)."""
    mapping_for(sup, panel)
    newcomer = make_user("newcomer", "technologist")
    monkeypatch.setattr(services, "evidence", lambda *args: {"authorization": 0})
    data = csv_bytes(HEADER, ("A1", "31.5", "5.25", "", ""))
    outcome = preview(actor=newcomer, run_id=plate_run.pk, data=data, name="plate.csv")
    assert [row.refusal for row in outcome.rows] == [[NOT_AUTHORIZED], [NOT_AUTHORIZED]]
    assert not outcome.token and not Result.objects.exists()


def test_an_order_refused_after_its_values_saved_keeps_none_and_the_others_import(
    sup, tech, order, more_orders, panel, monkeypatch
):
    """save_results refuses one order after saving part of it: that order keeps nothing,
    its rows say why, and the other order's values are imported."""
    (other,) = more_orders(1)
    run = new_run(tech, panel, layout=Layout.PLATE_96)
    well = {place.order.pk: place.place for place in places(run) if place.order}
    mapping_for(sup, panel)
    real = services.save_results

    def refusing(**kwargs):
        result = real(**kwargs)  # the values are written, then the grant check fails
        if kwargs["order_id"] == order.pk:
            raise PermissionDenied
        return result

    monkeypatch.setattr(services, "save_results", refusing)
    data = csv_bytes(
        HEADER, (well[order.pk], "31.5", "5.25", "", ""), (well[other.pk], "30", "4.5", "", "")
    )
    outcome = preview(actor=tech, run_id=run.pk, data=data, name="plate.csv")
    refusals = {(row.order.pk, row.line_name): row.refusal for row in outcome.rows}
    assert refusals[order.pk, "Albumin"] == refusals[order.pk, "Glucose"] == [NOT_AUTHORIZED]
    assert refusals[other.pk, "Albumin"] == refusals[other.pk, "Glucose"] == []
    imported_file = import_file(
        actor=tech, run_id=run.pk, data=data, name="plate.csv", token=outcome.token
    )
    assert saved(order) == {}
    assert saved(other) == {"ALB": "30", "GLU": "4.5"}
    assert {value.order_id for value in imported_file.values.all()} == {other.pk}


def test_each_choice_list_is_read_once_whatever_the_rows(
    sup, tech, more_orders, panel, monkeypatch
):
    more_orders(4)
    run = new_run(tech, panel, layout=Layout.PLATE_96)
    wells = [place.place for place in places(run) if place.order]
    assert len(wells) >= 4
    mapping_for(sup, panel)
    calls = []
    offered = services.offered_choice_values
    monkeypatch.setattr(
        services, "offered_choice_values", lambda pk: calls.append(pk) or offered(pk)
    )
    data = csv_bytes(HEADER, *((well, "", "", "negative", "") for well in wells))
    outcome = preview(actor=tech, run_id=run.pk, data=data, name="plate.csv")
    assert [row.sets for row in outcome.rows] == [True] * len(wells)
    # Once while reading the rows and once for the claim the preview binds, not once per row.
    assert len(calls) == 2 and len(set(calls)) == 1


def test_the_import_is_refused_when_anything_changed_since_the_preview(
    sup, tech, order, plate_run, panel
):
    mapping_for(sup, panel)
    data = csv_bytes(HEADER, ("A1", "31.5", "5.25", "", ""))
    outcome = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    enter(tech, order, {"RATIO": "2"})  # the order changed meanwhile
    with pytest.raises(ValidationError) as refused:
        import_file(
            actor=tech, run_id=plate_run.pk, data=data, name="plate.csv", token=outcome.token
        )
    assert refused.value.messages == [STALE]
    assert saved(order) == {"RATIO": "2"}
    assert not ResultFile.objects.exists()
    fresh = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    other = csv_bytes(HEADER, ("A1", "39.5", "5.25", "", ""))
    with pytest.raises(ValidationError):  # another file than the one previewed
        import_file(
            actor=tech, run_id=plate_run.pk, data=other, name="plate.csv", token=fresh.token
        )
    mapping_for(
        sup,
        panel,
        expected_version=1,
        header_row=1,
        lines=lines_of(panel, ALB="Albumin"),
        reason="Read albumin only.",
    )
    with pytest.raises(ValidationError):  # the mapping changed
        import_file(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv", token=fresh.token)
    assert not ResultFile.objects.exists()


def test_a_cancelled_order_takes_no_value(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    cancel(sup, order)
    outcome = preview(
        actor=tech,
        run_id=plate_run.pk,
        data=csv_bytes(HEADER, ("A1", "31.5", "", "", "")),
        name="plate.csv",
    )
    assert outcome.rows[0].refusal in (
        ["The order is cancelled."],
        ["Nothing is at A1 on this run."],
    )
    assert not outcome.token


# --- The database's rules ------------------------------------------------------------------------


def test_mappings_files_and_values_are_never_changed_or_deleted(sup, tech, order, plate_run, panel):
    mapping = mapping_for(sup, panel)
    _, result_file = imported(tech, plate_run, csv_bytes(HEADER, ("A1", "31.5", "", "", "")))
    value = ImportedValue.objects.get()
    for statement in (
        lambda: Mapping.objects.filter(pk=mapping.pk).update(header_row=2),
        lambda: Mapping.objects.filter(pk=mapping.pk).delete(),
        lambda: mapping.lines.all().delete(),
        lambda: ResultFile.objects.filter(pk=result_file.pk).update(original_name="other.csv"),
        lambda: ImportedValue.objects.filter(pk=value.pk).update(row=9),
        lambda: ImportedValue.objects.filter(pk=value.pk).delete(),
    ):
        with pytest.raises((IntegrityError, InternalError)), transaction.atomic():
            statement()


def test_an_imported_value_names_a_revision_of_its_own_line(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    _, result_file = imported(tech, plate_run, csv_bytes(HEADER, ("A1", "31.5", "5.25", "", "")))
    alb, glu = (ImportedValue.objects.get(component__code=code) for code in ("ALB", "GLU"))
    enter(tech, order, {"RATIO": "2"})
    ratio = Result.objects.get(order=order, component__code="RATIO").revisions.get()
    with pytest.raises((IntegrityError, InternalError)), transaction.atomic():
        ImportedValue.objects.create(
            file=result_file, row=9, order=order, component=alb.component, revision=ratio
        )
    assert glu.revision.result.component_id == glu.component_id


def test_a_value_changed_by_hand_no_longer_shows_the_file(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    imported(tech, plate_run, csv_bytes(HEADER, ("A1", "31.5", "5.25", "", "")))
    enter(tech, order, {"ALB": "30.5"}, reason="Repeated after dilution.")
    assert [label for label, _ in origins(order).values()] == ["From plate.csv, row 2"]


def test_a_value_with_a_point_is_refused_under_a_comma_decimal_mark(sup, tech, order, panel):
    run = new_run(tech, panel)
    mapping_for(
        sup,
        panel,
        identifier_column="Position",
        separator=Separator.SEMICOLON,
        decimal_mark=DecimalMark.COMMA,
    )
    data = csv_bytes(("Position", "Albumin", "Glucose"), ("1", "31,5", "5.25"), separator=";")
    outcome, _ = imported(tech, run, data)
    assert outcome.rows[1].refusal == [
        "This mapping reads a comma as the decimal mark: the value has a point."
    ]
    assert saved(order) == {"ALB": "31.5"}


def test_zero_padded_wells_are_read(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    imported(tech, plate_run, csv_bytes(HEADER, ("A01", "31.5", "", "", "")))
    assert saved(order) == {"ALB": "31.5"}


def test_a_choice_matching_two_values_is_refused(sup, tech, order, plate_run, panel, posneg):
    from catalog.choice_lists import add_choice_value

    add_choice_value(actor=sup, choice_list_id=posneg.pk, code="POSITIVE", label="Weak", order=3)
    mapping_for(sup, panel)
    outcome = preview(
        actor=tech,
        run_id=plate_run.pk,
        data=csv_bytes(HEADER, ("A1", "", "", "Positive", "")),
        name="plate.csv",
    )
    assert outcome.rows[0].refusal == ["“Positive” is not a choice of Hw line."]


def test_a_workbook_error_cell_is_refused(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    sheet = (
        f'<worksheet xmlns="{ns}"><sheetData>'
        '<row r="1"><c r="A1" t="inlineStr"><is><t>Well</t></is></c>'
        '<c r="B1" t="inlineStr"><is><t>Note</t></is></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>A1</t></is></c>'
        '<c r="B2" t="e"><v>#DIV/0!</v></c></row></sheetData></worksheet>'
    )
    data = workbook([], extra_parts={"xl/worksheets/sheet1.xml": sheet})
    outcome = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.xlsx")
    assert outcome.rows[0].refusal == ["The workbook cell holds an error (#DIV/0!)."]


def test_a_huge_exponent_is_refused_before_it_is_written_out():
    data = workbook([("Well", "Albumin"), ("A1", "1E+999999999")], numbers={(2, 2)})
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.NUMBER_OUT_OF_RANGE]


def test_an_exponent_is_written_out_up_to_the_limit_and_refused_past_it():
    # Excel's smallest double, 4.9E-324, is within the limit.
    data = workbook([("Well", "P"), ("A1", "4.9E-324")], numbers={(2, 2)})
    assert reading.read(data, name="plate.xlsx", delimiter=",").rows[1][1].endswith("49")
    limit = reading.MAX_EXPONENT
    data = workbook([("Well", "Albumin"), ("A1", f"1E-{limit}")], numbers={(2, 2)})
    written = reading.read(data, name="plate.xlsx", delimiter=",").rows[1][1]
    assert written == "0." + "0" * (limit - 1) + "1"
    data = workbook([("Well", "Albumin"), ("A1", f"1E-{limit + 1}")], numbers={(2, 2)})
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.NUMBER_OUT_OF_RANGE]


def _sheet(rows_xml):
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    return (
        f'<?xml version="1.0"?><worksheet xmlns="{ns}">'
        f"<sheetData>{rows_xml}</sheetData></worksheet>"
    )


def test_small_numbers_written_out_cannot_exceed_the_text_limit():
    # Each cell is short in the file but about a hundred characters written out.
    cells = "".join(f'<c r="{chr(65 + c)}{{r}}"><v>1E-99</v></c>' for c in range(20))
    rows = "".join(f'<row r="{r}">{cells.format(r=r)}</row>' for r in range(1, 1500))
    data = workbook([], extra_parts={"xl/worksheets/sheet1.xml": _sheet(rows)})
    assert len(data) < reading.MAX_BYTES
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.TOO_MUCH_TEXT]


def test_a_long_shared_string_repeated_cannot_exceed_the_text_limit():
    cells = "".join(f'<c r="{chr(65 + c)}{{r}}" t="s"><v>0</v></c>' for c in range(20))
    rows = "".join(f'<row r="{r}">{cells.format(r=r)}</row>' for r in range(1, 100))
    data = workbook(
        [("x" * reading.MAX_CELL,)], extra_parts={"xl/worksheets/sheet1.xml": _sheet(rows)}
    )
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.TOO_MUCH_TEXT]


def test_a_worksheet_of_many_small_elements_is_read_as_a_stream():
    import tracemalloc

    first = '<row r="1"><c r="A1" t="inlineStr"><is><t>Well</t></is></c></row>'
    sheet = _sheet(first + "<x/>" * 900_000)
    data = workbook([], extra_parts={"xl/worksheets/sheet1.xml": sheet})
    assert len(sheet) < reading.MAX_EXPANDED and len(data) < reading.MAX_BYTES
    tracemalloc.start()
    try:
        table = reading.read(data, name="plate.xlsx", delimiter=",")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert table.rows == [["Well"]]
    assert peak < 32 * 1024 * 1024  # parsed whole, the elements take well over 100 MB


@pytest.mark.parametrize("part", ["xl/sharedStrings.xml", "xl/worksheets/sheet1.xml"])
def test_deeply_nested_elements_are_refused_at_once(part):
    import time

    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    depth = 500_000  # a few kilobytes zipped; scanning every open element would take hours
    root = "sst" if part.endswith("sharedStrings.xml") else "worksheet"
    nested = f'<{root} xmlns="{ns}">' + "<a>" * depth + "</a>" * depth + f"</{root}>"
    data = workbook([("Well",)], extra_parts={part: nested})
    assert len(data) < reading.MAX_BYTES
    started = time.monotonic()
    with pytest.raises(ValidationError) as caught:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert caught.value.messages == [reading.NOT_XLSX]
    assert time.monotonic() - started < 5
    shallow = "<a>" * (reading.MAX_DEPTH - 3) + "</a>" * (reading.MAX_DEPTH - 3)
    first = f'<row r="1"><c r="A1" t="inlineStr"><is><t>Well</t></is></c></row>{shallow}'
    table = reading.read(
        workbook([], extra_parts={"xl/worksheets/sheet1.xml": _sheet(first)}),
        name="plate.xlsx",
        delimiter=",",
    )
    assert table.rows == [["Well"]]


def test_a_row_number_too_long_to_be_a_row_is_refused():
    rows = f'<row r="{"1" * 5000}"><c r="A1"><v>1</v></c></row>'
    data = workbook([], extra_parts={"xl/worksheets/sheet1.xml": _sheet(rows)})
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.TOO_MANY_ROWS]


def test_a_workbook_part_in_another_encoding_is_refused():
    sheet = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY a "a">]><w/>'
    data = workbook(
        [("Well",)], extra_parts={"xl/worksheets/sheet1.xml": sheet.encode("utf-16-le")}
    )
    with pytest.raises(ValidationError) as refused:
        reading.read(data, name="plate.xlsx", delimiter=",")
    assert refused.value.messages == [reading.NOT_XLSX]


def test_the_import_keeps_the_name_previewed(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    data = csv_bytes(HEADER, ("A1", "31.5", "", "", ""))
    outcome = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    with pytest.raises(ValidationError) as refused:
        import_file(
            actor=tech, run_id=plate_run.pk, data=data, name="other.csv", token=outcome.token
        )
    assert refused.value.messages == [STALE]
    assert not ResultFile.objects.exists()


def test_a_column_named_twice_is_refused_rather_than_guessed(sup, tech, order, plate_run, panel):
    mapping_for(sup, panel)
    data = csv_bytes(("Well", "Albumin", "Albumin", "Glucose"), ("A1", "31.5", "29.0", "5.25"))
    outcome = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    assert not outcome.token and not outcome.rows
    assert outcome.file_errors == [
        "Row 1 names the column “Albumin” more than once, so it is not clear which to read."
    ]


def test_a_mapping_cannot_be_saved_for_a_test_without_a_revision(sup, panel):
    from catalog.models import Test

    # Inserted without a revision, as the catalog's rules still allow (never set back to none).
    draft = Test.objects.create(code="DRAFT", name="Synthetic draft panel", section=panel.section)
    assert draft.current_revision_id is None
    assert mappable_components(draft) == []
    with pytest.raises(ValidationError) as refused:
        save_mapping(
            actor=sup,
            test_id=draft.pk,
            expected_version=0,
            separator=Separator.COMMA,
            decimal_mark=DecimalMark.POINT,
            header_row=1,
            identifier_column="Well",
            identifies=Identifies.PLACE,
            shape=Shape.WIDE,
            lines={},
        )
    assert refused.value.messages == [MAPPING_CHANGED]


def test_a_file_reads_with_its_run_test_and_values_are_for_orders_on_the_run(
    sup, tech, order, plate_run, panel, chem, more_orders
):
    mapping_for(sup, panel)
    _, result_file = imported(tech, plate_run, csv_bytes(HEADER, ("A1", "31.5", "", "", "")))
    value = ImportedValue.objects.get()
    elsewhere = more_orders(1)[0]  # placed after the run was set up, so not on it
    enter(tech, elsewhere, {"ALB": "30"})
    revision = Result.objects.get(order=elsewhere, component__code="ALB").revisions.get()
    with pytest.raises((IntegrityError, InternalError)), transaction.atomic():
        ImportedValue.objects.create(
            file=result_file, row=9, order=elsewhere, component=value.component, revision=revision
        )
    other_test_run = new_run(tech, chem, gather=False)
    copied = {
        field.attname: getattr(result_file, field.attname)
        for field in ResultFile._meta.concrete_fields
        if field.name not in ("id", "run")
    }
    with pytest.raises((IntegrityError, InternalError)), transaction.atomic():
        ResultFile.objects.create(**copied, run=other_test_run)


def test_records_and_their_history_cannot_be_unapplied(sup, panel):
    from django.db import connection

    from imports.migrations import _rules

    mapping_for(sup, panel)
    with pytest.raises((IntegrityError, InternalError)), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(_rules.DROP)


# --- Runs decided, and lines entered again ------------------------------------------------------


def test_a_decided_run_takes_no_file(sup, tech, second, order, plate_run, panel):
    from runs.models import Decision
    from runs.services import DECIDED
    from runs.tests.conftest import decide

    mapping_for(sup, panel)
    data = csv_bytes(HEADER, ("A1", "31.5", "", "", ""))
    before = preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    assert before.token
    decide(second, plate_run, Decision.REJECTED, reason="Control failed.")
    with pytest.raises(ValidationError, match="decided"):
        preview(actor=tech, run_id=plate_run.pk, data=data, name="plate.csv")
    with pytest.raises(ValidationError) as caught:
        import_file(
            actor=tech, run_id=plate_run.pk, data=data, name="plate.csv", token=before.token
        )
    assert caught.value.messages == [DECIDED]
    assert not Result.objects.exists() and not ResultFile.objects.exists()


def test_a_file_enters_again_the_lines_left_on_a_run_that_was_not_accepted(
    sup, tech, second, order, panel
):
    from runs import evidence
    from runs.entry import AGAIN
    from runs.models import Decision
    from runs.tests.conftest import decide

    mapping_for(sup, panel)
    first = new_run(tech, panel, layout=Layout.PLATE_96)
    enter(tech, order, {"ALB": "30.0"})
    decide(second, first, Decision.REJECTED, reason="Control failed.")
    again = new_run(tech, panel, layout=Layout.PLATE_96)
    data = csv_bytes(HEADER, ("A1", "31.5", "5.25", "", ""))
    outcome = preview(actor=tech, run_id=again.pk, data=data, name="plate.csv")
    by_line = {row.line_name: row for row in outcome.rows}
    assert by_line["Albumin"].sets and by_line["Albumin"].left == (first.number,)
    assert by_line["Glucose"].sets and by_line["Glucose"].left == ()
    result_file = import_file(
        actor=tech, run_id=again.pk, data=data, name="plate.csv", token=outcome.token
    )
    assert saved(order) == {"ALB": "31.5", "GLU": "5.25"}
    albumin = Result.objects.get(order=order, component__code="ALB")
    assert albumin.revision == 2
    assert albumin.revisions.get(number=2).reason == AGAIN.format(
        run=again.number, left=first.number
    )
    glucose = Result.objects.get(order=order, component__code="GLU")
    assert glucose.revisions.get(number=1).reason == ""
    assert evidence.reentry([order.pk]) == {}
    values = {v.component.code: v.revision for v in result_file.values.all()}
    assert (values["ALB"].result_id, values["ALB"].number) == (albumin.pk, 2)
    assert (values["GLU"].result_id, values["GLU"].number) == (glucose.pk, 1)
    # Entered again once, the line is like any saved line: a second file is refused it.
    later = preview(actor=tech, run_id=again.pk, data=data, name="plate.csv")
    assert {row.line_name: row.sets for row in later.rows} == {"Albumin": False, "Glucose": False}
