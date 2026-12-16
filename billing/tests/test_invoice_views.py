"""Authorization, claims, private downloads, validation and session recovery."""

from datetime import timedelta
from decimal import Decimal as D
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.services import correct_accession
from accessions.tests.test_order_views import hidden
from accessions.tests.test_verify_order_recovery import sign_back_in, submit_after_inactivity
from accounts import kept
from billing.invoices import preview_invoice
from billing.models import Invoice
from billing.selectors import INVOICES, ready_charges
from clients.models import Client
from core.models import AccessKind, AccessRecord
from reports.tests.conftest import pdf_text

from .test_charges import _adjust
from .test_invoices import credit, issue, selection
from .test_views import path

pytestmark = pytest.mark.django_db


def preview_url(clinic):
    day = laboratory_today()
    return path("invoice-preview", clinic.pk, day, day)


def files():
    return AccessRecord.objects.filter(kind=AccessKind.FILE, object_type="billing.invoice")


def test_all_reads_and_posts_require_billing_and_files_are_private(
    ready, clerk, clinic, client, make_user, tech, sup, releaser, cs
):
    doc = issue(clerk, clinic)
    note = credit(clerk, doc, {doc.lines.first().pk: D("0.85")})
    new, preview, entry = path("new-invoice"), preview_url(clinic), path("credit", doc.pk)
    pages = [
        reverse("lookup", args=["billing-payers"]),
        path("invoices"),
        new,
        preview,
        entry,
        path("invoice", doc.pk),
        path("invoice", note.pk),
    ]
    downloads = [path("invoice-pdf", row.pk) for row in (doc, note)]
    portal = make_user("invoice-portal", "billing", client=clinic)
    owner = make_user("owner", is_staff=True, is_superuser=True)
    for user in (portal, owner, tech, sup, releaser, cs):
        client.force_login(user)
        for url in pages + downloads:
            response = client.get(url)
            assert response.status_code == 403 and b"INV-000001" not in response.content
            assert (
                b"19.23" not in response.content and b"Duplicate handling" not in response.content
            )
        for url in (new, preview, entry):
            assert client.post(url, {}).status_code == 403
    assert not files().exists()
    for user in (clerk, make_user("billing-admin", "admin")):
        client.force_login(user)
        for url in pages:
            assert client.get(url).status_code == 200
        for target, url in zip((doc, note), downloads, strict=True):
            assert client.head(url).status_code == 200
            response = client.get(url)
            assert response.status_code == 200 and response.content == target.pdf
            assert response["Content-Type"] == "application/pdf"
            assert response["Content-Disposition"] == f'attachment; filename="{target.code}.pdf"'
            assert set(response["Cache-Control"].split(", ")) == {
                "private",
                "no-store",
                "max-age=0",
                "no-cache",
                "must-revalidate",
            }
            assert "sandbox" in response["Content-Security-Policy"]
            assert response["X-Content-Type-Options"] == "nosniff"
            assert response["Cross-Origin-Resource-Policy"] == "same-origin"
            assert files().filter(account=user, object_id=str(target.pk)).count() == 1
            assert client.post(url, {}).status_code == 405
        assert client.get(path("invoice-pdf", 99999999)).status_code == 404
        assert client.get(path("credit", note.pk)).status_code == 404
        assert client.post(path("credit", note.pk), {}).status_code == 404
        assert client.get(path("invoice", 2**70)).status_code == 404
    assert files().count() == 4


