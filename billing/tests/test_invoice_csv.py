"""Accounting exports use the frozen issue period and attach an audit trail to the answer."""

import csv
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_today
from accessions.tests.test_order_concurrency import in_thread
from billing import invoice_csv
from billing.models import Item
from core import access
from core.models import AccessKind, AccessRecord, AuditEvent

from .test_charges import _adjust
from .test_invoices import credit, issue

pytestmark = pytest.mark.django_db
AUDIT = "billing.accounting_csv_downloaded"
CSV_COLUMNS = (
    "document_number,document_type,issue_date,payer_id,payer_name,payer_account_code,"
    "currency,original_invoice_number,line_position,original_line_position,charge_id,"
    "accession_number,charge_date,ready_date,charge_type,description,line_amount"
)


def dates(start, end=None):
    return {"issued_from": start.isoformat(), "issued_to": (end or start).isoformat()}


def parsed(response):
    assert response.status_code == 200
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    content = response.content.decode("utf-8-sig")
    assert content.splitlines()[0] == CSV_COLUMNS
    return list(csv.DictReader(io.StringIO(content, newline="")))


def downloads():
    return AccessRecord.objects.filter(kind=AccessKind.FILE, object_type="billing.invoice")


def test_exports_one_numbered_row_per_issued_line_and_audits_the_private_download(
    client, ready, clerk, accession, clinic
):
    clinic.name = '  =1+2, "Example practice"'
    clinic.account_number = "\tCO-007"
    clinic.save()
    service = _adjust(
        clerk, accession, description='＠Synthetic, "delivery"', amount=Decimal("9999999999.99")
    )
    _adjust(
        clerk,
        accession,
        description="Transport allowance",
        amount=Decimal("0.01"),
        kind=Item.CREDIT,
    )
    _adjust(clerk, accession, description="No charge", amount=Decimal("0.00"))
    doc = issue(clerk, clinic)
    clinic.name = "Renamed practice"
    clinic.account_number = "REPLACEMENT"
    clinic.save()
    note = credit(clerk, doc, {doc.lines.get(charge=service).pk: Decimal("9999999999.98")})
    _adjust(clerk, accession, description="Still waiting to be issued", amount=Decimal("0.75"))
    client.force_login(clerk)
    url = reverse("billing:invoice-csv")
    period = dates(doc.issued_on, note.issued_on)
    head = client.head(url, period)
    assert head.status_code == 200 and head.content == b""
    assert "attachment" in head["Content-Disposition"]
    assert not (downloads().exists() or AuditEvent.objects.filter(action=AUDIT).exists())
    # CSV reads no document bytes and no mutable client, accession or charge fields.
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, period)
    period_sql = [q["sql"] for q in queries if 'FROM "billing_invoiceline"' in q["sql"]]
    assert len(period_sql) == 1
    assert not any(
        table in period_sql[0]
        for table in (
            '."pdf"',
            'JOIN "clients_client"',
            'JOIN "accessions_accession"',
            'JOIN "billing_charge"',
        )
    )
    assert response["Content-Disposition"] == (
        f'attachment; filename="accounting-{doc.issued_on}-to-{note.issued_on}.csv"'
    )
    assert response["Content-Length"] == str(len(response.content))
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in response.content
    assert "private" in response["Cache-Control"] and "no-store" in response["Cache-Control"]
    assert response["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in response["Content-Security-Policy"]
    assert response["Cross-Origin-Resource-Policy"] == "same-origin"

    rows = parsed(response)
    assert [
        (r["document_number"], r["document_type"], r["line_position"], r["line_amount"])
        for r in rows
    ] == [
        (doc.code, "invoice", "1", "19.23"),
        (doc.code, "invoice", "2", "9999999999.99"),
        (doc.code, "invoice", "3", "-0.01"),
        (doc.code, "invoice", "4", "0.00"),
        (note.code, "credit", "1", "-9999999999.98"),
    ]
    assert all(
        r["payer_id"] == str(clinic.pk)
        and r["payer_name"] == '\'  =1+2, "Example practice"'
        and r["payer_account_code"] == "'\tCO-007"
        and r["accession_number"] == accession.number
        and r["currency"] == "USD"
        for r in rows
    )
    assert rows[0]["charge_id"] == str(ready.pk)
    assert rows[0]["issue_date"] == doc.issued_on.isoformat()
    assert rows[0]["charge_date"] == doc.lines.first().charged_on.isoformat()
    assert rows[0]["ready_date"] == doc.lines.first().ready_on.isoformat()
    assert rows[2]["charge_type"] == Item.CREDIT
    assert all(not (r["original_invoice_number"] or r["original_line_position"]) for r in rows[:-1])
    assert rows[-1]["charge_id"] == rows[1]["charge_id"] == str(service.pk)
    assert rows[-1]["original_invoice_number"] == doc.code
    assert rows[-1]["original_line_position"] == rows[1]["line_position"] == "2"
    assert rows[-1]["description"] == rows[1]["description"] == '\'＠Synthetic, "delivery"'

    event = AuditEvent.objects.get(action=AUDIT, actor=clerk)
    assert event.after == {**period, "documents": 2, "lines": 5}
    assert event.request_ref == response["X-Request-ID"]
    assert set(downloads().values_list("account_id", "request_ref", "object_id")) == {
        (clerk.pk, event.request_ref, str(document.pk)) for document in (doc, note)
    }
    with timezone.override(ZoneInfo("Asia/Tokyo")):
        assert client.get(url, period).content == response.content


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("=1+2", "'=1+2"),
        (" +2", "' +2"),
        ("　-1", "'　-1"),
        ("＠example", "'＠example"),
        ("  \nExample", "'  \nExample"),
        ("\rExample", "'\rExample"),
        (" \u200eExample", "' \u200eExample"),
        ('Example, "quoted"\nName', 'Example, "quoted"\nName'),
        ("000123", "000123"),
        (Decimal("-0.10"), Decimal("-0.10")),
    ],
)
def test_spreadsheet_cells(value, expected):
    assert invoice_csv._spreadsheet_cell(value) == expected


