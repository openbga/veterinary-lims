"""The import page: upload, the preview (refused rows first, with their reasons), the commit with
its hidden payload and signed token, and the blank template. Rule 9 (no malformed input is a 500)
for the file, the payload and the token; rule 7 for a refused commit; rule 24 is not in play (the
import never marks a map as a demonstration).

Synthetic data only. Each test states what it tries.
"""

import base64
import csv
import html
import io
from datetime import date, timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from core.models import AuditEvent
from terminology import importing
from terminology.models import CodeMap
from terminology.tests.pages import (
    IMPORT,
    LIST,
    TEMPLATE,
    content,
    detail,
    field_value,
    state,
    text,
)

pytestmark = pytest.mark.django_db
STALE_WORDS = "changed since the preview, or the preview is too old"
UNREADABLE = "The file could not be read again. Choose it and preview it again."


@pytest.fixture(autouse=True)
def signed_in(client, keeper):
    client.force_login(keeper)


def seen(response):
    return html.unescape(content(response))


def good_row(day, **over):
    row = {
        "kind": "species",
        "local_code": "DOG",
        "system": "Example terms",
        "code": "EX-0001",
        "display": "Dog (example)",
        "release": "2026.1",
        "valid_from": (day - timedelta(days=30)).isoformat(),
        "valid_to": "",
        "note": "",
    }
    return row | over


def csv_bytes(rows, header=importing.NAMES, bom=True):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=header, lineterminator="\r\n")
    writer.writeheader()
    writer.writerows(rows)
    return (("﻿" if bom else "") + out.getvalue()).encode("utf-8")


def upload(client, data, name="maps.csv", step="preview"):
    file = SimpleUploadedFile(name, data, content_type="text/csv")
    return client.post(IMPORT, {"step": step, "file": file})


def commit(client, preview, **over):
    data = {
        "step": "commit",
        "payload": field_value(preview, "payload"),
        "token": field_value(preview, "token"),
    }
    return client.post(IMPORT, data | over)


def two_rows(day):
    return [
        good_row(day),
        good_row(day, local_code="CAT", code="EX-0002", display="Cat (example)"),
    ]


# --- The page, the template ----------------------------------------------------------------------


def test_the_import_page_shows_the_columns_and_links_the_template(client):
    response = client.get(IMPORT)
    assert response.status_code == 200
    body = seen(response)
    for column in importing.COLUMNS:
        assert column.name in body
    assert f'href="{TEMPLATE}"' in text(response)
    assert "Download a blank file" in body
    assert "At most 1024 KiB and 2000 rows" in body
    assert 'enctype="multipart/form-data"' in text(response)
    assert "Import maps" not in body  # nothing to import before a file is read


def test_the_template_is_a_csv_with_a_byte_order_mark_and_the_header_row(client):
    response = client.get(TEMPLATE)
    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "attachment" in response["Content-Disposition"]
    assert response["Content-Disposition"].endswith('.csv"')
    body = response.content
    assert body.startswith(b"\xef\xbb\xbf")
    assert body[3:].decode("utf-8") == ",".join(importing.NAMES) + "\r\n"
    # Read back, the blank file has a header and no rows.
    preview = upload(client, body)
    assert preview.status_code == 200
    assert "The file has a header but no rows." in seen(preview)


# --- Upload and preview --------------------------------------------------------------------------


def test_the_preview_lists_the_rows_and_writes_nothing(client, day):
    before = state()
    response = upload(client, csv_bytes(two_rows(day)))
    assert response.status_code == 200 and state() == before and not CodeMap.objects.exists()
    body = seen(response)
    assert "2 maps will be added" in body and "Nothing is saved until you import" in body
    assert body.count("Will be added") == 2
    for part in ("DOG", "CAT", "EX-0001", "EX-0002", "Example terms"):
        assert part in body
    assert response.context["preview"].sha256 in body
    assert "Import maps" in body  # the commit button
    assert field_value(response, "payload") and field_value(response, "token")
    assert 'name="step" value="commit"' in text(response)