def test_payer_namesakes_stay_distinct_in_search_selection_and_issued_history(
    ready, clerk, client, clinic
):
    client.force_login(clerk)
    clinic.account_number = ""
    clinic.save()
    closed = Client.objects.create(name=clinic.name, is_active=False)
    active = Client.objects.create(name=clinic.name, account_number="SYN-64")
    url = reverse("lookup", args=["billing-payers"])
    options = client.get(url, {"q": clinic.name}).json()["results"]
    expected = [
        {"value": str(clinic.pk), "text": f"{clinic.name} · Client ID {clinic.pk}"},
        {"value": str(closed.pk), "text": f"{clinic.name} · Client ID {closed.pk} · Inactive"},
        {"value": str(active.pk), "text": f"{clinic.name} · Account SYN-64"},
    ]
    assert options == expected
    assert client.get(url, {"q": "SYN-64"}).json()["results"] == expected[2:]
    assert expected[0] in client.get(url, {"q": str(clinic.pk)}).json()["results"]
    new = path("new-invoice")
    assert url in client.get(new).content.decode()
    for option in expected:
        selected = {"payer": option["value"]}
        assert option["text"] in client.get(new, selected).content.decode()
        assert option["text"] in client.post(new, selected).content.decode()
    preview = preview_url(clinic)
    original = client.get(preview).content.decode()
    assert expected[0]["text"] in original and expected[1]["text"] not in original
    clinic.account_number = "SYN-99"
    clinic.save()
    assert b"changed" in client.post(preview, {"shown": hidden(original, "shown")}).content
    assert not Invoice.objects.exists()
    clinic.account_number = ""
    clinic.save()
    doc = issue(clerk, clinic)
    note = credit(clerk, doc, {doc.lines.get().pk: D("0.60")})
    clinic.account_number = "SYN-100"
    clinic.save()
    for row in (doc, note):
        page = client.get(path("invoice", row.pk)).content.decode()
        assert "Client ID" in page and "SYN-100" not in page
        printed = " ".join(pdf_text(row.pdf))
        assert clinic.name in printed and "Client ID" not in printed and "Account " not in printed
    for page in (path("invoices"), path("credit", doc.pk)):
        assert f"Client ID {clinic.pk}" in client.get(page).content.decode()


def test_new_invoice_validation_preview_issue_and_linked_history(
    ready, clerk, client, clinic, farm, accession
):
    client.force_login(clerk)
    day = laboratory_today()
    url = path("new-invoice")
    data = {"payer": clinic.pk, "ready_from": str(day), "ready_to": str(day)}
    for bad in (
        {"ready_to": str(day - timedelta(days=1))},
        {"ready_to": str(day + timedelta(days=1))},
        {"payer": str(2**70)},
        {"payer": [clinic.pk, farm.pk]},
    ):
        response = client.post(url, data | bad)
        assert response.status_code == 200 and response.context["form"].errors
        assert str(day) in response.content.decode()
    assert client.post(url, data).url == preview_url(clinic)
    preview = preview_url(clinic)
    assert client.get(path("invoice-preview", clinic.pk, "bad", day)).status_code == 404
    assert (
        client.get(path("invoice-preview", clinic.pk, day, day - timedelta(days=1))).status_code
        == 404
    )
    assert client.get(path("invoice-preview", 2**70, day, day)).status_code == 404
    tomorrow = day + timedelta(days=1)
    assert client.get(path("invoice-preview", clinic.pk, day, tomorrow)).status_code == 404
    body = client.get(preview).content.decode()
    token = hidden(body, "shown")
    assert token and "19.23" in body
    for post in ({}, {"shown": [token, token]}, {"shown": token, "charge": ready.pk}):
        response = client.post(preview, post)
        assert response.status_code == 200 and response.context["form"].errors
    _adjust(clerk, accession, description="New delivery", amount=D("1.75"))
    stale = client.post(preview, {"shown": token})
    assert b"Refresh preview" in stale.content and b"changed" in stale.content
    assert not Invoice.objects.exists()
    fresh = hidden(client.get(preview).content.decode(), "shown")
    with patch("billing.invoice_pdf.render", side_effect=ValueError("Synthetic failure")):
        refused = client.post(preview, {"shown": fresh})
    assert b"PDF could not" in refused.content and not Invoice.objects.exists()
    response = client.post(preview, {"shown": fresh})
    doc = Invoice.objects.get()
    assert response.url == path("invoice", doc.pk) and doc.total == D("20.98")
    assert b"No unissued charges" in client.get(preview).content
    assert not ready_charges(clerk).exists()
    for url in (path("charges"), path("accession", accession.pk)):
        html = client.get(url).content
        assert response.url.encode() in html and doc.code.encode() in html
    assert client.get(path("charges"), {"state": "issued"}).context["page_obj"].paginator.count == 2
    assert client.get(path("charges"), {"state": "ready"}).context["page_obj"].paginator.count == 0


