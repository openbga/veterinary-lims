"""Staff issuance stores the exact preview and PDF or leaves the series untouched."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.utils import timezone

from accessions.days import day_start, laboratory_today
from accessions.services import correct_accession
from accessions.tests.order_fixtures import place
from billing import invoice_pdf
from billing.invoices import (
    NEGATIVE,
    issue_credit,
    issue_invoice,
    preview_credit,
    preview_invoice,
)
from billing.models import Invoice, InvoiceLine, Item, PayerChange, Readiness
from billing.selectors import charges, invoices, priced_total, ready_charges
from core.models import AuditEvent
from core.seeding import clock
from reports.tests.conftest import finish, pdf_text, release

from .conftest import price
from .test_charges import _adjust, _resolve

pytestmark = pytest.mark.django_db


def selection(actor, payer, **options):
    today = laboratory_today()
    return {"actor": actor, "payer_id": payer.pk, "ready_from": today, "ready_to": today} | options


def issue(actor, payer, **options):
    params = selection(actor, payer, **options)
    return issue_invoice(**params, shown=preview_invoice(**params).shown)


def credit(actor, doc, amounts, **options):
    return issue_credit(
        **(
            {
                "actor": actor,
                "invoice_id": doc.pk,
                "shown": preview_credit(actor=actor, invoice_id=doc.pk).shown,
                "amounts": amounts,
                "reason": "Duplicate handling",
            }
            | options
        )
    )


def immediate():
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_issue_keeps_the_whole_selection_and_original_bytes(
    ready, clinic, farm, laboratory, clerk, accession, cs
):
    clerk.first_name = "Example"
    clerk.last_name = "Clerk"
    clerk.save()
    clinic.account_number = "EX-101"
    clinic.address_line1 = "123 Synthetic Lane"
    clinic.save()
    other = _adjust(clerk, accession, amount=D("0.13"), description="Crate & sleeve <new>")
    manual = _adjust(clerk, accession, amount=D("0.01"), description="Allowance", kind=Item.CREDIT)
    params = selection(clerk, clinic)
    preview = preview_invoice(**params)
    assert [row.charge_id for row in preview.lines] == [ready.pk, other.pk, manual.pk]
    assert not preview_invoice(**selection(clerk, farm)).lines
    with localcontext() as ctx:
        ctx.prec = 3
        issued = issue_invoice(**params, shown=preview.shown)
    immediate()
    assert issued.code == "INV-000001" and issued.total == D("19.35")
    assert issued.issued_on == laboratory_today() and issued.issued_by == clerk
    assert issued.issued_by_name == "Example Clerk"
    assert list(issued.lines.values_list("position", "amount")) == [
        (1, D("19.23")),
        (2, D("0.13")),
        (3, D("-0.01")),
    ]
    assert not ready_charges(clerk).exists()
    assert charges(clerk).filter(state="issued").count() == 3
    assert priced_total(charges(clerk)) == issued.total
    assert invoices(clerk).get().get_deferred_fields() == {"pdf"}
    event = AuditEvent.objects.get(action="billing.invoice_issued")
    assert event.actor == clerk and event.object_id == str(issued.pk)
    assert event.after["pdf_sha256"] == issued.pdf_sha256 == sha256(issued.pdf).hexdigest()
    assert "Example Clerk" not in str(event.after) and "Allowance" not in str(event.after)
    with pytest.raises(ValidationError, match="changed"):
        issue_invoice(**params, shown=preview.shown)
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Producer requested future costs",
    )
    assert not PayerChange.objects.exists()
    assert charges(clerk).filter(bill_to_id=clinic.pk).count() == 3
    original_name = clinic.name
    clinic.name = "Different organization name"
    clinic.save()
    laboratory.name = "Renamed lab"
    laboratory.save()
    clerk.first_name = "Changed"
    clerk.save()
    assert not charges(clerk).exclude(bill_to_name=original_name).exists()
    saved = invoices(clerk).get()
    assert saved.payer_name == original_name and saved.payer_account == "EX-101"
    assert saved.issued_by_name == "Example Clerk"
    assert saved.laboratory_name == issued.laboratory_name
    assert saved.payer_address == issued.payer_address
    assert bytes(saved.pdf) == issued.pdf == invoice_pdf.render(saved, list(saved.lines.all()))
    text = " ".join(pdf_text(saved.pdf))
    for value in (
        "INV-000001",
        "19.35",
        "USD",
        "-0.01",
        "123 Synthetic Lane",
        "EX-101",
        "Example Clerk",
        "Crate & sleeve <new>",
        original_name,
        issued.laboratory_name,
        ready.accession.number,
    ):
        assert value in text
    assert "Approved additional service" not in text


@pytest.mark.parametrize("amount", [D("0"), D("0.01")])
def test_zero_price_is_ready_unpriced_is_absent_and_a_negative_total_is_refused(
    amount, clerk, accession, specimen, tech, titre, extra, releaser, clinic
):
    price(clerk, tests={titre.pk: D("0")})
    for order in place(tech, specimen, titre, extra):
        finish(order, tech, releaser)
    release(releaser, accession)
    line = charges(clerk).get(state="missing")
    assert line.amount is None and line.invoice_id is None
    if amount:
        # A credit cannot exceed the accession's uninvoiced priced total, here nothing yet.
        with pytest.raises(ValidationError, match="priced total of 0.00"):
            _adjust(
                clerk, accession, amount=amount, description="Courier allowance", kind=Item.CREDIT
            )
        _resolve(clerk, accession, line, amount=D("3.42"))
        # A credit made ready on a later day than the work it reduces totals less than zero
        # when that day is selected alone.
        tomorrow = laboratory_today() + timedelta(days=1)
        with clock(day_start(tomorrow) + timedelta(hours=9)):
            _adjust(
                clerk, accession, amount=amount, description="Courier allowance", kind=Item.CREDIT
            )
            assert preview_invoice(**selection(clerk, clinic)).refusal == NEGATIVE
            with pytest.raises(ValidationError, match="less than zero"):
                issue(clerk, clinic)
            assert not Invoice.objects.exists()
            later = issue(clerk, clinic, ready_from=tomorrow - timedelta(days=1))
        assert later.lines.get(charge=line).amount == D("3.42")
        assert later.line_count == 3 and later.total == D("3.42") - amount
        assert later.code == "INV-000001" and Invoice.objects.count() == 1
    else:
        doc = issue(clerk, clinic)
        assert doc.total == 0 and doc.lines.get(kind=Item.TEST).amount == 0
        with pytest.raises(ValidationError, match="no amount"):
            credit(clerk, doc, {doc.lines.get().pk: D("0.01")})
        _resolve(clerk, accession, line, amount=D("3.42"))
        later = issue(clerk, clinic)
        assert later.lines.get(charge=line).amount == D("3.42")
        assert later.line_count == 1 and later.total == D("3.42")
        assert later.code == "INV-000002" and Invoice.objects.count() == 2


def test_period_uses_both_local_days_across_dst_and_readiness_time(
    ready, clerk, clinic, accession, settings
):
    settings.TIME_ZONE = "America/New_York"
    instants = (
        datetime(2030, 3, 10, 4, 59, 59, tzinfo=UTC),
        datetime(2030, 3, 10, 5, tzinfo=UTC),
        datetime(2030, 3, 11, 3, 59, 59, tzinfo=UTC),
        datetime(2030, 3, 11, 4, tzinfo=UTC),
    )
    extras = []
    for i, at in enumerate(instants):
        with patch("django.utils.timezone.now", return_value=at):
            extras.append(_adjust(clerk, accession, amount=D("0.31"), description=f"Service {i}"))
    day = date(2030, 3, 10)
    params = selection(clerk, clinic, ready_from=day, ready_to=day)
    with timezone.override(ZoneInfo("Asia/Tokyo")):
        with patch("django.utils.timezone.now", return_value=instants[2]):
            preview = preview_invoice(**params)
        assert [row.charge_id for row in preview.lines] == [extras[1].pk, extras[2].pk]
        with (
            patch("django.utils.timezone.now", return_value=instants[1]),
            pytest.raises(ValidationError, match="clock"),
        ):
            issue_invoice(**params, shown=preview.shown)
        with patch("django.utils.timezone.now", return_value=instants[-1]):
            doc = issue_invoice(**params, shown=preview.shown)
        assert doc.issued_on == day + timedelta(days=1)
        assert set(doc.lines.values_list("ready_on", flat=True)) == {day}
    assert set(ready_charges(clerk)) == {ready, extras[0], extras[3]}
    assert Readiness.objects.count() == 5


def test_each_selection_is_bound_to_the_actual_payer_period_actor_and_sources(
    clerk, ready, clinic, accession, farm, cs, laboratory, make_user
):
    params = selection(clerk, clinic)
    shown = preview_invoice(**params).shown
    for change in (
        {"payer_id": farm.pk},
        {"ready_from": laboratory_today() - timedelta(days=1)},
        {"actor": make_user("other-clerk", "admin")},
    ):
        with pytest.raises(ValidationError, match="changed"):
            issue_invoice(**(params | change), shown=shown)
    for change in ({"payer_id": True}, {"ready_to": timezone.now()}, {"ready_from": date.max}):
        with pytest.raises(ValidationError):
            issue_invoice(**(params | change), shown=shown)
    for obj in (clinic, laboratory):
        obj.address_line1 = "900 Example Way"
        obj.save()
        with pytest.raises(ValidationError, match="changed"):
            issue_invoice(**params, shown=shown)
        shown = preview_invoice(**params).shown
    _adjust(clerk, accession, amount=D("2.11"), description="Additional work")
    with pytest.raises(ValidationError, match="changed"):
        issue_invoice(**params, shown=shown)
    shown = preview_invoice(**params).shown
    for new in (farm, clinic):
        accession.refresh_from_db()
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            bill_to=new.pk,
            reason="Updated payer",
        )
        with pytest.raises(ValidationError, match="changed"):
            issue_invoice(**params, shown=shown)
    assert not Invoice.objects.exists()


def test_credit_notes_freeze_the_original_and_limit_every_line_and_net(
    clerk, ready, clinic, accession, laboratory
):
    _adjust(clerk, accession, amount=D("2.45"), description="Return transport")
    _adjust(clerk, accession, amount=D("1.00"), kind=Item.CREDIT, description="Already credited")
    doc = issue(clerk, clinic)
    test, fee, manual = list(doc.lines.all())
    clinic.name = "Renamed payer"
    clinic.save()
    laboratory.name = "Renamed laboratory"
    laboratory.save()
    for bad in (D("0"), D("-1"), D("0.001"), D("NaN"), D("Infinity"), 0.1, 1, "2.00", D("19.24")):
        with pytest.raises(ValidationError):
            credit(clerk, doc, {test.pk: bad})
    for amounts in (
        {},
        {True: D("1")},
        {manual.pk: D("1")},
        {10**17: D("1")},
        {test.pk: D("19.23"), fee.pk: D("2.45")},
    ):
        with pytest.raises(ValidationError):
            credit(clerk, doc, amounts)
    with pytest.raises(ValidationError):
        credit(clerk, doc, {test.pk: D("0.01")}, reason=" \u2003")
    old = preview_credit(actor=clerk, invoice_id=doc.pk)
    first = credit(clerk, doc, {test.pk: D("0.31"), fee.pk: D("0.33")})
    assert first.code == "CN-000001" and first.total == D("-0.64")
    assert first.original == doc and first.payer_name == doc.payer_name
    assert first.laboratory_name == doc.laboratory_name
    assert list(first.lines.values_list("original_id", "amount")) == [
        (test.pk, D("-0.31")),
        (fee.pk, D("-0.33")),
    ]
    assert bytes(first.pdf) == invoice_pdf.render(
        first, list(first.lines.select_related("original"))
    )
    text = " ".join(pdf_text(first.pdf))
    for value in (doc.code, first.code, "Duplicate handling", "Invoice line 1", "-0.64"):
        assert value in text
    with pytest.raises(ValidationError, match="changed"):
        credit(clerk, doc, {test.pk: D("0.01")}, shown=old.shown)
    with pytest.raises(ValidationError, match="positive credit"):
        credit(clerk, doc, {fee.pk: D("2.13")})
    with pytest.raises(ValidationError, match="at most"):
        credit(clerk, doc, {test.pk: D("18.92"), fee.pk: D("2.12")})
    second = credit(clerk, doc, {test.pk: D("18.92"), fee.pk: D("1.12")})
    assert second.code == "CN-000002" and second.total == D("-20.04")
    assert preview_credit(actor=clerk, invoice_id=doc.pk).remaining == 0
    with pytest.raises(ValidationError):
        credit(clerk, first, {first.lines.first().pk: D("0.01")})
    assert not ready_charges(clerk).exists()
    assert Invoice.objects.get(pk=doc.pk).total == D("20.68")
    assert bytes(Invoice.objects.get(pk=doc.pk).pdf) == doc.pdf
    events = AuditEvent.objects.filter(action="billing.credit_issued", actor=clerk)
    assert list(events.values_list("reason", flat=True)) == ["Duplicate handling"] * 2


@pytest.mark.parametrize("crediting", [True, False])
def test_render_or_audit_failure_rolls_back_number_lines_and_totals(
    ready, clerk, clinic, crediting
):
    doc = issue(clerk, clinic) if crediting else None

    def submit():
        return credit(clerk, doc, {doc.lines.get().pk: D("1")}) if doc else issue(clerk, clinic)

    before = (Invoice.objects.count(), InvoiceLine.objects.count(), AuditEvent.objects.count())
    with (
        patch("billing.invoice_pdf.render", side_effect=RuntimeError),
        pytest.raises(ValidationError, match="PDF"),
    ):
        submit()
    with (
        patch("billing.invoices.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        submit()
    assert before == (
        Invoice.objects.count(),
        InvoiceLine.objects.count(),
        AuditEvent.objects.count(),
    )
    assert submit().number == 1


def test_service_refuses_inactive_and_revoked_users(clerk, clinic, ready, make_user):
    params = selection(clerk, clinic)
    shown = preview_invoice(**params).shown
    for actor in (
        make_user("portal", "billing", client=clinic),
        make_user("tech-other", "technologist"),
        make_user("root-only", is_staff=True, is_superuser=True),
    ):
        with pytest.raises(PermissionDenied):
            preview_invoice(**(params | {"actor": actor}))
        with pytest.raises(PermissionDenied):
            issue_invoice(**(params | {"actor": actor}), shown=shown)
    clerk.groups.clear()
    with pytest.raises(PermissionDenied):
        issue_invoice(**params, shown=shown)
    assert not Invoice.objects.exists()


def test_a_period_cannot_end_after_the_laboratory_today(ready, clerk, clinic):
    params = selection(clerk, clinic, ready_to=laboratory_today() + timedelta(days=1))
    with pytest.raises(ValidationError, match="no later than"):
        preview_invoice(**params)
    with pytest.raises(ValidationError, match="no later than"):
        issue_invoice(**params, shown="")
    assert not Invoice.objects.exists()