def test_refused_rows_come_first_with_their_line_and_reasons(client, day):
    rows = [
        good_row(day),
        good_row(day, kind="nonsense", local_code="CAT", code="EX-2"),
        good_row(day, local_code="BIRD", code="EX-3", valid_from="31-12-2026"),
        good_row(day, local_code="cow", code="EX-4"),
    ]
    response = upload(client, csv_bytes(rows))
    body = seen(response)
    assert response.status_code == 200
    assert "2 of 4 rows cannot be imported, so nothing will be" in body
    assert "Import maps" not in body  # nothing to commit while any row is refused
    assert "'nonsense' is not one of" in body
    assert "valid_from: '31-12-2026' is not a date written as YYYY-MM-DD." in body
    refused_lines = [row.line for row in response.context["preview"].ordered_rows]
    assert refused_lines == [3, 4, 2, 5]  # refused first, then the rest in file order
    assert body.index("'nonsense'") < body.index("EX-0001")
    assert not CodeMap.objects.exists()


def test_the_first_rows_of_the_table_are_the_refused_ones(client, day):
    rows = [good_row(day, local_code=f"OK{n}", code=f"OK-{n}") for n in range(3)]
    rows.append(good_row(day, kind="nonsense", local_code="BAD", code="BAD-1"))
    response = upload(client, csv_bytes(rows))
    body = seen(response)
    assert body.index("BAD-1") < body.index("OK-0") < body.index("OK-1") < body.index("OK-2")
    assert body.index("Refused") < body.index("Will be added")


def test_an_overlap_is_a_reason_on_its_row(client, day, add_map):
    add_map(display="Existing")
    response = upload(client, csv_bytes([good_row(day, code="EX-9")]))
    body = seen(response)
    assert "already has a map in Example terms in use on some of these days" in body
    assert "Refused" in body and "Import maps" not in body


def test_rows_already_mapped_are_left_as_they_are(client, day, add_map):
    add_map(display="Dog (example)", system_release="2026.1")
    only = upload(client, csv_bytes([good_row(day)]))
    body = seen(only)
    assert "Already mapped" in body and "Nothing new" in body
    assert "Import maps" not in body
    mixed = upload(client, csv_bytes([good_row(day), good_row(day, local_code="CAT", code="EX-2")]))
    body = seen(mixed)
    assert "1 map will be added; 1 row already in the code maps will be left as they are" in body
    assert "Import maps" in body


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00", "not UTF-8 text"),
        (b"\xff\xfe\x00\x00\xff\xff\xfe\xfd binary", "not UTF-8 text"),
        (bytes(range(128, 256)) * 20, "not UTF-8 text"),
        (b"kind,local_code\x00,system\r\n", "NUL characters"),
        (b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n", "not UTF-8 text"),
        (b"just some words\r\nand a second line\r\n", "unknown column(s)"),
        (b"\xef\xbb\xbf", "The file is empty"),
        (b"kind,local_code\r\nspecies,DOG\r\n", "missing column(s)"),
        (b"kind,kind,local_code,system,code,valid_from\r\n", "named twice"),
        (b'kind,"local_code\r\nspecies,DOG\r\n', "header row could not be read as CSV"),
        (
            csv_bytes([good_row(date(2026, 1, 1))])[:-2] + b'\r\nspecies,"DOG,x\r\n',
            "not well-formed CSV",
        ),
    ],
)
def test_a_file_that_is_not_a_csv_is_a_message_never_a_500(client, data, message):
    client.raise_request_exception = False
    before = state()
    response = upload(client, data)
    assert response.status_code == 200, data[:20]
    body = seen(response)
    assert "File refused" in body and message in body
    assert "Import maps" not in body and state() == before


def test_a_utf_16_file_with_a_byte_order_mark_is_read(client, day):
    data = csv_bytes(two_rows(day), bom=False).decode("utf-8").encode("utf-16")
    response = upload(client, data)
    assert "2 maps will be added" in seen(response)


def test_a_file_over_one_mebibyte_is_a_field_error(client, day):
    big = csv_bytes([good_row(day)]) + b"#" * importing.MAX_BYTES
    response = upload(client, big)
    assert response.status_code == 200
    assert "file" in response.context["form"].errors
    assert "The file is larger than 1024 KiB. Split it." in seen(response)
    assert "Import maps" not in seen(response)
    assert not CodeMap.objects.exists() and not AuditEvent.objects.exists()


def test_a_file_of_exactly_the_limit_is_read(client, day):
    head = csv_bytes([good_row(day)])
    data = head + b"\n" * (importing.MAX_BYTES - len(head))  # blank lines are skipped
    assert len(data) == importing.MAX_BYTES
    response = upload(client, data)
    assert response.status_code == 200 and "file" not in response.context["form"].errors
    assert "1 map will be added" in seen(response)


def test_an_empty_upload_is_a_field_error(client):
    response = upload(client, b"")
    assert response.status_code == 200 and "file" in response.context["form"].errors