def test_inclusive_issue_days_across_dst_use_dates_frozen_at_issue(
    client, ready, clerk, clinic, accession, settings
):
    settings.TIME_ZONE = "America/New_York"
    start, end = date(2030, 3, 10), date(2030, 3, 11)
    with patch(
        "django.utils.timezone.now", return_value=datetime(2030, 3, 10, 4, 59, 59, tzinfo=UTC)
    ):
        before = issue(clerk, clinic, ready_from=laboratory_today() - timedelta(days=4000))
    with patch("django.utils.timezone.now", return_value=datetime(2030, 3, 10, 5, tzinfo=UTC)):
        _adjust(clerk, accession, description="First issue day", amount=Decimal("1.15"))
        first = issue(clerk, clinic)
    with patch(
        "django.utils.timezone.now", return_value=datetime(2030, 3, 12, 3, 59, 59, tzinfo=UTC)
    ):
        last = credit(clerk, before, {before.lines.get().pk: Decimal("0.01")})
    with patch("django.utils.timezone.now", return_value=datetime(2030, 3, 12, 4, tzinfo=UTC)):
        _adjust(clerk, accession, description="Next issue day", amount=Decimal("1.34"))
        after = issue(clerk, clinic)
    assert [before.issued_on, first.issued_on, last.issued_on, after.issued_on] == [
        start - timedelta(days=1),
        start,
        end,
        end + timedelta(days=1),
    ]
    settings.TIME_ZONE = "Asia/Tokyo"
    client.force_login(clerk)
    url = reverse("billing:invoice-csv")
    for period, documents in (
        (dates(start), [first]),
        (dates(end), [last]),
        (dates(start, end), [first, last]),
    ):
        assert [row["document_number"] for row in parsed(client.get(url, period))] == [
            document.code for document in documents
        ]


