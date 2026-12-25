"""The payer's issued copies and this portal account's own history of downloads."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from unittest.mock import patch

import pytest
from django.db import DatabaseError, connection
from django.http import Http404
from django.test import modify_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.services import correct_accession
from accounts.models import User
from billing import portal_views
from billing.models import Invoice
from clients.models import ClientContact, ClientSite, PortalAccess, Responsibility
from core.models import AccessCapacity, AccessKind, AccessRecord

from .test_charges import _adjust
from .test_invoices import credit, issue

pytestmark = pytest.mark.django_db


def reader(make_user, payer, name="portal-reader", contact=None):
    account = make_user(name, client=payer)
    if contact is None:
        contact = ClientContact.objects.create(
            client=payer,
            name="Example accounts contact",
            email=account.email,
            responsibilities=[Responsibility.GENERAL, Responsibility.BILLING],
        )
    return PortalAccess.objects.create(
        user=account, client=payer, whole_organization=True, contact=contact
    )


@pytest.fixture
def grant(make_user, clinic):
    return reader(make_user, clinic)


@pytest.fixture
def issued(ready, clerk, clinic):
    invoice = issue(clerk, clinic)
    note = credit(clerk, invoice, {invoice.lines.get().pk: Decimal("1.05")})
    return invoice, note


def listing():
    return reverse("portal_billing:invoices")


def pdf(document):
    return reverse("portal_billing:pdf", args=[document.pk])


def files():
    return AccessRecord.objects.filter(
        object_type=Invoice._meta.label_lower,
        kind=AccessKind.FILE,
        capacity=AccessCapacity.CLIENT,
    )


def assert_new(client, *expected):
    home = client.get(reverse("portal:home"))
    assert home.status_code == 200
    assert home.context["new_invoices"] == len(expected)
    url = home.context["new_invoices_url"]
    assert url == f"{listing()}?show=new"
    assert f'href="{listing()}"' in home.content.decode()
    if expected:
        assert f'href="{url}"' in home.content.decode()
    else:
        assert b"No new invoices" in home.content
    result = client.get(url)
    assert result.status_code == 200
    page = result.context["page_obj"]
    assert page.paginator.count == len(expected)
    assert {row.pk for row in page} == {row.pk for row in expected}
    assert all(row.is_new for row in page)


def test_only_downloads_of_this_copy_by_this_portal_account_count(
    client, issued, grant, make_user, clerk
):
    invoice, note = issued
    second = reader(make_user, grant.client, "other-reader", contact=grant.contact)
    client.force_login(clerk)
    for row in issued:
        assert client.get(reverse("billing:invoice-pdf", args=[row.pk])).content == row.pdf
    # A page read, another file with the same ID and a staff-capacity read cannot clear New.
    for kind, model, capacity in [
        (AccessKind.RECORD, "billing.invoice", AccessCapacity.CLIENT),
        (AccessKind.FILE, "reports.reportversion", AccessCapacity.CLIENT),
        (AccessKind.FILE, "billing.invoice", AccessCapacity.LABORATORY),
    ]:
        AccessRecord.objects.create(
            account=grant.user,
            kind=kind,
            object_type=model,
            object_id=str(invoice.pk),
            capacity=capacity,
        )
    client.force_login(grant.user)
    assert_new(client, invoice, note)
    assert not files().exists()
    for _ in range(2):
        assert client.get(pdf(invoice)).content == invoice.pdf
        assert_new(client, note)
    assert files().filter(account=grant.user, object_id=str(invoice.pk)).count() == 2
    client.force_login(second.user)
    assert_new(client, invoice, note)
    assert client.get(pdf(note)).content == note.pdf
    assert_new(client, invoice)
    client.force_login(grant.user)
    assert_new(client, note)
    assert client.get(pdf(note)).content == note.pdf
    assert_new(client)
    rows = client.get(listing()).context["page_obj"]
    assert [row.pk for row in rows] == [note.pk, invoice.pk]
    assert all(not row.is_new for row in rows)


def test_old_documents_stay_new_until_this_reader_downloads_them(client, issued, grant):
    later = timezone.now() + timedelta(days=400)
    with patch("django.utils.timezone.now", return_value=later):
        client.force_login(grant.user)
        assert_new(client, *issued)


def test_issued_payer_controls_every_copy_after_a_change_to_the_accession(
    client, issued, grant, clerk, accession, cs, farm, make_user, laboratory, site
):
    invoice, note = issued
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Send future costs to the producer",
    )
    _adjust(clerk, accession, amount=Decimal("42.09"), description="Example handling")
    other = issue(clerk, farm)
    other_note = credit(clerk, other, {other.lines.get().pk: Decimal("8.30")})
    # The original submitter and new payer have distinct copies for this accession.
    grant.client.name = farm.name
    grant.client.save()
    laboratory.name = "Renamed laboratory"
    laboratory.save()
    grant.contact.sites.add(site)
    other_grant = reader(make_user, farm, "farm-reader")
    for current, own, foreign in (
        (grant, (invoice, note), (other, other_note)),
        (other_grant, (other, other_note), (invoice, note)),
    ):
        client.force_login(current.user)
        assert_new(client, *own)
        response = client.get(listing(), {"sort": "total", "payer": foreign[0].payer_id})
        assert [row.pk for row in response.context["page_obj"]] == [own[1].pk, own[0].pk]
        assert b'href="/billing/' not in response.content
        assert b'action="/billing/' not in response.content
        for row in foreign:
            assert row.code.encode() not in response.content
            assert pdf(row).encode() not in response.content
            searched = client.get(listing(), {"q": row.code, "show": "new"})
            assert searched.context["page_obj"].paginator.count == 0
            assert client.get(pdf(row)).status_code == 404
        assert client.get(reverse("portal_billing:pdf", args=[2**70])).status_code == 404
        assert not files().filter(account=current.user).exists()
        for doc in own:
            response = client.get(pdf(doc))
            assert response.status_code == 200
            assert response.content == doc.pdf
            assert sha256(response.content).hexdigest() == doc.pdf_sha256
            assert response["Content-Disposition"] == f'attachment; filename="{doc.code}.pdf"'
            assert response["Content-Type"] == "application/pdf"
            assert int(response["Content-Length"]) == doc.pdf_size
            assert {"no-store", "private"} <= set(response["Cache-Control"].split(", "))
            assert response["Cross-Origin-Resource-Policy"] == "same-origin"
            assert response["X-Content-Type-Options"] == "nosniff"
            assert "sandbox" in response["Content-Security-Policy"]
            assert files().get(account=current.user, object_id=str(doc.pk)).request_ref
        assert_new(client)


def test_list_filters_and_empty_states_never_fetch_file_content(
    client, issued, grant, farm, make_user
):
    invoice, note = issued
    client.force_login(grant.user)
    day = invoice.issued_on
    filters = {"issued_from": day, "issued_to": note.issued_on, "q": invoice.code.lower()}
    with CaptureQueriesContext(connection) as captured:
        response = client.get(listing(), filters)
    assert not any('"pdf"' in query["sql"] for query in captured)
    assert [row.pk for row in response.context["page_obj"]] == [note.pk, invoice.pk]
    assert invoice.code.encode() in response.content and b"USD -1.05" in response.content
    assert b"Duplicate handling" not in response.content
    only_note = client.get(listing(), filters | {"kind": "credit"})
    assert [row.pk for row in only_note.context["page_obj"]] == [note.pk]
    for invalid in (
        {"kind": "bogus"},
        {"show": "bogus"},
        {"q": "x" * 201},
        {"issued_from": day, "issued_to": day - timedelta(days=1)},
    ):
        refused = client.get(listing(), invalid)
        assert refused.context["filter_form"].errors
        assert not refused.context["page_obj"]
        assert b"These filters cannot be applied" in refused.content
    no_results = client.get(listing(), {"issued_to": day - timedelta(days=1)})
    assert b"No matching documents" in no_results.content
    client.force_login(reader(make_user, farm, "empty-reader").user)
    assert_new(client)
    assert b"No invoices yet" in client.get(listing()).content
    assert not files().exists()


@pytest.mark.parametrize(
    "change",
    [
        "unlink",
        "wrong-contact",
        "inactive-contact",
        "different-client",
        "lost-billing",
        "foreign-site",
        "site-only",
        "no-grant",
        "expired",
        "inactive-payer",
        "moved",
        "stale-grant",
        "inconsistent-grant",
    ],
)
def test_losing_access_after_listing_hides_the_menu_and_blocks_even_a_saved_link(
    client, grant, issued, change, site, other, vet
):
    client.force_login(grant.user)
    assert_new(client, *issued)
    pages = [
        reverse("portal:home"),
        reverse("portal_reports:accessions"),
        reverse("portal_reports:preferences"),
    ]
    link = f'href="{listing()}"'.encode()
    assert all(link in client.get(page).content for page in pages)
    contact = grant.contact
    if change == "unlink":
        grant.contact = None
        grant.save()
    elif change == "wrong-contact":
        # An identical address, name and job title are not a Billing responsibility.
        vet.name, vet.email, vet.role = contact.name, contact.email, "Billing"
        vet.save()
        grant.contact = vet
        grant.save()
    elif change == "inactive-contact":
        contact.is_active = False
        contact.save()
    elif change == "different-client":
        contact.client = other
        contact.save()
    elif change == "lost-billing":
        contact.responsibilities = [Responsibility.GENERAL]
        contact.save()
    elif change == "foreign-site":
        contact.sites.add(ClientSite.objects.create(client=other, name="Other office"))
    elif change in ("site-only", "inconsistent-grant"):
        grant.whole_organization = change == "inconsistent-grant"
        grant.save()
        grant.sites.add(site)
    elif change == "no-grant":
        grant.delete()
    elif change == "expired":
        grant.ends_at = timezone.now() - timedelta(days=2)
        grant.save()
    elif change == "inactive-payer":
        grant.client.is_active = False
        grant.client.save()
    elif change == "moved":
        User.objects.filter(pk=grant.user_id).update(client=other)
    else:
        assert change == "stale-grant"
        grant.client = other
        grant.save()
    for url in (listing(), listing() + "?show=new", *map(pdf, issued)):
        denied = client.get(url)
        assert denied.status_code == 404
        assert not denied.content.startswith(b"%PDF")
    for url in pages:
        page = client.get(url)
        assert page.status_code == 200
        assert link not in page.content and b'id="portal-invoices-heading"' not in page.content
        assert b'href="/portal/invoices/?show=new"' not in page.content
    assert not files().exists()


def test_only_active_portal_accounts_can_get_copies(client, issued, clerk, grant, rf):
    url = pdf(issued[0])
    for endpoint in (listing(), url):
        assert client.get(endpoint).status_code == 302
    client.force_login(clerk)
    for endpoint in (listing(), url):
        assert client.get(endpoint).status_code == 403
    client.force_login(grant.user)
    for endpoint in (listing(), url):
        assert client.post(endpoint).status_code == 405
        assert client.head(endpoint).status_code == 405
    assert client.get(reverse("billing:invoice-pdf", args=[issued[0].pk])).status_code == 403
    assert_new(client, *issued)
    # Authentication read a portal account that has since been deactivated.
    User.objects.filter(pk=grant.user_id).update(is_active=False)
    for view, args in [(portal_views.invoices, ()), (portal_views.pdf, (issued[0].pk,))]:
        request = rf.get(url)
        request.user = grant.user
        with pytest.raises(Http404):
            view(request, *args)
    assert not files().exists()


def test_failed_response_or_access_record_sends_no_copy_and_leaves_new(client, grant, issued):
    client.force_login(grant.user)
    client.raise_request_exception = False
    for endpoint in (
        "billing.portal_views.file_response",
        "core.access.AccessRecord.objects.bulk_create",
    ):
        with patch(endpoint, side_effect=DatabaseError("Synthetic failure")):
            failed = client.get(pdf(issued[0]))
            assert failed.status_code == 500
            assert not failed.content.startswith(b"%PDF")
            assert "Content-Disposition" not in failed
        assert not files().exists()
        assert_new(client, *issued)


@pytest.mark.django_db(transaction=True)
def test_one_reading_for_list_and_navigation_but_the_next_download_rechecks(
    client, grant, issued, monkeypatch
):
    client.force_login(grant.user)
    original = portal_views.list_response

    def revoke():
        try:
            ClientContact.objects.filter(pk=grant.contact_id).update(responsibilities=[])
        finally:
            connection.close()

    def while_rendering(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(revoke).result(timeout=10)
        return original(*args, **kwargs)

    monkeypatch.setattr(portal_views, "list_response", while_rendering)
    response = client.get(listing())
    assert response.context["page_obj"].paginator.count == 2
    assert f'href="{listing()}" aria-current="page"' in response.content.decode()
    assert client.get(pdf(issued[0])).status_code == 404
    assert not files().exists()


def test_earlier_portal_pages_work_without_billing(client, grant):
    client.force_login(grant.user)
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        with CaptureQueriesContext(connection) as captured:
            for url in (reverse("portal:home"), reverse("portal_reports:accessions")):
                page = client.get(url)
                assert page.status_code == 200
                assert b'href="/portal/invoices/"' not in page.content
                assert b'id="portal-invoices-heading"' not in page.content
        assert not any('"billing_invoice"' in query["sql"] for query in captured)


def test_one_file_read_and_bounded_queries_across_pages(client, grant, issued, clerk):
    invoice, note = issued
    line = invoice.lines.get()
    for _ in range(25):
        credit(clerk, invoice, {line.pk: Decimal("0.01")})
    client.force_login(grant.user)

    def reads(url, **params):
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, params)
        assert response.status_code == 200
        return response, [q["sql"] for q in queries if 'FROM "billing_invoice"' in q["sql"]]

    home, queries = reads(reverse("portal:home"))
    assert len(queries) == 1 and "COUNT(" in queries[0]
    assert home.context["new_invoices"] == 27
    seen = []
    for page, size in ((1, 25), (2, 2)):
        response, queries = reads(listing(), show="new", page=page)
        assert len(queries) == 2  # count and rows, including original numbers and download status
        assert not any('"pdf"' in query for query in queries)
        rows = response.context["page_obj"]
        assert rows.paginator.count == 27 and len(rows) == size
        seen.extend(row.pk for row in rows)
    assert len(set(seen)) == 27 and seen[-2:] == [note.pk, invoice.pk]

    downloaded, queries = reads(pdf(note))
    assert downloaded.content == note.pdf
    assert len(queries) == 1 and '"pdf"' in queries[0]
    assert all(field not in queries[0] for field in ('"reason"', '"payer_address"'))
    assert client.get(reverse("portal:home")).context["new_invoices"] == 26


def test_staff_see_invoice_access_beside_each_contact_control(client, grant, cs):
    client.force_login(cs)
    for route, args, field in (
        ("clients:contact-create", [grant.client_id], "responsibilities"),
        ("clients:contact-edit", [grant.client_id, grant.contact_id], "responsibilities"),
        ("clients:portal-access-edit", [grant.client_id, grant.user_id], "contact"),
    ):
        page = client.get(reverse(route, args=args))
        assert page.status_code == 200
        body = page.content.decode()
        hint_id = f"id_{field}_helptext"
        assert f'aria-describedby="{hint_id}"' in body
        text = body.split(f'id="{hint_id}">', 1)[1].split("</div>", 1)[0]
        assert "Billing" in text and "whole-organization access" in text
        assert "all invoices and credit notes" in text


def test_the_invoices_page_is_in_the_persons_language_with_documents_as_issued(
    client, issued, grant
):
    import re

    from django.utils import translation

    from billing.models import InvoiceKind
    from billing.portal_views import KIND_NAMES

    def translated(text, context=None):
        with translation.override("ar"):
            return translation.pgettext(context, text) if context else translation.gettext(text)

    invoice, note = issued
    client.force_login(grant.user)
    english = client.get(listing()).content.decode()
    assert f'Credit note for <span class="vr-id">{invoice.code}</span>' in english
    assert "of <strong>2</strong> documents" in english

    client.post(reverse("account-language"), {"language": "ar"})
    body = client.get(listing(), {"kind": "credit"}).content.decode()
    main = body[re.search(r'<main [^>]*id="main"', body).start() : body.index("</main>")]
    assert re.search(r'<main [^>]*lang="ar"', main)
    for text in (
        "Select a number to download the invoice or credit note issued to your organization.",
        "This account",
        "Download PDF",
        "Issued from",
        "All types",
    ):
        assert translated(text) in main, text
    kind, credit_note = translated("Type"), translated("Credit note", "billing document")
    chip = f'{kind}:</span> <span class="vr-id-text">{credit_note}</span>'
    assert chip in main
    shown = translated('Credit note for <span class="vr-id">%(code)s</span>')
    assert shown % {"code": invoice.code} in main
    new = re.escape(translated("New", "billing document"))
    icon = r"<svg[^>]*>(?:(?!</svg>).)*</svg>"
    assert re.search(rf'data-tone="info"[^>]*>\s*{icon}\s*{new}</span>', main, re.S)
    assert f"<strong>1</strong> {translated('documents', 'list noun')}" in main
    assert note.code in main and invoice.code not in main.replace(
        shown % {"code": invoice.code}, ""
    )

    refused = client.get(listing(), {"issued_from": "2026-02-01", "issued_to": "2026-01-01"})
    assert translated("End date must be on or after the start date.") in refused.content.decode()
    assert set(KIND_NAMES) == set(InvoiceKind)
    assert all(str(KIND_NAMES[kind]) == kind.label for kind in InvoiceKind)