@pytest.mark.parametrize("account", ["SYN-3", ""])
def test_accession_total_spans_payers_and_issued_lines_identify_the_original_account(
    ready, clerk, client, clinic, farm, cs, accession, account
):
    clinic.account_number = account
    clinic.save()
    doc = issue(clerk, clinic)
    credit(clerk, doc, {doc.lines.get().pk: D("0.05")})
    clinic.name = "Renamed clinic"
    clinic.account_number = "SYN-4"
    clinic.save()
    accession.refresh_from_db()
    changed = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Use the farm account for further work",
    )
    extra = _adjust(clerk, changed, amount=D("0.57"), description="Extra transport")
    client.force_login(clerk)
    page = client.get(path("accession", accession.pk)).content.decode()
    current = page.split("<dt>Current bill to</dt>")[1].split("</dd>")[0]
    assert farm.name in current and farm.account_number in current
    assert "<dt>Accession total</dt><dd>USD 19.80</dd>" in page
    assert "covers all payers" in page and "<dt>Priced total</dt>" not in page
    billed = page.split(f'<tr id="charge-{ready.pk}">')[1].split("</tr>")[0]
    reference = f"Account {account}" if account else f"Client ID {clinic.pk}"
    assert f"Billed to {doc.payer_name} · {reference}" in billed
    assert doc.code in billed and farm.name not in billed and clinic.name not in billed
    unissued = page.split(f'<tr id="charge-{extra.pk}">')[1].split("</tr>")[0]
    assert "Billed to" not in unissued and "Ready to invoice" in unissued


def test_list_filters_use_issued_fields_and_the_pages_do_not_fetch_pdf(
    clerk, ready, client, clinic
):
    clinic.account_number = "SYN-300"
    clinic.save()
    doc = issue(clerk, clinic)
    note = credit(clerk, doc, {doc.lines.get().pk: D("0.70")})
    clinic.name = "Changed payer"
    clinic.account_number = "SYN-301"
    clinic.save()
    day = doc.issued_on
    client.force_login(clerk)
    for params, expected in (
        ({"kind": "credit"}, [note]),
        ({"kind": "invoice"}, [doc]),
        ({"q": "SYN-300"}, [note, doc]),
        ({"q": doc.code}, [doc]),
        ({"q": "SYN-301"}, []),
        ({"issued_from": str(day), "issued_to": str(day)}, [note, doc]),
        ({"issued_to": str(day - timedelta(days=1))}, []),
    ):
        response = client.get(path("invoices"), params)
        assert list(response.context["page_obj"]) == expected
        assert set(INVOICES.filtered(clerk, params)) == set(expected)
    invalid = client.get(
        path("invoices"), {"issued_from": str(day + timedelta(days=1)), "issued_to": str(day)}
    )
    assert invalid.context["filter_form"].errors and not list(invalid.context["page_obj"])
    for url in (
        path("invoices"),
        path("invoice", doc.pk),
        path("invoice", note.pk),
        path("credit", doc.pk),
    ):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url)
        assert response.status_code == 200 and b"Changed payer" not in response.content
        assert not any('."pdf"' in row["sql"] for row in queries)


def test_manual_credit_and_zero_are_never_offered_for_post_issue_credit(
    ready, clerk, client, clinic, accession
):
    _adjust(clerk, accession, kind="credit", amount=D("0.75"), description="Pickup allowance")
    _adjust(clerk, accession, amount=D("0"), description="No additional fee")
    doc = issue(clerk, clinic)
    line, allowance, zero = doc.lines.all()
    url = path("credit", doc.pk)
    client.force_login(clerk)
    page = client.get(url).content.decode()
    assert f"line_{zero.pk}" not in page and f"line_{allowance.pk}" not in page
    key = f"line_{line.pk}"
    data = {"shown": hidden(page, "shown"), key: "1.00", "reason": "Credit for delivery"}
    for changed in (
        {key: ["1.01", "2.01"]},
        {key: ""},
        {key: "19.00"},
        {"reason": " "},
        {f"line_{zero.pk}": "1.00"},
        {f"line_{allowance.pk}": "1.00"},
    ):
        response = client.post(url, data | changed)
        assert response.status_code == 200 and response.context["form"].errors
        assert not doc.credits.exists()
    assert client.post(url, data).status_code == 302
    assert doc.credits.get().lines.get().original_id == line.pk


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize("interruptions", [1, 2])
def test_credit_recovery_after_expiry_keeps_the_original_claim_and_text(
    client, ready, clerk, clinic, changed, interruptions
):
    doc = issue(clerk, clinic)
    line = doc.lines.get()
    client.force_login(clerk)
    url = path("credit", doc.pk)
    body = client.get(url).content.decode()
    data = {key: hidden(body, key) for key in ("shown", kept.FIELD)}
    data.update({f"line_{line.pk}": "5.75", "reason": "Duplicate shipping charge"})
    for attempt in range(interruptions):
        login = submit_after_inactivity(client, clerk, url, data)
        if changed and attempt == 0:
            credit(clerk, doc, {line.pk: D("0.05")})
        restored = sign_back_in(client, clerk, login, url)
        body = restored.content.decode()
        assert "is back in the form" in body and "5.75" in body and data["reason"] in body
        assert hidden(body, "shown") == data["shown"]
        data[kept.FIELD] = hidden(body, kept.FIELD)
    submitted = client.post(url, data)
    if changed:
        assert submitted.status_code == 200 and b"changed" in submitted.content
        assert b"5.75" in submitted.content and doc.credits.get().total == D("-0.05")
    else:
        assert submitted.status_code == 302 and doc.credits.get().total == D("-5.75")


