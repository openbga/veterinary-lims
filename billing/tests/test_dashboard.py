"""The Billing counts describe the exact authorized rows behind them."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date, laboratory_today
from accessions.services import correct_accession
from accessions.specimen_models import RejectionReason
from billing.models import InvoiceKind, Item
from clients.models import ClientContact, Responsibility
from reports.tests.conftest import release

from .conftest import price
from .test_charges import _adjust
from .test_invoices import credit, issue

pytestmark = pytest.mark.django_db


def _dashboard(client):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    assert response.context["dashboard"].key == "billing"
    figures = {item["key"]: item for item in response.context["figures"]}
    assert all(not figure["failed"] for figure in figures.values())
    return figures


def _listed(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return list(response.context["page_obj"].object_list)


def test_ready_uses_live_billing_contacts_distinct_payers_and_signed_amounts(
    client, clerk, ready, accession, clinic, farm, cs, settings
):
    settings.TIME_ZONE = "America/New_York"
    with timezone.override(ZoneInfo("Asia/Tokyo")):
        contact = ClientContact.objects.create(
            client=clinic,
            name="Synthetic Contact",
            email="billing@example.invalid",
            responsibilities=[Responsibility.ORDERING],
        )
        inactive_contact = ClientContact.objects.create(
            client=clinic,
            name="Departed Clerk",
            email="departed@example.invalid",
            responsibilities=[Responsibility.BILLING],
            is_active=False,
        )
        other = _adjust(clerk, accession, description="Container", amount=D("0.11"))
        allowance = _adjust(
            clerk, accession, description="Allowance", amount=D("0.01"), kind=Item.CREDIT
        )
        client.force_login(clerk)
        figures = _dashboard(client)
        summary = figures["billing.ready"]["data"]
        risk = figures["billing.ready_without_contact"]
        assert (summary["count"], summary["payers"], summary["total"], summary["currency"]) == (
            3,
            1,
            D("19.33"),
            "USD",
        )
        assert summary["oldest"] == laboratory_date(ready.ready_at)
        assert {line.pk for line in _listed(client, summary["charges_url"])} == {
            ready.pk,
            other.pk,
            allowance.pk,
        }
        assert _listed(client, summary["payers_url"]) == [clinic]
        assert len(_listed(client, risk["url"])) == risk["count"] == 3

        contact.responsibilities = [Responsibility.ORDERING, Responsibility.BILLING]
        contact.save(update_fields=["responsibilities"])
        assert _dashboard(client)["billing.ready_without_contact"]["count"] == 0

        clinic.is_active = False
        clinic.name = "Example Clinic, former name changed"
        clinic.save(update_fields=["is_active", "name"])
        risk = _dashboard(client)["billing.ready_without_contact"]
        assert risk["count"] == 3
        assert {line.bill_to_name for line in _listed(client, risk["url"])} == {clinic.name}
        assert "Departed Clerk" not in client.get(risk["url"]).content.decode()
        inactive_contact.refresh_from_db()
        assert not inactive_contact.is_active

        accession.refresh_from_db()
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            bill_to=farm.pk,
            reason="Confirmed current payer",
        )
        figures = _dashboard(client)
        assert _listed(client, figures["billing.ready"]["data"]["payers_url"]) == [farm]
        assert {line.bill_to_name for line in _listed(client, risk["url"])} == {farm.name}


def test_billing_filters_do_not_reveal_charges_to_other_roles(client, cs, farm, clerk, ready):
    client.force_login(clerk)
    figures = _dashboard(client)
    protected = (
        (figures["billing.ready"]["data"]["payers_url"], "ready_charges"),
        (figures["billing.final_no_charges"]["url"], "billing_charges"),
    )
    client.force_login(cs)
    dashboard = client.get(reverse("dashboard"), {"view": "billing"})
    assert dashboard.context["dashboard"].key == "client_services"
    assert b'data-figure="billing.ready"' not in dashboard.content
    for address, field in protected:
        response = client.get(address)
        baseline = client.get(address.partition("?")[0])
        assert response.status_code == 200
        assert field not in response.context["filter_form"].fields
        assert (
            response.context["page_obj"].paginator.count
            == baseline.context["page_obj"].paginator.count
        )
        assert response.context["active_filters"] == []
    assert client.get(reverse("billing:charges")).status_code == 403
    assert client.get(reverse("billing:invoices")).status_code == 403


def test_issued_months_use_local_inclusive_dates_and_preserve_frozen_payer(
    client, request, monkeypatch, settings
):
    settings.TIME_ZONE = "America/New_York"
    # Approve the test today, before advancing the invoice clock to a leap year.
    request.getfixturevalue("titre")
    clock = [datetime(2032, 2, 1, 4, 59, tzinfo=UTC)]  # Jan 31 locally
    monkeypatch.setattr(timezone, "now", lambda: clock[0])
    request.getfixturevalue("ready")
    clerk = request.getfixturevalue("clerk")
    clinic = request.getfixturevalue("clinic")
    accession = request.getfixturevalue("accession")
    frozen = clinic.name

    with timezone.override(ZoneInfo("Asia/Tokyo")):
        january = issue(clerk, clinic)
        credit(clerk, january, {january.lines.first().pk: D("1.01")})
        documents = []
        for instant, amount, refund in (
            (datetime(2032, 2, 1, 5, tzinfo=UTC), "31.11", "0.11"),
            (datetime(2032, 3, 1, 4, 59, tzinfo=UTC), "12.25", "2.05"),
            (datetime(2032, 3, 1, 5, tzinfo=UTC), "17.35", "0.55"),
            (datetime(2032, 3, 2, 5, tzinfo=UTC), "28.16", "1.16"),
        ):
            clock[0] = instant
            _adjust(clerk, accession, description="Synthetic fee", amount=D(amount))
            document = issue(clerk, clinic)
            note = credit(clerk, document, {document.lines.first().pk: D(refund)})
            documents.append((document, note))
        assert [row[0].issued_on for row in documents] == [
            date(2032, 2, 1),
            date(2032, 2, 29),
            date(2032, 3, 1),
            date(2032, 3, 2),
        ]
        clinic.name = "Renamed Synthetic Clinic"
        clinic.save(update_fields=["name"])
        clock[0] = datetime(2032, 3, 2, 4, 59, tzinfo=UTC)
        client.force_login(clerk)
        figures = _dashboard(client)
        assert figures["billing.ready"]["data"]["count"] == 0
        current, previous = figures["billing.issued"]["data"]["periods"]
        assert (current["first"], current["last"]) == (date(2032, 3, 1), date(2032, 3, 1))
        assert (previous["first"], previous["last"]) == (date(2032, 2, 1), date(2032, 2, 29))
        for period, expected_totals, expected_ids in (
            (current, (D("17.35"), D("-0.55")), documents[2:3]),
            (previous, (D("43.36"), D("-2.16")), documents[:2]),
        ):
            for result, expected_total, rows, kind in zip(
                period["documents"],
                expected_totals,
                zip(*expected_ids, strict=True),
                InvoiceKind,
                strict=True,
            ):
                ids = {row.pk for row in rows}
                assert (result["count"], result["total"]) == (len(ids), expected_total)
                listed = _listed(client, result["url"])
                assert {row.pk for row in listed} == ids
                assert all(row.payer_name == frozen and row.kind == kind for row in listed)


def test_final_without_charges_stays_listed_after_a_refused_credit_and_excludes_a_zero_charge(
    client, clerk, add, accession, releaser
):
    reason = RejectionReason.objects.create(code="LEAKED", label="Leaked")
    add(decision="rejected", rejection_reason=reason.pk, rejection_note="Leaked in transit")
    final = release(releaser, accession).version
    client.force_login(clerk)

    def check(count):
        figure = _dashboard(client)["billing.final_no_charges"]
        assert figure["count"] == count
        assert figure["oldest_at"] == (final.released_at if count else None)
        assert _listed(client, figure["url"]) == ([accession] if count else [])

    check(0)  # no price list yet: billing has not started
    price(clerk)
    check(1)
    # A credit needs a priced total to reduce, so the accession still has no charges.
    with pytest.raises(ValidationError, match="priced total of 0.00"):
        _adjust(clerk, accession, description="Allowance", amount=D("0.11"), kind=Item.CREDIT)
    check(1)
    _adjust(clerk, accession, description="Specimen handling", amount=D("0.00"))
    check(0)


def test_final_without_charges_starts_at_the_first_price_list(
    client, clerk, add, accession, releaser
):
    reason = RejectionReason.objects.create(code="LEAKED", label="Leaked")
    add(decision="rejected", rejection_reason=reason.pk, rejection_note="Leaked in transit")
    release(releaser, accession)
    price(clerk, effective_on=laboratory_today() + timedelta(days=1))
    client.force_login(clerk)
    figure = _dashboard(client)["billing.final_no_charges"]
    assert figure["count"] == 0 and figure["oldest_at"] is None
    assert _listed(client, figure["url"]) == []


def test_ready_panel_needs_both_of_its_lists(client, clerk, ready, monkeypatch):
    from clients.views import CLIENT_LIST
    from core.lists import ListQuery

    readable = ListQuery.readable

    def without_client_list(query, roles, capabilities):
        return query is not CLIENT_LIST and readable(query, roles, capabilities)

    monkeypatch.setattr(ListQuery, "readable", without_client_list)
    client.force_login(clerk)
    figures = _dashboard(client)
    assert "billing.ready" not in figures
    assert "billing.final_no_charges" in figures
