"""Competing claims, old writers and PostgreSQL's independent document checks."""

from copy import copy
from datetime import timedelta
from decimal import Decimal as D
from functools import partial
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.days import laboratory_today
from accessions.services import correct_accession
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from billing import invoice_pdf
from billing.invoices import issue_credit, issue_invoice, preview_credit, preview_invoice
from billing.models import Charge, Invoice, InvoiceLine, PayerChange, Readiness
from billing.selectors import charges, ready_charges
from core.models import AuditEvent
from reports.tests.conftest import finish, release

from .test_charges import _adjust
from .test_invoices import credit, immediate, issue, selection

pytestmark = pytest.mark.django_db(transaction=True)


def _claim(actor, payer, **options):
    params = selection(actor, payer, **options)
    return partial(issue_invoice, **params, shown=preview_invoice(**params).shown)


def test_overlapping_payer_periods_claim_one_set_and_one_number(clerk, clinic, ready, make_user):
    another = make_user("billing-second", "admin")
    first, second = race(
        _claim(clerk, clinic),
        _claim(another, clinic, ready_from=laboratory_today() - timedelta(days=1)),
    )
    assert first.code == "INV-000001" and isinstance(second, ValidationError)
    assert InvoiceLine.objects.get().charge == ready
    assert AuditEvent.objects.filter(action="billing.invoice_issued").count() == 1


def test_same_credit_claim_cannot_spend_the_line_twice(ready, clerk, clinic, make_user):
    invoice = issue(clerk, clinic)
    line = invoice.lines.get()

    def note(actor):
        return partial(
            issue_credit,
            actor=actor,
            invoice_id=invoice.pk,
            shown=preview_credit(actor=actor, invoice_id=invoice.pk).shown,
            amounts={line.pk: D("15.03")},
            reason="Duplicate service",
        )

    first, second = race(note(clerk), note(make_user("billing-second", "billing")))
    assert first.total == D("-15.03") and isinstance(second, ValidationError)
    assert invoice.credits.get() == first and line.credits.get().document_id == first.pk
    assert preview_credit(actor=clerk, invoice_id=invoice.pk).remaining == D("4.20")


def test_new_ready_line_on_different_accession_cannot_escape_the_period(
    ready, clerk, clinic, receive, rex, add, tech, extra, releaser
):
    another = receive(animals=[rex])
    sample = add(accession_id=another.pk, subject=another.subjects.get().pk, decision="accepted")
    other_order = place(tech, sample, extra)[0]
    finish(other_order, tech, releaser)
    release(releaser, another)
    assert ready_charges(clerk).get() == ready
    first, second = race(
        partial(_adjust, clerk, another, amount=D("0.05"), description="Return delivery"),
        _claim(clerk, clinic),
    )
    assert first.accession_id != ready.accession_id
    assert isinstance(second, ValidationError) and not Invoice.objects.exists()
    assert issue(clerk, clinic).total == D("19.28")


@pytest.mark.parametrize("issue_first", [True, False])
def test_payer_correction_serializes_and_an_older_writer_cannot_move_issued_work(
    clerk, ready, cs, accession, clinic, farm, issue_first
):
    accession.refresh_from_db()
    correction = partial(
        correct_accession,
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Corrected farm account",
    )
    issue_now = _claim(clerk, clinic)
    if issue_first:
        doc, changed = race(issue_now, correction)
        assert changed.bill_to_id == farm.pk and doc.payer_id == clinic.pk
        assert not PayerChange.objects.exists()
        assert charges(clerk).get().bill_to_id == clinic.pk
        with pytest.raises(IntegrityError, match="issued charge"):
            PayerChange.objects.create(
                charge=ready,
                payer=farm,
                accession_revision=changed.revision,
                recorded_at=timezone.now(),
                recorded_by=cs,
                reason="Old writer",
            )
        extra = _adjust(clerk, changed, amount=D("1.25"), description="New service")
        assert ready_charges(clerk).get() == extra and extra.payer_id == farm.pk
        assert issue(clerk, farm).code == "INV-000002"
    else:
        changed, refused = race(correction, issue_now)
        assert isinstance(refused, ValidationError) and not Invoice.objects.exists()
        assert ready_charges(clerk).get().bill_to_id == changed.bill_to_id == farm.pk
        assert issue(clerk, farm).code == "INV-000001"


def test_issue_cannot_precede_a_payer_change_even_after_a_clock_reset(
    clerk, ready, cs, accession, farm
):
    accession.refresh_from_db()
    before = ready.ready_at
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        bill_to=farm.pk,
        reason="Reassigned account",
    )
    assert PayerChange.objects.get().recorded_at > before
    with patch("django.utils.timezone.now", return_value=before):
        with pytest.raises(ValidationError, match="clock"):
            issue(clerk, farm)

    def backdate(document, lines):
        document.issued_at = before
        document.issued_on = document.ready_from
        return b"%PDF-1.4"

    with (
        patch("billing.invoice_pdf.render", side_effect=backdate),
        pytest.raises(IntegrityError, match="exact ready charge"),
    ):
        issue(clerk, farm)
    assert issue(clerk, farm).code == "INV-000001"


