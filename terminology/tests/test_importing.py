"""Importing code maps from a CSV file: a preview that stores nothing, a commit that writes every
row or none, and a file that is untrusted input (any encoding, any bytes, any cell) answered with
a message and never a server error.

Synthetic data only. Days come from `services.today()` (the `day` fixture).
"""

import csv
import hashlib
import io
import json
from datetime import timedelta

import pytest
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError

from core.models import AuditEvent
from terminology import importing, services
from terminology.importing import commit_file, preview_file
from terminology.models import CodeMap

from .conftest import KEEPERS, NOT_KEEPERS

pytestmark = pytest.mark.django_db

HEADER = list(importing.NAMES)


@pytest.fixture
def make_row(day):
    """One row of a file (a dict by column name): a species map in use since 30 days ago."""

    def make(**values):
        return {
            "kind": "species",
            "local_code": "DOG",
            "system": "Example terms",
            "code": "EX-1",
            "display": "",
            "release": "",
            "valid_from": (day - timedelta(days=30)).isoformat(),
            "valid_to": "",
            "note": "",
            **values,
        }

    return make


def build(rows, header=None, *, encoding="utf-8", bom=False):
    """The bytes of a CSV file of these rows (dicts or lists)."""
    header = header if header is not None else HEADER
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([row.get(name, "") for name in header] if isinstance(row, dict) else row)
    text = out.getvalue()
    if encoding == "utf-16":
        return text.encode("utf-16")  # with its byte-order mark
    return ("﻿" + text if bom else text).encode(encoding)


def maps():
    return CodeMap.objects.count()


def events(*actions):
    found = AuditEvent.objects.filter(object_type__in=("terminology.codemap", "terminology.import"))
    return found.filter(action__in=actions) if actions else found


def everything():
    return AuditEvent.objects.filter(
        object_type__in=("terminology.codemap", "terminology.import")
    ).count()


def messages(preview):
    return " | ".join(
        [*preview.file_errors, *(error for row in preview.rows for error in row.errors)]
    )


def imported(keeper, data):
    """Preview and commit the file as the pages do."""
    preview = preview_file(actor=keeper, data=data)
    assert preview.token, messages(preview)
    return commit_file(actor=keeper, data=data, token=preview.token)


# Preview and commit --------------------------------------------------------------------------


def test_a_preview_stores_nothing(keeper, make_row):
    data = build([make_row(), make_row(local_code="CAT", code="EX-2")])
    preview = preview_file(actor=keeper, data=data)
    assert preview.ok
    assert preview.counts == {"rows": 2, "created": 2, "unchanged": 0, "refused": 0}
    assert [row.action for row in preview.rows] == ["create", "create"]
    assert preview.token
    assert maps() == 0
    assert everything() == 0
    # Previewing again, and for a file with refused rows, stores nothing either.
    preview_file(actor=keeper, data=data)
    preview_file(actor=keeper, data=build([make_row(valid_from="soon")]))
    assert maps() == 0 and everything() == 0


def test_a_commit_writes_every_row(keeper, make_row, day):
    rows = [
        make_row(display="Dog", release="2026", note="from the licence"),
        make_row(local_code="CAT", code="EX-2", valid_to=(day + timedelta(days=60)).isoformat()),
        make_row(kind="breed", local_code="dog / beagle", system="loinc", code="EX-3"),
    ]
    data = build(rows)
    result = imported(keeper, data)
    assert result.counts == {"rows": 3, "created": 3, "unchanged": 0, "refused": 0}
    assert maps() == 3
    dog = CodeMap.objects.get(local_code="DOG")
    assert (dog.code, dog.display, dog.system_release, dog.note) == (
        "EX-1",
        "Dog",
        "2026",
        "from the licence",
    )
    assert dog.created_by == keeper and dog.valid_to is None
    assert CodeMap.objects.get(local_code="CAT").valid_to == day + timedelta(days=60)
    breed = CodeMap.objects.get(local_kind="breed")
    assert (breed.local_code, breed.system) == ("DOG/BEAGLE", "LOINC")


