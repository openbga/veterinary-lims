"""The database's rules for released reports, tried in raw SQL (reports migration 0002): versions,
the orders they report and downloads are kept as written; numbers, codes, checksums, kinds and the
versions replaced agree with the accession when a version is written; every order is reported
once."""

import hashlib
import json

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accessions.order_models import OrderedTest
from reports.content import canonical, person
from reports.models import Download, ReportedOrder, ReportVersion
from reports.tests.conftest import finish, release

COLUMNS = (
    "accession_id",
    "number",
    "code",
    "kind",
    "released_at",
    "released_by_id",
    "content",
    "content_sha256",
    "release",
    "pdf",
    "pdf_sha256",
    "pdf_size",
    "orders_count",
)


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def row_of(version):
    """The columns of a version as stored, to write another from."""
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {', '.join(COLUMNS)} FROM reports_reportversion WHERE id = %s", [version.pk]
        )
        return dict(zip(COLUMNS, cursor.fetchone(), strict=True))


def next_row(version, **changes):
    """A valid next version after `version` (as raw SQL would write it), with `changes`."""
    row = row_of(version)
    number = row["number"] + 1
    code = row["code"].rsplit("-R", 1)[0] + f"-R{number}"
    release_details = json.loads(row["release"])
    replaces = release_details["replaces"] + [row["code"]]
    kinds = release_details["replaced_kinds"] + [row["kind"]]
    now = timezone.now()
    release_details.update(
        code=code,
        number=number,
        released_at=now.isoformat(),
        replaces=replaces,
        replaced_kinds=kinds,
    )
    pdf = b"%PDF-1.4 synthetic"
    row.update(
        number=number,
        code=code,
        released_at=now,
        release=canonical(release_details),
        pdf=pdf,
        pdf_sha256=sha(pdf),
        pdf_size=len(pdf),
    )
    row.update(changes)
    if "release" not in changes:
        details = json.loads(row["release"])
        details.update(code=row["code"], number=row["number"], kind=row["kind"])
        row["release"] = canonical(details)
    return row


def insert(row):
    with connection.cursor() as cursor:
        cursor.execute(
            f"INSERT INTO reports_reportversion ({', '.join(row)}) "
            f"VALUES ({', '.join(['%s'] * len(row))}) RETURNING id",
            list(row.values()),
        )
        return cursor.fetchone()[0]


def refused(sql_or_row, params=None, match=None):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        if isinstance(sql_or_row, dict):
            insert(sql_or_row)
        else:
            with connection.cursor() as cursor:
                cursor.execute(sql_or_row, params or [])
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


@pytest.fixture
def preliminary(accession, reviewed_order, second, releaser):
    """R1, preliminary: the panel reviewed, the titre pending."""
    return release(releaser, accession).version


def test_a_version_is_never_changed_or_deleted(preliminary):
    for sql in (
        "UPDATE reports_reportversion SET kind = 'final' WHERE id = %s",
        "UPDATE reports_reportversion SET pdf = '\\x255044462d'::bytea WHERE id = %s",
        "UPDATE reports_reportversion SET content = content WHERE id = %s",
        "DELETE FROM reports_reportversion WHERE id = %s",
    ):
        refused(sql, [preliminary.pk], match="kept as it was released")
    for sql in (
        "UPDATE reports_reportedorder SET state = 'pending' WHERE version_id = %s",
        "DELETE FROM reports_reportedorder WHERE version_id = %s",
    ):
        refused(sql, [preliminary.pk], match="kept as released")
    assert ReportVersion.objects.filter(pk=preliminary.pk, kind="preliminary").exists()
    assert ReportedOrder.objects.filter(version=preliminary).count() == 2


def test_a_download_is_never_changed_or_deleted(preliminary, releaser):
    download = Download.objects.create(
        version=preliminary, account=releaser, downloaded_at=timezone.now()
    )
    refused("UPDATE reports_download SET account_id = account_id WHERE id = %s", [download.pk])
    refused("DELETE FROM reports_download WHERE id = %s", [download.pk])
    assert Download.objects.filter(pk=download.pk).exists()


def test_numbers_and_codes_follow_the_accession(preliminary, accession):
    good = next_row(preliminary)
    gap = next_row(preliminary, number=3, code=f"{accession.number}-R3")
    refused(gap, match="without a gap")
    again = next_row(preliminary, number=1, code=f"{accession.number}-R1")
    refused(again)
    other_code = next_row(preliminary, code=f"{accession.number}-X2")
    refused(other_code, match="accession's number")
    assert good["code"] == f"{accession.number}-R2"


def test_the_kind_agrees_with_the_accessions_orders_and_specimens(
    preliminary, second, tech, releaser
):
    # The titre is pending: a final version is refused.
    refused(next_row(preliminary, kind="final"), match="final exactly when")
    finish(second, tech, releaser)
    # Every order reviewed now: a preliminary version is refused.
    refused(next_row(preliminary, kind="preliminary"), match="final exactly when")


