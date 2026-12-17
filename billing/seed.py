"""Synthetic Billing dashboard records for a fresh demonstration."""

from datetime import timedelta
from decimal import Decimal

from django.apps import apps
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.days import day_start, laboratory_date, laboratory_today
from accessions.services import receive_accession
from accessions.specimen_seed import _record
from accounts.models import User
from animals.models import Animal
from reports.models import Kind, ReportVersion
from reports.seed import _release

from .charges import add_charge, assign_price, charge_form_state
from .invoices import issue_credit, issue_invoice, preview_credit, preview_invoice
from .models import Invoice, Item, PriceList
from .pricing import publication, publish
from .selectors import charges

DESK = "demo_client_services"
TECH = "demo_technologist"
REVIEWER = "demo_supervisor"
BILLER = "demo_billing"
REASON = "Demonstration billing example"


def seed_setup(ctx):
    """Set a currency only when the Billing examples themselves are added."""


def _rejected(submitter, clinic, actors, *, reference):
    received = timezone.now() - timedelta(hours=1)
    animal = Animal.objects.filter(client=submitter, name="Comet").first()
    if animal is None:
        raise ValidationError("The demonstration animal is missing.")
    accession = receive_accession(
        actor=actors[DESK],
        submitter_id=submitter.pk,
        bill_to=clinic.pk,
        client_reference=reference,
        purpose="diagnostic",
        collected_on=laboratory_date(received),
        received_at=received,
        route="courier",
        history="Demonstration submission rejected at receipt.",
        animals=[animal],
    )
    if not _record(
        actors[TECH],
        accession,
        type_code="SERUM",
        coolant_state="cold",
        decision="rejected",
        reason_code="LEAKED",
        rejection_note="The specimen container leaked.",
    ):
        raise ValidationError("The demonstration specimen could not be recorded.")
    _release(actors[REVIEWER], accession)
    accession.refresh_from_db()
    return accession


def _adjust(actor, accession, amount, description, *, kind=Item.MANUAL):
    add_charge(
        actor=actor,
        accession_id=accession.pk,
        shown=charge_form_state(actor, accession)[2],
        kind=kind,
        amount=Decimal(amount),
        reason=REASON,
        description=description,
    )


def _issue_and_credit(actor, payer_id, amount, credit):
    day = laboratory_today()
    params = {"actor": actor, "payer_id": payer_id, "ready_from": day, "ready_to": day}
    preview = preview_invoice(**params)
    if preview.document.total != Decimal(amount) or len(preview.lines) != 1:
        raise ValidationError("The demonstration charge selection changed.")
    document = issue_invoice(**params, shown=preview.shown)
    previous = preview_credit(actor=actor, invoice_id=document.pk)
    issue_credit(
        actor=actor,
        invoice_id=document.pk,
        shown=previous.shown,
        amounts={previous.lines[0].pk: Decimal(credit)},
        reason=REASON,
    )


def _examples(submitter, clinic, recheck, actors):
    from core.seeding import clock

    biller = actors[BILLER]
    previous_day = (laboratory_today().replace(day=1) - timedelta(days=1)).replace(day=15)
    with clock(day_start(previous_day) + timedelta(hours=10)):
        publish(
            actor=biller,
            effective_on=previous_day,
            currency="USD",
            tests={},
            panels={},
            fees={},
            shown=publication(biller)[2],
            reason=REASON,
        )
        _rejected(submitter, clinic, actors, reference="DEMO-BILL-01")  # final with no charge lines
        previous = _rejected(submitter, clinic, actors, reference="DEMO-BILL-02")
        _adjust(biller, previous, "30.25", "Demonstration specimen handling")
        _issue_and_credit(biller, previous.bill_to_id, "30.25", "2.15")

    _adjust(biller, recheck, "26.40", "Demonstration recheck handling")
    _issue_and_credit(biller, recheck.bill_to_id, "26.40", "1.05")
    for line, amount in zip(
        charges(biller).filter(accession=recheck, state="missing").order_by("pk"),
        (Decimal("14.25"), Decimal("21.10")),
        strict=True,
    ):
        assign_price(
            actor=biller,
            accession_id=recheck.pk,
            charge_id=line.pk,
            shown=charge_form_state(biller, recheck, charge_id=line.pk)[2],
            amount=amount,
            reason=REASON,
        )
    _adjust(biller, recheck, "0.10", "Demonstration handling allowance", kind=Item.CREDIT)
    _adjust(biller, previous, "6.35", "Demonstration specimen return")


def seed_records(ctx):
    """Do not backfill existing examples or run during pre-billing or pre-report seeds."""
    clients = ctx.created.get("clients") or {}
    clinic, hospital, submitter = (clients.get(code) for code in ("EXMAC", "EXCAH", "EXVVG"))
    if not apps.is_installed("billing") or not all((clinic, hospital, submitter)):
        return
    if not ctx.created.get("accessions"):
        return
    # Some upgrade checks run a predecessor's seed with only the older schema installed.
    # Wait for the issued-document table before looking for the report seed's current example.
    if Invoice._meta.db_table not in connection.introspection.table_names():
        return
    if PriceList.objects.exists():
        return
    final = (
        ReportVersion.objects.filter(
            kind=Kind.FINAL,
            accession__submitter=hospital,
            accession__client_reference="CAH-8904",
        )
        .select_related("accession")
        .first()
    )
    names = (DESK, TECH, REVIEWER, BILLER)
    actors = {user.username: user for user in User.objects.filter(username__in=names)}
    if final is None or len(actors) != len(names):
        return
    try:
        with transaction.atomic():
            _examples(submitter, clinic, final.accession, actors)
    except PermissionDenied, ValidationError, ValueError:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the Billing dashboard examples.")