def test_period_validation_empty_download_and_head(client, clerk):
    client.force_login(clerk)
    form_url = reverse("billing:invoice-export")
    csv_url = reverse("billing:invoice-csv")
    today = laboratory_today()
    period = dates(today)

    page = client.get(form_url)
    assert page.context["form"].initial == {
        "issued_from": today.replace(day=1),
        "issued_to": today,
    }
    assert not page.context.get("download_url")
    for invalid in (
        {"issued_from": str(today)},
        {"issued_from": "invalid", "issued_to": str(today)},
        dates(today, today - timedelta(days=1)),
        {**period, "issued_to": [str(today), str(today)]},
    ):
        response = client.get(form_url, invalid)
        assert response.status_code == 200 and response.context["form"].errors
        assert not response.context.get("download_url")
        assert client.get(csv_url, invalid).status_code == 400

    preview = client.get(form_url, period)
    assert b"No issued documents" in preview.content and b"Download CSV" in preview.content
    edit = client.get(preview.context["change_url"])
    assert edit.context["form"]["issued_from"].value() == str(today)
    assert not edit.context.get("checked_period")
    assert client.head(csv_url, period).status_code == 200
    assert client.post(csv_url, period).status_code == 405
    assert not AuditEvent.objects.filter(action=AUDIT).exists() and not downloads().exists()

    response = client.get(preview.context["download_url"])
    assert not parsed(response)
    assert response.content.decode("utf-8-sig") == CSV_COLUMNS + "\r\n"
    assert AuditEvent.objects.get(action=AUDIT).after == {**period, "documents": 0, "lines": 0}
    assert not downloads().exists()


def test_every_request_rechecks_billing_access_including_after_preview(
    client, clerk, clinic, make_user
):
    period = dates(laboratory_today())
    form_url = reverse("billing:invoice-export")
    csv_url = reverse("billing:invoice-csv")
    for url in (form_url, csv_url):
        assert client.get(url, period).status_code == 302
    for user in (
        make_user("accounting-portal", "billing", client=clinic),
        make_user("accounting-client-services", "client_services"),
        make_user("accounting-owner", is_staff=True, is_superuser=True),
    ):
        client.force_login(user)
        for url in (form_url, csv_url):
            assert client.get(url, period).status_code == 403
        assert client.head(form_url, period).status_code == 405
        assert client.head(csv_url, period).status_code == 403
        assert b"Export accounting CSV" not in client.get(reverse("billing:invoices")).content

    client.force_login(clerk)
    preview = client.get(form_url, period)
    assert preview.status_code == 200
    clerk.groups.clear()
    assert client.get(preview.context["download_url"]).status_code == 403
    assert not AuditEvent.objects.filter(action=AUDIT).exists()

    admin = make_user("accounting-admin", "admin")
    client.force_login(admin)
    assert client.get(form_url, period).status_code == 200
    assert client.get(csv_url, period).status_code == 200
    assert AuditEvent.objects.get(action=AUDIT).actor_id == admin.pk


@pytest.mark.django_db(transaction=True)
def test_export_has_one_committed_snapshot_when_a_document_issues_mid_read(
    client, ready, clerk, clinic, accession, monkeypatch
):
    original = issue(clerk, clinic)
    _adjust(clerk, accession, description="First new charge", amount=Decimal("0.17"))
    _adjust(clerk, accession, description="Second new charge", amount=Decimal("0.22"))
    client.force_login(clerk)
    csv_url = reverse("billing:invoice-csv")
    period = dates(original.issued_on, laboratory_today())
    real_export = invoice_csv.export
    with ThreadPoolExecutor(max_workers=1) as pool:

        def issue_after_the_request_establishes_its_snapshot(*args):
            nonlocal new
            with connection.cursor() as cursor:
                cursor.execute("SHOW transaction_isolation")
                assert cursor.fetchone() == ("repeatable read",)
            new = in_thread(pool, partial(issue, clerk, clinic)).result(timeout=15)
            return real_export(*args)

        new = None
        monkeypatch.setattr(invoice_csv, "export", issue_after_the_request_establishes_its_snapshot)
        response = client.get(csv_url, period)
    monkeypatch.setattr(invoice_csv, "export", real_export)
    assert [row["document_number"] for row in parsed(response)] == [original.code]
    assert AuditEvent.objects.get(action=AUDIT, request_ref=response["X-Request-ID"]).after == {
        **period,
        "documents": 1,
        "lines": 1,
    }
    mixed = client.get(csv_url, period)
    assert [row["document_number"] for row in parsed(mixed)] == [original.code, new.code, new.code]
    assert downloads().filter(object_id=str(new.pk)).count() == 1


def test_failed_audit_prevents_the_csv_response(client, clerk, monkeypatch):
    client.force_login(clerk)

    def fail(*args):
        raise RuntimeError("Synthetic audit failure")

    monkeypatch.setattr(access, "write", fail)
    client.raise_request_exception = False
    response = client.get(reverse("billing:invoice-csv"), dates(laboratory_today()))
    assert response.status_code == 500 and "Content-Disposition" not in response