@pytest.mark.django_db(transaction=True)
def test_repeated_recovery_cannot_replace_an_unverified_credit_claim(client, ready, clerk, clinic):
    doc = issue(clerk, clinic)
    client.force_login(clerk)
    url = path("credit", doc.pk)
    body = client.get(url).content.decode()
    data = {
        "shown": "unverified",
        f"line_{doc.lines.get().pk}": "3.15",
        "reason": "Duplicate shipping charge",
    }
    for _ in range(2):
        data[kept.FIELD] = hidden(body, kept.FIELD)
        login = submit_after_inactivity(client, clerk, url, data)
        restored = sign_back_in(client, clerk, login, url)
        body = restored.content.decode()
        assert "3.15" in body and data["reason"] in body
        data["shown"] = restored.context["form"].initial["shown"]
        assert not data["shown"]
    data[kept.FIELD] = hidden(body, kept.FIELD)
    refused = client.post(url, data)
    assert refused.context["form"].errors and not doc.credits.exists()


@pytest.mark.django_db(transaction=True)
def test_payer_and_period_return_after_session_limit_without_issuing(clerk, clinic, client, ready):
    client.force_login(clerk)
    url = path("new-invoice")
    day = laboratory_today()
    body = client.get(url).content.decode()
    fields = {
        kept.FIELD: hidden(body, kept.FIELD),
        "payer": str(clinic.pk),
        "ready_from": str(day - timedelta(days=12)),
        "ready_to": str(day),
    }
    login = submit_after_inactivity(client, clerk, url, fields)
    restored = sign_back_in(client, clerk, login, url)
    assert restored.status_code == 200
    body = restored.content.decode()
    assert "is back in the form" in body
    assert fields["ready_from"] in body and clinic.name in body
    assert not Invoice.objects.exists()


def test_inactive_payer_remains_selectable_and_is_explicitly_flagged(ready, clerk, clinic, client):
    clinic.is_active = False
    clinic.save()
    client.force_login(clerk)
    assert b"Inactive organization" in client.get(preview_url(clinic)).content
    with patch("billing.invoice_pdf.render", return_value=b"not a PDF"):
        response = client.post(
            preview_url(clinic), {"shown": preview_invoice(**selection(clerk, clinic)).shown}
        )
    assert b"PDF could not" in response.content
    assert not Invoice.objects.exists()


def test_large_invoice_uses_numbered_credits_with_full_original_line_validation(
    ready, clerk, clinic, client, accession
):
    for i in range(kept.MAX_FIELDS - 1):
        _adjust(clerk, accession, description=f"Transport {i + 1}", amount=D("1.29"))
    doc = issue(clerk, clinic)
    assert doc.line_count == 200
    printed = pdf_text(doc.pdf)
    assert len(printed) > 2
    for number, page in enumerate(printed, 1):
        assert f"Page {number}" in page and doc.code in page
    assert "Transport 199" in " ".join(printed)
    assert "End of invoice" in printed[-1]
    url = path("credit", doc.pk)
    client.force_login(clerk)
    body = client.get(url).content.decode()
    assert "Credit amounts" in body and "Transport 199" in body
    data = {"reason": "Corrected morning transport", "shown": hidden(body, "shown")}
    for text in (
        "199 = 0.02\n199 = 0.01",
        "0 = 0.01",
        "10 = 0.123",
        "1 = 0.05\n200 = 2.00",
        "no line",
        "3 = -1",
    ):
        response = client.post(url, data | {"amounts": text})
        assert response.status_code == 200 and response.context["form"].errors
        assert not doc.credits.exists()
    saved = client.post(url, data | {"amounts": "200 = 0.02\n1 = 0.31"})
    assert saved.status_code == 302
    note = doc.credits.get()
    assert note.total == D("-0.33")
    assert list(note.lines.values_list("original__position", flat=True)) == [1, 200]
