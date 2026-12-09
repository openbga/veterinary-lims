"""The author round on the review of candidate 13a29d7: the proofs the coordinator's rulings ask
for beyond the reviewer's own files (test_review_*.py).

- Q2: a 2,000-row import holds at most services.KEY_BUCKETS advisory locks of the map keys, and a
  database error during an import is a message on both steps, never a 500 (rule 9).
- F1: a row's width and a cell's length are bounded; a message lists a few names, then "and N
  more".
- Q4: a record whose only maps were withdrawn before use is "Never mapped".
- Q5: the system suggestions read one row per system, not every map.

Synthetic data only: invented codes in an invented system.
"""

import csv
import io
from datetime import timedelta
from unittest import mock

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError, connection
from django.db.models.functions import Lower
from django.test.utils import CaptureQueriesContext

from terminology import importing, selectors, services
from terminology.models import CodeMap
from terminology.tests.test_import_views import commit, csv_bytes, good_row, upload

pytestmark = pytest.mark.django_db
SYSTEM = "Example terms"


def file_of(rows, header=importing.NAMES):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def key_locks_held():
    """(advisory locks of the map keys' namespace, every advisory lock) this backend holds."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FILTER (WHERE classid = %s AND objsubid = 2), count(*) "
            "FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted",
            [services.KEY_LOCK],
        )
        return cursor.fetchone()


# --- Q2: the number of advisory locks is bounded ------------------------------------------------


def test_a_full_size_import_holds_no_more_than_the_buckets_advisory_locks(keeper, day):
    start = (day - timedelta(days=30)).isoformat()
    rows = [
        ["species", f"S{number:04d}", SYSTEM, f"EX-{number:04d}", "", "", start, "", ""]
        for number in range(importing.MAX_ROWS)
    ]
    data = file_of(rows)
    preview = importing.preview_file(actor=keeper, data=data)
    assert preview.ok and preview.counts["created"] == importing.MAX_ROWS
    # The preview rolled back to its savepoint; transaction-level advisory locks stay until the
    # test's transaction ends, so the count below is of both steps together.
    importing.commit_file(actor=keeper, data=data, token=preview.token)
    assert CodeMap.objects.count() == importing.MAX_ROWS
    keys, every = key_locks_held()
    assert 0 < keys <= services.KEY_BUCKETS == 16
    # The acting account's own lock may be one more; nothing grows with the file.
    assert every <= services.KEY_BUCKETS + 2, every


def test_the_service_and_the_trigger_lock_the_same_bucket(keeper, day):
    """A raw insert takes, in the trigger, the bucket the service computes for its key: one lock
    of the namespace, the same one."""
    key = ("species", "DOG", "Example Terms")
    expression = services.KEY_SQL.format(kind="%s", code="%s", system="%s")
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {expression}", list(key))
        bucket = cursor.fetchone()[0]
    assert 0 <= bucket < services.KEY_BUCKETS
    services.create_map(
        actor=keeper,
        local_kind="species",
        local_code="DOG",
        system="Example terms",
        code="EX-1",
        valid_from=day,
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT array_agg(objid::int) FROM pg_locks WHERE locktype = 'advisory' "
            "AND pid = pg_backend_pid() AND classid = %s AND objsubid = 2",
            [services.KEY_LOCK],
        )
        assert cursor.fetchone()[0] == [bucket]


def failing_hold(keys):
    raise OperationalError("out of shared memory")


def test_a_database_error_in_the_preview_is_a_message(keeper, day):
    data = csv_bytes([good_row(day)])
    with mock.patch.object(services, "hold_keys", failing_hold):
        preview = importing.preview_file(actor=keeper, data=data)
    assert preview.file_errors == [importing.DATABASE_FAILED]
    assert not preview.token and not preview.rows
    assert not CodeMap.objects.exists()


def test_a_database_error_in_the_import_is_a_message_and_writes_nothing(keeper, day):
    data = csv_bytes([good_row(day)])
    preview = importing.preview_file(actor=keeper, data=data)
    with (
        mock.patch.object(services, "hold_keys", failing_hold),
        pytest.raises(ValidationError) as refused,
    ):
        importing.commit_file(actor=keeper, data=data, token=preview.token)
    assert refused.value.messages == [importing.DATABASE_FAILED]
    assert not CodeMap.objects.exists()


def test_a_database_error_on_either_step_of_the_page_is_not_a_500(client, keeper, day):
    client.force_login(keeper)
    data = csv_bytes([good_row(day)])
    with mock.patch.object(services, "hold_keys", failing_hold):
        response = upload(client, data)
    assert response.status_code == 200
    assert importing.DATABASE_FAILED in response.content.decode()
    preview = upload(client, data)
    with mock.patch.object(services, "hold_keys", failing_hold):
        response = commit(client, preview)
    assert response.status_code == 200
    assert importing.DATABASE_FAILED in response.content.decode()
    assert not CodeMap.objects.exists()


# --- F1: the width of a row and the length of a cell ---------------------------------------------


def test_a_header_wider_than_the_limit_is_refused_before_its_names_are_read():
    header = [*importing.NAMES, *(f"extra{n}" for n in range(importing.MAX_COLUMNS))]
    preview = importing.parse(file_of([], header))
    assert preview.file_errors == [
        f"Line 1: the header has {len(header)} cells; a code map file has at most "
        f"{importing.MAX_COLUMNS}."
    ]


def test_a_header_cell_longer_than_the_limit_is_refused():
    header = [*importing.NAMES[:-1], "n" * (importing.MAX_CELL + 1)]
    preview = importing.parse(file_of([], header))
    assert len(preview.file_errors) == 1
    assert f"a cell has at most {importing.MAX_CELL}" in preview.file_errors[0]


def test_unknown_columns_are_listed_a_few_then_counted():
    header = [*importing.NAMES, *(f"colour{n}" for n in range(8))]
    preview = importing.parse(file_of([], header))
    assert preview.file_errors == [
        "Line 1: unknown column(s) colour0, colour1, colour2, colour3, colour4 and 3 more. "
        f"Allowed: {', '.join(importing.NAMES)}."
    ]


def test_a_row_too_wide_or_with_a_cell_too_long_is_a_refused_row(day):
    start = (day - timedelta(days=30)).isoformat()
    good = ["species", "DOG", SYSTEM, "EX-1", "", "", start, "", ""]
    wide = good + [""] * importing.MAX_COLUMNS
    long_note = good[:-1] + ["n" * (importing.MAX_CELL + 1)]
    preview = importing.parse(file_of([wide, long_note]))
    assert [row.errors for row in preview.rows] == [
        [f"The row has {len(wide)} cells; a code map file has at most {importing.MAX_COLUMNS}."],
        [
            f"The row has a cell of {importing.MAX_CELL + 1} characters; a cell has at most "
            f"{importing.MAX_CELL}."
        ],
    ]


# --- Q4, Q5 ------------------------------------------------------------------------------------


def withdraw(keeper, code_map):
    services.update_map(
        actor=keeper,
        map_id=code_map.pk,
        expected_revision=code_map.revision,
        reason="Withdrawn before it applied",
        valid_to=code_map.valid_from,
    )


def test_a_record_whose_only_maps_were_withdrawn_is_never_mapped(keeper, add_map, day):
    from animals.models import Species

    Species.objects.create(code="DOG", common_name="Dog")
    Species.objects.create(code="CAT", common_name="Cat")
    withdraw(keeper, add_map(local_code="DOG", valid_from=day + timedelta(days=3)))
    ended = add_map(local_code="CAT", valid_from=day - timedelta(days=30))
    services.update_map(
        actor=keeper,
        map_id=ended.pk,
        expected_revision=ended.revision,
        reason="Ended",
        valid_to=day + timedelta(days=2),
    )
    listed = {
        item.record.local_code: item.why
        for item in selectors.unmapped("species", system=SYSTEM, day=day + timedelta(days=5))
    }
    assert listed == {"DOG": "never", "CAT": "ended"}


def test_the_system_suggestions_read_one_row_per_system(keeper, add_map, day):
    for number in range(6):
        add_map(local_code=f"S{number}", system="Example terms", code=f"EX-{number}")
    add_map(local_code="S9", system="EXAMPLE TERMS")
    add_map(local_code="S9", system="Other terms (example)")
    with CaptureQueriesContext(connection) as queries:
        systems = selectors.systems_in_use()
    assert systems == ["Example terms", "Other terms (example)"]
    assert len(queries) == 1 and "DISTINCT ON" in queries[0]["sql"]
    assert CodeMap.objects.annotate(key=Lower("system")).values("key").distinct().count() == 2


def test_a_deadlock_in_the_preview_is_the_stale_form_message(client, keeper, day, monkeypatch):
    """Contention is not turned into the database message: the page says another change was
    saved at the same moment, on the preview as on the import."""

    class Cause(Exception):
        sqlstate = "40P01"

    def deadlocked(keys):
        error = OperationalError("deadlock detected")
        error.__cause__ = Cause()
        raise error

    client.force_login(keeper)
    monkeypatch.setattr(services, "hold_keys", deadlocked)
    response = upload(client, csv_bytes([good_row(day)]))
    assert response.status_code == 200
    assert "Another change was saved at the same moment" in response.content.decode()
    assert not CodeMap.objects.exists()