def test_no_file_chosen_is_a_field_error(client):
    response = client.post(IMPORT, {"step": "preview"})
    assert response.status_code == 200 and "file" in response.context["form"].errors
    assert "This field is required." in seen(response)


def test_more_than_the_row_limit_is_a_message(client, day):
    rows = [good_row(day, local_code=f"R{n}", code=f"C-{n}") for n in range(importing.MAX_ROWS + 1)]
    response = upload(client, csv_bytes(rows))
    assert response.status_code == 200
    assert f"More than {importing.MAX_ROWS} rows. Split the file." in seen(response)
    assert not CodeMap.objects.exists()


def test_cells_that_look_like_formulas_or_markup_are_shown_as_text(client, day):
    hostile = '=HYPERLINK("http://example.invalid","click")'
    rows = [
        good_row(day, system="+cmd|' /C calc'!A0", code=hostile),
        good_row(day, local_code="CAT", system="@SUM(A1)", code="-2+3"),
        good_row(day, local_code="COW", system="<img src=x onerror=alert(1)>", code="<b>x</b>"),
        good_row(day, kind="=1+1", local_code="BAD", code="=2+2"),
    ]
    response = upload(client, csv_bytes(rows))
    raw = text(response)
    assert "<img src=x" not in raw and "<b>x</b>" not in raw
    assert "&lt;img src=x onerror=alert(1)&gt;" in raw
    assert "&lt;b&gt;x&lt;/b&gt;" in raw
    body = seen(response)
    for cell in (hostile, "+cmd|' /C calc'!A0", "@SUM(A1)", "-2+3", "=2+2", "=1+1"):
        assert cell in body, cell
    # Every one of them sits in a table cell as text, none as a link or a form.
    assert 'href="=' not in raw and 'href="@' not in raw and 'href="+' not in raw


def test_formula_cells_are_stored_as_the_text_they_are(client, day):
    rows = [good_row(day, code='=HYPERLINK("http://example.invalid")', display="@x", note="+1")]
    preview = upload(client, csv_bytes(rows))
    assert commit(client, preview).status_code == 302
    code_map = CodeMap.objects.get()
    assert code_map.code == '=HYPERLINK("http://example.invalid")'
    assert (code_map.display, code_map.note) == ("@x", "+1")
    page = client.get(detail(code_map))
    assert html.unescape('=HYPERLINK("http://example.invalid")') in seen(page)


# --- Commit --------------------------------------------------------------------------------------


def test_the_commit_imports_every_row_and_says_how_many(client, day, keeper):
    preview = upload(client, csv_bytes(two_rows(day)))
    response = commit(client, preview)
    assert response.status_code == 302 and response["Location"] == LIST
    assert CodeMap.objects.count() == 2
    page = client.get(LIST)
    assert "2 code maps imported." in seen(page)
    assert set(CodeMap.objects.values_list("local_code", flat=True)) == {"DOG", "CAT"}
    assert not CodeMap.objects.filter(is_demo=True).exists()
    created = AuditEvent.objects.filter(action="codemap.created")
    assert created.count() == 2 and {e.actor for e in created} == {keeper}
    assert all(e.reason.startswith("Imported from a CSV file, SHA-256 ") for e in created)
    summary = AuditEvent.objects.get(action="codemap.file_imported")
    assert summary.after["created"] == 2 and summary.after["file_sha256"]


def test_the_message_counts_one_map_and_the_rows_already_mapped(client, day, add_map):
    add_map(display="Dog (example)", system_release="2026.1")
    preview = upload(client, csv_bytes([good_row(day), good_row(day, local_code="CAT", code="B")]))
    commit(client, preview)
    assert "1 code map imported. 1 row(s) were already mapped." in seen(client.get(LIST))
    assert CodeMap.objects.count() == 2


def test_a_second_submit_of_the_same_commit_writes_nothing_more(client, day):
    preview = upload(client, csv_bytes(two_rows(day)))
    data = {
        "step": "commit",
        "payload": field_value(preview, "payload"),
        "token": field_value(preview, "token"),
    }
    assert client.post(IMPORT, data).status_code == 302
    before = state()
    again = client.post(IMPORT, data)
    assert again.status_code == 200 and state() == before
    assert STALE_WORDS in seen(again)