def test_each_created_map_has_its_own_event_and_the_file_has_a_summary(keeper, make_row):
    data = build([make_row(), make_row(local_code="CAT", code="EX-2")])
    sha = hashlib.sha256(data).hexdigest()
    imported(keeper, data)
    created = events("codemap.created")
    assert created.count() == 2
    assert {event.object_id for event in created} == {
        str(pk) for pk in CodeMap.objects.values_list("pk", flat=True)
    }
    for event in created:
        assert event.actor == keeper
        assert event.object_type == "terminology.codemap"
        assert event.reason == f"Imported from a CSV file, SHA-256 {sha}"
    summary = events("codemap.file_imported").get()
    assert summary.object_type == "terminology.import"
    assert summary.object_id == sha
    assert summary.actor == keeper
    assert summary.after == {
        "file_sha256": sha,
        "file_bytes": len(data),
        "rows": 2,
        "created": 2,
        "unchanged": 0,
        "refused": 0,
    }
    assert events().count() == 3


def test_the_summary_holds_counts_and_checksum_only(keeper, make_row):
    secret_display = "Canis lupus familiaris (display text)"
    data = build(
        [
            make_row(display=secret_display, code="SECRET-CODE-77", note="a private note"),
            make_row(local_code="CAT", code="OTHER-CODE-88", display="Felis catus (display)"),
        ]
    )
    imported(keeper, data)
    summary = events("codemap.file_imported").get()
    text = json.dumps([summary.before, summary.after]) + summary.reason + summary.object_id
    for leaked in (secret_display, "SECRET-CODE-77", "OTHER-CODE-88", "Felis", "a private note"):
        assert leaked not in text
    assert "DOG" not in text and "CAT" not in text and "Example terms" not in text
    assert set(summary.after) == {
        "file_sha256",
        "file_bytes",
        "rows",
        "created",
        "unchanged",
        "refused",
    }


def test_a_file_is_imported_by_a_token_of_its_own_preview_only(keeper, make_row):
    data = build([make_row()])
    token = preview_file(actor=keeper, data=data).token
    other = build([make_row(local_code="CAT", code="EX-2")])
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=other, token=token)
    assert refused.value.messages == [importing.STALE]
    assert maps() == 0 and everything() == 0
    commit_file(actor=keeper, data=data, token=token)
    assert maps() == 1