def test_checksums_agree_with_what_they_sum(preliminary):
    refused(next_row(preliminary, pdf_sha256="0" * 64), match="PDF's SHA-256")
    refused(next_row(preliminary, pdf_size=3), match="PDF's SHA-256")
    not_pdf = b"plain text, not a PDF"
    refused(
        next_row(preliminary, pdf=not_pdf, pdf_sha256=sha(not_pdf), pdf_size=len(not_pdf)),
        match="PDF's SHA-256",
    )
    refused(next_row(preliminary, content_sha256="0" * 64), match="copy's SHA-256")
    text = "[1, 2]"
    refused(next_row(preliminary, content=text, content_sha256=sha(text)), match="JSON object")


def test_the_release_details_name_the_versions_replaced(preliminary):
    row = next_row(preliminary)
    details = json.loads(row["release"])
    for wrong in (
        {"replaced_kinds": ["final"]},
        {"replaced_kinds": []},
        {"replaces": []},
        {"replaces": [preliminary.code, preliminary.code]},
        {"number": "2"},
        {"kind": "final"},
        {"code": "something else"},
        {"released_at": "2020-01-01T00:00:00+00:00"},
    ):
        refused({**row, "release": canonical({**details, **wrong})}, match="release details")


def test_every_order_is_reported_once_when_the_version_commits(preliminary, accession):
    row = next_row(preliminary, orders_count=1)
    refused(row, match="every order of its accession")
    # Counted right but no order written: refused when the transaction commits.
    refused(next_row(preliminary), match="each once")


def test_an_order_is_reported_as_it_stands(preliminary, reviewed_order, second, make_user):
    row = next_row(preliminary)
    review_id = ReportedOrder.objects.get(version=preliminary, order=reviewed_order).review_id

    def attempt(rows, match):
        with pytest.raises(IntegrityError, match=match), transaction.atomic():
            version_id = insert(row)
            with connection.cursor() as cursor:
                for order_id, state, review in rows:
                    cursor.execute(
                        "INSERT INTO reports_reportedorder (version_id, order_id, state, "
                        "review_id) VALUES (%s, %s, %s, %s)",
                        [version_id, order_id, state, review],
                    )
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    attempt([(reviewed_order.pk, "pending", None)], "as it stands")
    attempt([(second.pk, "reviewed", review_id)], "as it stands")
    attempt([(second.pk, "cancelled", None)], "as it stands")
    attempt(
        [(reviewed_order.pk, "reviewed", review_id), (second.pk, "pending", None)]
        + [(reviewed_order.pk, "reviewed", review_id)],
        "once",
    )
    # Written right, it is kept.
    with transaction.atomic():
        version_id = insert(row)
        with connection.cursor() as cursor:
            for order_id, state, review in (
                (reviewed_order.pk, "reviewed", review_id),
                (second.pk, "pending", None),
            ):
                cursor.execute(
                    "INSERT INTO reports_reportedorder (version_id, order_id, state, review_id) "
                    "VALUES (%s, %s, %s, %s)",
                    [version_id, order_id, state, review],
                )
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert ReportVersion.objects.filter(pk=version_id, number=2).exists()


def test_an_order_of_another_accession_is_not_reported(
    preliminary, receive, rex2, add, tech, panel, reviewed_order
):
    from accessions.tests.order_fixtures import place

    other = receive(animals=[rex2])
    specimen = add(accession_id=other.pk, subject=other.subjects.get().pk, decision="accepted")
    foreign = place(tech, specimen, panel)[0]
    row = next_row(preliminary, orders_count=2)
    with pytest.raises(IntegrityError, match="its own accession"), transaction.atomic():
        version_id = insert(row)
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO reports_reportedorder (version_id, order_id, state) "
                "VALUES (%s, %s, 'pending')",
                [version_id, foreign.pk],
            )
    assert OrderedTest.objects.filter(pk=foreign.pk).exists()


def test_by_design_the_database_does_not_hold_the_workflow(preliminary, accession, cs):
    """Rule 16: whether a cancelled accession takes a version, and who releases, are the
    service's rules. A raw write that keeps every database rule is accepted."""
    # The service refuses cancelling an accession with a released version; a raw write may.
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE accessions_accession SET status = 'cancelled', cancel_reason = 'Test', "
            "cancelled_at = now(), cancelled_by_id = %s, revision = revision + 1 WHERE id = %s",
            [cs.pk, accession.pk],
        )
    row = next_row(preliminary, released_by_id=cs.pk)
    details = json.loads(row["release"])
    details["released_by"] = person(cs)  # the name the database holds to the account (Q2)
    row["release"] = canonical(details)
    reported = list(
        ReportedOrder.objects.filter(version=preliminary).values_list(
            "order_id", "state", "review_id"
        )
    )
    with transaction.atomic():
        version_id = insert(row)
        with connection.cursor() as cursor:
            for order_id, state, review in reported:
                cursor.execute(
                    "INSERT INTO reports_reportedorder (version_id, order_id, state, review_id) "
                    "VALUES (%s, %s, %s, %s)",
                    [version_id, order_id, state, review],
                )
    assert ReportVersion.objects.filter(pk=version_id).exists()