def test_a_commit_after_the_maps_changed_is_refused_and_previewed_again(client, day, add_map):
    preview = upload(client, csv_bytes(two_rows(day)))
    add_map(code="OLD-1", valid_from=day - timedelta(days=100), valid_to=day - timedelta(days=50))
    before = state()
    response = commit(client, preview)
    assert response.status_code == 200 and state() == before
    body = seen(response)
    assert STALE_WORDS in body
    assert "2 maps will be added" in body  # the new preview, with a fresh token
    assert field_value(response, "token") != field_value(preview, "token")
    # The new one imports.
    assert commit(client, response).status_code == 302
    assert CodeMap.objects.count() == 3


def test_a_tampered_payload_is_a_message_and_nothing_is_written(client, day):
    preview = upload(client, csv_bytes(two_rows(day)))
    other = csv_bytes([good_row(day, local_code="COW", code="EX-EVIL")])
    before = state()
    response = commit(client, preview, payload=base64.b64encode(other).decode())
    assert response.status_code == 200 and state() == before
    assert STALE_WORDS in seen(response)
    assert "Will be added" in seen(response)  # the file as it stands is previewed again
    assert not CodeMap.objects.exists()


@pytest.mark.parametrize(
    "token",
    ["", "x", "not.a.token", "a" * 2001, "a:b:c", "\x00", "ZGF0YQ:1abc:def"],
)
def test_a_tampered_token_is_a_message_and_nothing_is_written(client, day, token):
    client.raise_request_exception = False
    preview = upload(client, csv_bytes(two_rows(day)))
    before = state()
    response = commit(client, preview, token=token)
    assert response.status_code == 200, token
    assert state() == before
    body = seen(response)
    assert STALE_WORDS in body or UNREADABLE in body


def test_a_token_with_one_character_changed_is_refused(client, day):
    preview = upload(client, csv_bytes(two_rows(day)))
    token = field_value(preview, "token")
    flipped = token[:-1] + ("A" if token[-1] != "A" else "B")
    before = state()
    response = commit(client, preview, token=flipped)
    assert response.status_code == 200 and state() == before
    assert STALE_WORDS in seen(response)


def test_the_token_of_another_file_is_refused(client, day):
    first = upload(client, csv_bytes(two_rows(day)))
    second = upload(client, csv_bytes([good_row(day, local_code="COW", code="EX-5")]))
    before = state()
    response = commit(client, second, token=field_value(first, "token"))
    assert response.status_code == 200 and state() == before
    assert STALE_WORDS in seen(response)


@pytest.mark.parametrize(
    "payload",
    ["", "!!!not base64!!!", "AAA", "ünïcode", "a" * 2_000_000, "====", "QQ=\nQQ"],
)
def test_a_payload_that_is_not_a_file_is_a_message_never_a_500(client, day, payload):
    client.raise_request_exception = False
    preview = upload(client, csv_bytes(two_rows(day)))
    before = state()
    response = commit(client, preview, payload=payload)
    assert response.status_code == 200, payload[:20]
    assert state() == before
    body = seen(response)
    assert UNREADABLE in body or STALE_WORDS in body or "File refused" in body


def test_a_commit_without_its_fields_is_a_message(client):
    response = client.post(IMPORT, {"step": "commit"})
    assert response.status_code == 200
    assert UNREADABLE in seen(response) and not CodeMap.objects.exists()


def test_a_commit_of_a_file_with_a_refused_row_imports_nothing(client, day):
    good = upload(client, csv_bytes(two_rows(day)))
    # The same signed claim is no use for a file whose rows are refused.
    bad = csv_bytes([good_row(day), good_row(day, kind="nonsense", local_code="CAT")])
    response = commit(client, good, payload=base64.b64encode(bad).decode())
    assert response.status_code == 200 and not CodeMap.objects.exists()


def test_an_unknown_step_is_taken_as_a_preview(client, day):
    response = upload(client, csv_bytes(two_rows(day)), step="surprise")
    assert response.status_code == 200 and "2 maps will be added" in seen(response)
    assert not CodeMap.objects.exists()


def test_a_deadlock_while_importing_answers_with_the_stale_form_message(client, day, monkeypatch):
    from django.db import OperationalError

    class Cause(Exception):
        sqlstate = "40P01"

    error = OperationalError("deadlock detected")
    error.__cause__ = Cause()

    def refuse(**_):
        raise error

    preview = upload(client, csv_bytes(two_rows(day)))
    monkeypatch.setattr("terminology.importing.commit_file", refuse)
    response = commit(client, preview)
    assert response.status_code == 200 and not CodeMap.objects.exists()
    body = seen(response)
    assert "Another change was saved at the same moment" in body
    assert "2 maps will be added" in body  # the file is previewed again, nothing typed is lost