def test_database_refuses_omission_replacement_bad_totals_hash_and_unsealed_positions(
    ready, clerk, clinic, accession
):
    _adjust(clerk, accession, amount=D("0.24"), description="Chilled courier")
    real = invoice_pdf.render

    def alter(change):
        def render(document, lines):
            result = real(document, lines)
            change(document, lines)
            return result

        return render

    def omit(document, lines):
        lines.pop()
        document.line_count = 1
        document.total = lines[0].amount

    for change in (
        omit,
        lambda d, lines: lines.pop(),
        lambda d, lines: setattr(lines[0], "position", 3),
        lambda d, lines: setattr(lines[0], "description", "Unrelated item"),
        lambda d, lines: setattr(lines[1], "charge_id", lines[0].charge_id),
        lambda d, lines: setattr(lines[1], "amount", D("0.240")),
        lambda d, lines: setattr(d, "total", D("19.471")),
        lambda d, lines: setattr(d, "total", D("19.46")),
        lambda d, lines: setattr(d, "code", "INV-000007"),
        lambda d, lines: setattr(d, "payer_name", "Different name"),
    ):
        with (
            patch("billing.invoice_pdf.render", side_effect=alter(change)),
            pytest.raises(IntegrityError),
            transaction.atomic(),
        ):
            issue(clerk, clinic)
            immediate()
        assert not Invoice.objects.exists() and not InvoiceLine.objects.exists()
    doc = issue(clerk, clinic)
    assert doc.code == "INV-000001"
    for rows in (Invoice.objects.all(), InvoiceLine.objects.all()):
        with pytest.raises(IntegrityError):
            rows.update(id=99999999)
        with pytest.raises(IntegrityError), connection.cursor() as cursor:
            cursor.execute(f"DELETE FROM {rows.model._meta.db_table}")  # noqa: S608
    line = copy(doc.lines.first())
    line.pk = None
    line.position = 3
    with pytest.raises(IntegrityError, match="No additions"):
        line.save(force_insert=True)
    other = copy(doc)
    other.pk = None
    other.code = "INV-000002"
    other.number = 2
    other.pdf_sha256 = "f" * 64
    with pytest.raises(IntegrityError, match="checksum"):
        other.save(force_insert=True)


def test_database_refuses_credits_for_foreign_lines_and_above_the_original(
    ready, clerk, clinic, accession
):
    _adjust(clerk, accession, amount=D("2.21"), description="Express transport")
    invoice = issue(clerk, clinic)
    line = invoice.lines.last()
    _adjust(clerk, accession, amount=D("3.00"), description="Separate order")
    other = issue(clerk, clinic).lines.get()
    note = credit(clerk, invoice, {line.pk: D("2.00")})

    def forged(parent, amount):
        duplicate = copy(note)
        duplicate.pk = None
        duplicate.number = 2
        duplicate.code = "CN-000002"
        duplicate.total = amount
        duplicate.save(force_insert=True)
        source = copy(parent)
        source.pk = None
        source.original = parent
        source.document = duplicate
        source.position = 1
        source.amount = amount
        source.save(force_insert=True)

    for parent, amount, expected in (
        (line, D("-0.22"), "remaining amount"),
        (other, D("-0.01"), "remaining amount"),
        (line, D("-19.45"), "invoice details"),
    ):
        with pytest.raises(IntegrityError, match=expected), transaction.atomic():
            forged(parent, amount)
    assert invoice.credits.count() == 1 and line.credits.count() == 1


def test_upgrade_from_charges_preserves_ready_work_and_refuses_document_rollback(
    ready, clerk, clinic
):
    before = ("billing", "0001_price_lists_and_charges")
    targets = MigrationExecutor(connection).loader.graph.leaf_nodes()
    charge, readiness = Charge.objects.values().get(), Readiness.objects.values().get()
    MigrationExecutor(connection).migrate([before])
    assert "billing_invoice" not in connection.introspection.table_names()
    assert Charge.objects.values().get() == charge and Readiness.objects.values().get() == readiness
    MigrationExecutor(connection).migrate(targets)
    doc = issue(clerk, clinic)
    with pytest.raises(IntegrityError, match="Keep issued invoices"):
        MigrationExecutor(connection).migrate([before])
    assert Invoice.objects.get() == doc and ready.pk == doc.lines.get().charge_id


def test_audit_alone_protects_documents(clerk):
    AuditEvent.objects.create(
        actor=clerk, action="billing.credit_issued", object_type="billing.invoice", object_id="125"
    )
    with pytest.raises(IntegrityError, match="Keep issued invoices"):
        MigrationExecutor(connection).migrate([("billing", "0001_price_lists_and_charges")])