def test_one_refused_row_means_nothing_is_written(keeper, make_row):
    data = build(
        [
            make_row(),
            make_row(local_code="CAT", code="EX-2", valid_from="not-a-date"),
            make_row(local_code="PIG", code="EX-3"),
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    assert not preview.ok
    assert preview.counts["refused"] == 1 and preview.counts["created"] == 2
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=preview.token)
    assert "1 refused row(s)" in refused.value.messages[0]
    assert "Nothing was imported" in refused.value.messages[0]
    assert maps() == 0 and everything() == 0


def test_a_row_the_service_refuses_stops_the_whole_file_and_writes_nothing(
    keeper, make_row, add_map, day
):
    add_map(local_code="CAT", code="EX-OLD", valid_from=day - timedelta(days=100))
    before = everything()
    data = build(
        [
            make_row(),
            make_row(local_code="CAT", code="EX-2"),  # overlaps the open-ended CAT map
            make_row(local_code="PIG", code="EX-3"),
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    assert not preview.ok
    bad = preview.refused_rows
    assert [row.line for row in bad] == [3]
    assert "already has a map" in bad[0].errors[0]
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=preview.token)
    assert "Nothing was imported" in refused.value.messages[0]
    assert maps() == 1 and everything() == before
    assert not CodeMap.objects.filter(local_code__in=["DOG", "PIG"]).exists()


def test_the_rows_of_one_file_are_checked_against_each_other(keeper, make_row, day):
    """Two rows for one record and system that are in use on the same days: the second is
    refused, as it would be if added by hand after the first."""
    data = build(
        [
            make_row(),
            make_row(code="EX-2", valid_from=(day - timedelta(days=10)).isoformat()),
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    assert [row.ok for row in preview.rows] == [True, False]
    assert "already has a map" in preview.rows[1].errors[0]
    assert maps() == 0


def test_touching_rows_of_one_file_are_both_written(keeper, make_row, day):
    middle = (day + timedelta(days=10)).isoformat()
    data = build([make_row(valid_to=middle), make_row(code="EX-2", valid_from=middle)])
    imported(keeper, data)
    assert maps() == 2


# What a refused row says ---------------------------------------------------------------------


def test_a_refused_row_names_its_line_and_the_reason(keeper, make_row):
    data = build(
        [
            make_row(),
            make_row(local_code="CAT", code="EX-2", valid_from="2030-02-30"),
            make_row(kind="pet", local_code="PIG", code="EX-3"),
            make_row(local_code="not a code!", code="EX-4"),
            make_row(local_code="OWL", code="EX-5", valid_from=""),
            make_row(local_code="EEL", code="", system=""),
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    by_line = {row.line: row for row in preview.rows}
    assert by_line[2].ok
    assert "valid_from: '2030-02-30' is not a date in the calendar" in by_line[3].errors[0]
    assert "kind: 'pet' is not one of" in by_line[4].errors[0]
    assert by_line[5].errors[0].startswith("local_code: ")
    assert by_line[6].errors == ["valid_from: required."]
    assert sorted(by_line[7].errors) == ["code: required.", "system: required."]
    assert preview.error_count == 5
    assert [row.line for row in preview.ordered_rows] == [3, 4, 5, 6, 7, 2]  # refused ones first


@pytest.mark.parametrize(
    "text",
    [
        "2030-1-5",
        "05/01/2030",
        "2030/01/05",
        "20300105",
        "２０３０-０１-０１",
        "2030-01-05T00:00",
        "x",
    ],
)
def test_a_date_that_is_not_yyyy_mm_dd_is_refused(keeper, make_row, text):
    for column in ("valid_from", "valid_to"):
        preview = preview_file(actor=keeper, data=build([make_row(**{column: text})]))
        assert not preview.ok
        assert preview.rows[0].errors[0].startswith(f"{column}: ")
    assert maps() == 0


def test_an_end_that_is_not_after_the_first_day_names_its_column(keeper, make_row, day):
    start = (day - timedelta(days=30)).isoformat()
    for end in (start, (day - timedelta(days=31)).isoformat()):
        preview = preview_file(actor=keeper, data=build([make_row(valid_to=end)]))
        assert not preview.ok
        assert preview.rows[0].errors == [f"valid_to: {services.ENDS_BEFORE}"]


def test_line_numbers_count_the_lines_of_a_cell_that_spans_several(keeper, make_row):
    data = build(
        [
            make_row(note="first line\nsecond line\nthird line"),  # lines 2 to 4
            make_row(local_code="CAT", code="EX-2", valid_from="never"),  # line 5
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    assert [row.line for row in preview.rows] == [2, 5]
    assert preview.rows[1].errors


def test_a_cell_repeated_in_a_message_is_cut(keeper, make_row):
    long = "x" * 500
    preview = preview_file(actor=keeper, data=build([make_row(kind=long)]))
    message = preview.rows[0].errors[0]
    assert long not in message and "…" in message and len(message) < 200
    preview = preview_file(actor=keeper, data=build([make_row(valid_from=long)]))
    assert long not in preview.rows[0].errors[0]


def test_a_row_with_too_few_or_too_many_cells_is_refused(keeper, make_row):
    good = [make_row()[name] for name in HEADER]
    data = build([good[:-1], [*good, "extra"], good])
    preview = preview_file(actor=keeper, data=data)
    assert preview.rows[0].errors == ["Expected 9 cells, found 8."]
    assert preview.rows[1].errors == ["Expected 9 cells, found 10."]
    assert preview.rows[2].ok


def test_a_kind_in_capitals_and_a_local_code_with_spaces_are_accepted(keeper, make_row):
    data = build([make_row(kind="BREED", local_code=" dog / beagle ", system="  Example   terms ")])
    imported(keeper, data)
    code_map = CodeMap.objects.get()
    assert (code_map.local_kind, code_map.local_code, code_map.system) == (
        "breed",
        "DOG/BEAGLE",
        "Example terms",
    )


def test_text_that_does_not_print_is_a_refused_row(keeper, make_row):
    for column, named in (("code", "code"), ("display", "display"), ("release", "release")):
        preview = preview_file(actor=keeper, data=build([make_row(**{column: "a\u200bb"})]))
        assert not preview.ok
        assert preview.rows[0].errors[0].startswith(f"{named}: ")


# The header ----------------------------------------------------------------------------------


def test_an_unknown_column_is_refused(keeper, make_row):
    preview = preview_file(actor=keeper, data=build([make_row()], HEADER + ["colour"]))
    assert preview.file_errors and "unknown column(s) colour" in preview.file_errors[0]
    assert not preview.ok and preview.token == "" and preview.rows == []
    assert maps() == 0


def test_a_column_named_twice_is_refused(keeper, make_row):
    preview = preview_file(actor=keeper, data=build([make_row()], HEADER + ["code"]))
    assert any("named twice: code" in error for error in preview.file_errors)
    assert not preview.ok and preview.token == ""


def test_a_missing_required_column_is_refused(keeper, make_row):
    header = [name for name in HEADER if name != "system"]
    preview = preview_file(actor=keeper, data=build([make_row()], header))
    assert any("missing column(s) system" in error for error in preview.file_errors)
    assert not preview.ok


def test_every_header_problem_is_named_at_once(keeper, make_row):
    header = [name for name in HEADER if name != "system"] + ["colour", "code"]
    preview = preview_file(actor=keeper, data=build([make_row()], header))
    text = " ".join(preview.file_errors)
    assert "unknown" in text and "named twice" in text and "missing" in text


def test_the_optional_columns_may_be_left_out_and_names_are_read_in_any_case(keeper, make_row):
    header = [" Kind ", "LOCAL_CODE", "System", "code", "Valid_From"]
    row = ["species", "DOG", "Example terms", "EX-1", make_row()["valid_from"]]
    imported(keeper, build([row], header=header))
    code_map = CodeMap.objects.get()
    assert (code_map.display, code_map.system_release, code_map.note) == ("", "", "")
    assert code_map.valid_to is None


def test_the_columns_may_come_in_any_order(keeper, day):
    header = ["valid_from", "code", "system", "local_code", "kind"]
    data = build(
        [[(day - timedelta(days=3)).isoformat(), "EX-1", "Example terms", "DOG", "species"]], header
    )
    imported(keeper, data)
    assert CodeMap.objects.get().local_code == "DOG"


def test_the_template_is_a_header_only_file_that_is_refused_as_empty(keeper):
    preview = preview_file(actor=keeper, data=importing.template_bytes())
    assert preview.file_errors == ["The file has a header but no rows."]
    assert importing.template_bytes().startswith(b"\xef\xbb\xbf")


# The file ------------------------------------------------------------------------------------


def test_an_empty_file_is_refused(keeper):
    preview = preview_file(actor=keeper, data=b"")
    assert preview.file_errors == ["The file is empty."]
    assert not preview.ok and preview.token == ""


def test_a_file_of_a_header_only_is_refused(keeper):
    preview = preview_file(actor=keeper, data=build([]))
    assert preview.file_errors == ["The file has a header but no rows."]
    assert not preview.ok


def test_blank_lines_are_skipped_and_a_file_of_only_blank_lines_has_no_rows(keeper, make_row):
    data = build([make_row()]) + b"\r\n,,,,,,,,\r\n   \r\n"
    preview = preview_file(actor=keeper, data=data)
    assert len(preview.rows) == 1 and preview.ok
    only_blank = build([]) + b"\r\n,,,,,,,,\r\n"
    assert preview_file(actor=keeper, data=only_blank).file_errors == [
        "The file has a header but no rows."
    ]


def test_more_than_the_most_rows_is_refused(keeper, make_row, monkeypatch):
    monkeypatch.setattr(importing, "MAX_ROWS", 2)
    codes = ["DOG", "CAT", "PIG"]
    data = build([make_row(local_code=code) for code in codes])
    preview = preview_file(actor=keeper, data=data)
    assert preview.file_errors == ["More than 2 rows. Split the file."]
    assert not preview.ok and preview.token == "" and len(preview.rows) == 2
    with pytest.raises(ValidationError):
        commit_file(actor=keeper, data=data, token=preview.token)
    assert maps() == 0
    # Exactly the most is fine.
    assert preview_file(actor=keeper, data=build([make_row(local_code=c) for c in codes[:2]])).ok


def test_a_file_larger_than_the_most_bytes_is_refused(keeper):
    data = b"a" * (importing.MAX_BYTES + 1)
    preview = preview_file(actor=keeper, data=data)
    assert len(preview.file_errors) == 1 and "larger than 1024 KiB" in preview.file_errors[0]
    assert preview.size == len(data) and preview.sha256 == hashlib.sha256(data).hexdigest()
    assert not preview.ok and preview.token == ""


def test_a_file_of_exactly_the_most_bytes_is_not_refused_for_its_size(keeper, make_row):
    base = build([make_row(note="n")])
    data = build([make_row(note="n" * (importing.MAX_BYTES - len(base) + 1))])
    assert len(data) == importing.MAX_BYTES
    preview = preview_file(actor=keeper, data=data)
    assert not any("larger than" in error for error in preview.file_errors)  # a cell this long is
    assert not preview.ok  # refused for its length, with a message


def test_a_file_that_is_not_utf8_is_refused_with_a_message(keeper, make_row):
    data = build([make_row(display="Café")], encoding="cp1252")
    assert b"\xe9" in data
    preview = preview_file(actor=keeper, data=data)
    assert len(preview.file_errors) == 1 and "not UTF-8" in preview.file_errors[0]
    assert not preview.ok and maps() == 0
    for junk in (b"\xff\xff\xff\xff", b"\x80abc", bytes(range(256))):
        assert preview_file(actor=keeper, data=junk).file_errors


def test_utf8_with_a_byte_order_mark_is_accepted(keeper, make_row):
    data = build([make_row(display="Café ünï")], bom=True)
    assert data.startswith(b"\xef\xbb\xbf")
    imported(keeper, data)
    assert CodeMap.objects.get().display == "Café ünï"
    # The same file without the mark reads as the same row.
    plain = preview_file(actor=keeper, data=build([make_row(display="Café ünï")], bom=False))
    assert plain.ok and plain.counts["unchanged"] == 1


def test_utf16_with_a_byte_order_mark_is_accepted(keeper, make_row):
    data = build([make_row(display="Café ünï")], encoding="utf-16")
    assert data[:2] in (b"\xff\xfe", b"\xfe\xff")
    imported(keeper, data)
    assert CodeMap.objects.get().display == "Café ünï"


def test_utf16_big_endian_with_a_byte_order_mark_is_accepted(keeper, make_row):
    text = build([make_row(display="Café")]).decode("utf-8")
    data = b"\xfe\xff" + text.encode("utf-16-be")
    imported(keeper, data)
    assert CodeMap.objects.get().display == "Café"


def test_utf16_without_a_byte_order_mark_is_refused_with_a_message(keeper, make_row):
    text = build([make_row()]).decode("utf-8")
    for data in (text.encode("utf-16-le"), text.encode("utf-16-be")):
        preview = preview_file(actor=keeper, data=data)
        assert preview.file_errors and not preview.ok
    assert maps() == 0


def test_a_nul_byte_is_refused(keeper, make_row):
    data = build([make_row(note="a\x00b")])
    assert b"\x00" in data
    preview = preview_file(actor=keeper, data=data)
    assert len(preview.file_errors) == 1 and "NUL" in preview.file_errors[0]
    assert not preview.ok and preview.token == ""
    assert preview_file(actor=keeper, data=b"\x00").file_errors


def test_an_open_quote_is_refused_without_an_exception(keeper, make_row):
    head = ",".join(HEADER) + "\r\n"
    for body in ('"species,DOG,Example terms,EX-1,,,2030-01-01,,\r\n', 'species,"DOG,x\r\n'):
        preview = preview_file(actor=keeper, data=(head + body).encode())
        assert any("not well-formed CSV" in error for error in preview.file_errors)
        assert not preview.ok and preview.token == ""
    # An open quote in the header row itself.
    preview = preview_file(actor=keeper, data=b'"kind,local_code\r\nspecies,DOG\r\n')
    assert preview.file_errors and not preview.ok
    assert maps() == 0


def test_a_good_row_then_an_open_quote_writes_nothing(keeper, make_row):
    data = build([make_row()]) + b'species,"CAT\r\n'
    preview = preview_file(actor=keeper, data=data)
    assert not preview.ok and preview.token == ""
    with pytest.raises(ValidationError):
        commit_file(actor=keeper, data=data, token="")
    assert maps() == 0


def test_a_cell_larger_than_the_csv_field_limit_is_refused_without_an_exception(keeper, make_row):
    data = build([make_row(note="n" * 200_000)])
    assert len(data) < importing.MAX_BYTES
    preview = preview_file(actor=keeper, data=data)
    assert not preview.ok
    assert maps() == 0


@pytest.mark.parametrize(
    "cell", ['=HYPERLINK("x")', "+1", "@SUM(1)", "-2", "=1+1", "-cmd|' /C calc'!A0"]
)
def test_a_cell_that_looks_like_a_formula_is_stored_exactly_as_text(keeper, make_row, cell):
    data = build([make_row(code=cell, display=cell, release=cell, note=cell)])
    imported(keeper, data)
    code_map = CodeMap.objects.get()
    assert (code_map.code, code_map.display, code_map.system_release, code_map.note) == (
        cell,
        cell,
        cell,
        cell,
    )


@pytest.mark.parametrize("cell", ['=HYPERLINK("x")', "+1", "@SUM(1)", "-2"])
def test_a_formula_where_a_code_or_a_date_belongs_is_a_refused_row_not_evaluated(
    keeper, make_row, cell
):
    for column in ("kind", "local_code", "valid_from", "valid_to"):
        preview = preview_file(actor=keeper, data=build([make_row(**{column: cell})]))
        assert not preview.ok
        assert preview.rows[0].errors
    assert maps() == 0


def test_the_same_row_twice_in_one_file_is_refused_naming_the_first(keeper, make_row):
    data = build([make_row(), make_row(local_code="CAT", code="EX-2"), make_row()])
    preview = preview_file(actor=keeper, data=data)
    assert preview.rows[2].errors == [
        "Duplicate of line 2: one row per record, system and first day."
    ]
    assert preview.rows[0].ok and preview.rows[1].ok
    with pytest.raises(ValidationError):
        commit_file(actor=keeper, data=data, token=preview.token)
    assert maps() == 0


def test_a_duplicate_is_found_whatever_the_spacing_and_capitals(keeper, make_row):
    data = build(
        [
            make_row(system="Example terms"),
            make_row(system="  EXAMPLE   TERMS ", local_code=" dog ", kind="SPECIES", code="EX-2"),
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    assert "Duplicate of line 2" in preview.rows[1].errors[0]


def test_a_known_system_is_one_system_whatever_its_capitals(keeper, make_row):
    data = build([make_row(system="loinc"), make_row(system="LOINC", code="EX-2")])
    preview = preview_file(actor=keeper, data=data)
    assert "Duplicate of line 2" in preview.rows[1].errors[0]


# Unchanged rows ------------------------------------------------------------------------------


def test_a_row_identical_to_an_existing_map_is_unchanged(keeper, make_row, add_map, day):
    add_map(display="Dog", system_release="2026", note="n", code="EX-1")
    data = build(
        [
            make_row(display="Dog", release="2026", note="n"),
            make_row(local_code="CAT", code="EX-2"),
        ]
    )
    preview = preview_file(actor=keeper, data=data)
    assert [row.action for row in preview.rows] == ["unchanged", "create"]
    assert preview.counts == {"rows": 2, "created": 1, "unchanged": 1, "refused": 0}
    imported(keeper, data)
    assert maps() == 2
    summary = events("codemap.file_imported").get()
    assert summary.after["created"] == 1 and summary.after["unchanged"] == 1
    assert events("codemap.created").count() == 2  # the fixture's map and the new one


def test_a_row_for_an_existing_first_day_with_other_values_is_refused_not_unchanged(
    keeper, make_row, add_map
):
    add_map(display="Dog")
    preview = preview_file(actor=keeper, data=build([make_row(display="Canine")]))
    assert not preview.ok
    assert preview.rows[0].action == ""
    assert "already has a map" in preview.rows[0].errors[0]


def test_a_row_is_unchanged_whatever_the_capitals_of_a_system_it_names(keeper, make_row, add_map):
    add_map(code="EX-1")
    preview = preview_file(actor=keeper, data=build([make_row(system="EXAMPLE TERMS")]))
    assert preview.ok and preview.rows[0].action == "unchanged"


def test_a_file_whose_every_row_is_unchanged_is_refused_and_writes_no_event(
    keeper, make_row, add_map
):
    add_map(code="EX-1")
    add_map(local_code="CAT", code="EX-2")
    before = everything()
    data = build([make_row(), make_row(local_code="CAT", code="EX-2")])
    preview = preview_file(actor=keeper, data=data)
    assert preview.ok and preview.counts["created"] == 0 and preview.counts["unchanged"] == 2
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=preview.token)
    assert refused.value.messages == [importing.NOTHING_NEW]
    assert everything() == before
    assert not events("codemap.file_imported").exists()
    assert maps() == 2


def test_importing_the_same_file_again_is_refused_and_the_old_token_is_stale(keeper, make_row):
    data = build([make_row()])
    first = preview_file(actor=keeper, data=data)
    commit_file(actor=keeper, data=data, token=first.token)
    count, recorded = maps(), everything()
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=first.token)
    assert refused.value.messages == [importing.STALE]
    again = preview_file(actor=keeper, data=data)
    assert again.counts["unchanged"] == 1 and again.counts["created"] == 0
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=again.token)
    assert refused.value.messages == [importing.NOTHING_NEW]
    assert maps() == count and everything() == recorded
    assert events("codemap.file_imported").count() == 1


# The token -----------------------------------------------------------------------------------


@pytest.mark.parametrize("token", ["bad", "", "a:b:c", "x" * 500])
def test_a_token_that_is_not_one_is_refused_with_a_message(keeper, make_row, token):
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=build([make_row()]), token=token)
    assert refused.value.messages == [importing.STALE]
    assert maps() == 0 and everything() == 0


@pytest.mark.parametrize("token", [None, 5, b"x", ["a"]])
def test_a_token_of_the_wrong_type_is_refused_with_a_message(keeper, make_row, token):
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=build([make_row()]), token=token)
    assert refused.value.messages == [importing.STALE]


def test_a_token_with_a_changed_character_is_refused(keeper, make_row):
    data = build([make_row()])
    token = preview_file(actor=keeper, data=data).token
    changed = token[:-1] + ("A" if token[-1] != "A" else "B")
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=changed)
    assert refused.value.messages == [importing.STALE]
    assert maps() == 0


def test_a_token_signed_for_something_else_is_refused(keeper, make_row):
    data = build([make_row()])
    sha = hashlib.sha256(data).hexdigest()
    other_salt = signing.dumps({"sha256": sha, "state": "x"}, salt="another.salt")
    not_a_claim = signing.dumps("text", salt=importing.TOKEN_SALT)
    no_state = signing.dumps({"sha256": sha}, salt=importing.TOKEN_SALT)
    for token in (other_salt, not_a_claim, no_state):
        with pytest.raises(ValidationError) as refused:
            commit_file(actor=keeper, data=data, token=token)
        assert refused.value.messages == [importing.STALE]
    assert maps() == 0


def test_a_preview_that_is_too_old_is_refused(keeper, make_row, monkeypatch):
    data = build([make_row()])
    token = preview_file(actor=keeper, data=data).token
    monkeypatch.setattr(importing, "TOKEN_MAX_AGE", -1)
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=token)
    assert refused.value.messages == [importing.STALE]
    assert maps() == 0


def test_maps_changed_between_the_preview_and_the_commit_make_it_stale(
    keeper, make_row, add_map, day
):
    data = build([make_row()])
    preview = preview_file(actor=keeper, data=data)
    # Another keeper adds a map of the same key that the file's row now overlaps.
    add_map(code="EX-OTHER", valid_from=day - timedelta(days=100))
    before, recorded = maps(), everything()
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=preview.token)
    assert refused.value.messages == [importing.STALE]
    assert maps() == before and everything() == recorded
    assert not events("codemap.file_imported").exists()


def test_a_map_added_that_would_not_overlap_makes_it_stale_all_the_same(
    keeper, make_row, add_map, day
):
    data = build([make_row()])
    preview = preview_file(actor=keeper, data=data)
    add_map(
        code="EX-OLD",
        valid_from=day - timedelta(days=100),
        valid_to=day - timedelta(days=60),
    )
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=preview.token)
    assert refused.value.messages == [importing.STALE]
    assert maps() == 1


def test_a_map_of_a_key_the_file_names_corrected_after_the_preview_makes_it_stale(
    keeper, make_row, add_map
):
    existing = add_map(local_code="CAT", code="EX-9")
    data = build([make_row(), make_row(local_code="CAT", code="EX-9")])
    preview = preview_file(actor=keeper, data=data)
    assert preview.counts["unchanged"] == 1
    services.update_map(
        actor=keeper, map_id=existing.pk, expected_revision=1, reason="r", display="Cat"
    )
    with pytest.raises(ValidationError) as refused:
        commit_file(actor=keeper, data=data, token=preview.token)
    assert refused.value.messages == [importing.STALE]
    assert maps() == 1


def test_a_map_of_another_key_added_after_the_preview_does_not_make_it_stale(
    keeper, make_row, add_map
):
    data = build([make_row()])
    preview = preview_file(actor=keeper, data=data)
    add_map(local_code="OWL", code="EX-OWL")
    commit_file(actor=keeper, data=data, token=preview.token)
    assert maps() == 2


# Who may import ------------------------------------------------------------------------------


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_a_role_that_does_not_keep_maps_cannot_preview_or_import(keeper, make_user, make_row, role):
    actor = make_user("not-a-keeper", role)
    data = build([make_row()])
    token = preview_file(actor=keeper, data=data).token
    with pytest.raises(PermissionDenied):
        preview_file(actor=actor, data=data)
    with pytest.raises(PermissionDenied):
        commit_file(actor=actor, data=data, token=token)
    assert maps() == 0 and everything() == 0


def test_an_account_without_a_role_or_a_portal_account_cannot_import(keeper, make_user, make_row):
    from clients.models import Client

    clinic = Client.objects.create(name="Example Clinic", account_number="EXCLIN")
    data = build([make_row()])
    token = preview_file(actor=keeper, data=data).token
    for actor in (make_user("no-role"), make_user("portal", "supervisor", client=clinic)):
        with pytest.raises(PermissionDenied):
            preview_file(actor=actor, data=data)
        with pytest.raises(PermissionDenied):
            commit_file(actor=actor, data=data, token=token)
    assert maps() == 0


@pytest.mark.parametrize("role", KEEPERS)
def test_the_supervisor_and_the_admin_can_import(make_user, make_row, role):
    actor = make_user("keeper-of-maps", role)
    imported(actor, build([make_row()]))
    assert CodeMap.objects.get().created_by == actor


def test_the_role_is_asked_before_the_file_is_read(make_user, keeper):
    actor = make_user("tech", "technologist")
    with pytest.raises(PermissionDenied):
        preview_file(actor=actor, data="not bytes")  # type: ignore[arg-type]
    with pytest.raises(PermissionDenied):
        commit_file(actor=actor, data=b"", token="bad")


def test_a_file_that_is_not_bytes_is_a_type_error(keeper):
    for data in ("text", None, bytearray(b"x"), 5):
        with pytest.raises(TypeError):
            preview_file(actor=keeper, data=data)
        with pytest.raises(TypeError):
            commit_file(actor=keeper, data=data, token="x")


# A row that fails unexpectedly --------------------------------------------------------------


def test_an_unexpected_error_in_a_row_refuses_the_file_without_an_exception(
    keeper, make_row, monkeypatch
):
    real = services.create_map

    def broken(**values):
        if values["local_code"] == "CAT":
            raise RuntimeError("boom")
        return real(**values)

    monkeypatch.setattr(services, "create_map", broken)
    data = build([make_row(), make_row(local_code="CAT", code="EX-2")])
    preview = preview_file(actor=keeper, data=data)
    assert not preview.ok
    assert "unexpected error" in preview.rows[1].errors[0]
    assert "boom" not in preview.rows[1].errors[0]
    with pytest.raises(ValidationError):
        commit_file(actor=keeper, data=data, token=preview.token)
    assert maps() == 0


def test_a_database_refusal_in_a_row_is_a_message(keeper, make_row, monkeypatch):
    def refused(**values):
        raise DatabaseError("a secret detail")

    monkeypatch.setattr(services, "create_map", refused)
    preview = preview_file(actor=keeper, data=build([make_row()]))
    assert preview.rows[0].errors == [
        "The database refused this row. Check its values and try again."
    ]


def test_losing_the_role_is_not_turned_into_a_row_message(keeper, make_row, monkeypatch):
    def denied(**values):
        raise PermissionDenied("Your role does not permit this action.")

    monkeypatch.setattr(services, "create_map", denied)
    with pytest.raises(PermissionDenied):
        preview_file(actor=keeper, data=build([make_row()]))


# The payload between preview and import -----------------------------------------------------


def test_the_payload_round_trips(make_row):
    data = build([make_row(display="Café")]) + bytes(range(256))
    assert importing.decode_payload(importing.encode_payload(data)) == data
    assert importing.decode_payload(importing.encode_payload(b"")) == b""


@pytest.mark.parametrize(
    "garbage",
    [
        "!!!",
        "abc",  # wrong padding
        "ab cd",
        "é" * 10,
        "====",
        "\x00\x00",
        "a" * (importing.MAX_BYTES * 2),
        None,
        5,
        b"YWJj",
        ["YWJj"],
    ],
)
def test_a_payload_that_is_garbage_is_a_validation_error(garbage):
    with pytest.raises(ValidationError) as refused:
        importing.decode_payload(garbage)
    assert "could not be read again" in refused.value.messages[0]
