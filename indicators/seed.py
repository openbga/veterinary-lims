"""Two historical submissions at the dairy's SOUTH premises, outside its NORTH portal
grant. Only a new, sealed demonstration gets past examples and a first scheduled close.
One order is placed on receipt, the other a week later. Each finishes an hour after order.
"""

from contextlib import contextmanager
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.days import day_start, laboratory_date
from accessions.services import receive_accession
from accessions.specimen_seed import _record
from accounts.models import User
from animals.models import AnimalIdentifier
from clients.models import ClientSite
from core.demo import is_sealed
from core.models import Lab
from core.seeding import clock
from reports import seed as examples
from reports.amendments import open_amendment, proposal
from reports.models import ReportVersion
from results import review_seed
from results import reviews as review_service
from results import seed as result_examples
from results.services import complete_order

from .months import previous
from .services import close_months

REFERENCES = ("DF-0742", "DF-0823")


def seed_setup(ctx):
    """The indicators use the existing calendar and targets."""


@contextmanager
def _reviewed_at(moment):
    """Seed only: while an installed app holds a policy for acceptances, review_order dates an
    acceptance by the database clock (results.reviews.database_time), which the seed clock does
    not move. The past example's acceptance reads `moment` instead."""
    real = review_service.database_time
    review_service.database_time = lambda: moment
    try:
        with clock(moment, fixed=True):
            yield
    finally:
        review_service.database_time = real


def _submission(client, site, animal, accounts, month, reference):
    desk, entrant, reviewer, supervisor = accounts
    received = day_start(month.replace(day=12)) + timedelta(hours=10)
    with clock(received):
        accession = receive_accession(
            actor=desk,
            submitter_id=client.pk,
            submitter_site=site,
            client_reference=reference + "A",
            purpose="diagnostic",
            collected_on=laboratory_date(received),
            received_at=received,
            route="courier",
            history="Routine herd check.",
            animals=[animal],
        )
        serum = examples._specimen(entrant, accession, "SERUM")
        if not _record(
            entrant,
            accession,
            type_code="URINE",
            coolant_state="cold",
            decision="rejected",
            reason_code="QNS",
            rejection_note="Too little urine for testing. The farm will send another sample.",
        ):
            raise examples._LeftOut
        if not _record(
            entrant,
            accession,
            type_code="WB-EDTA",
            coolant_state="warm",
            decision="deviation",
            deviation="Cold packs warm on arrival.",
            client_consulted=True,
            client_asked=True,
            report_statement="The specimen arrived warm. Cell counts may be affected.",
        ):
            raise examples._LeftOut
    # The first case is late, the second on time. The trigger recognizes only
    # a fresh demonstration and computes the same instant from the order itself.
    delay = timedelta(days=7 if reference == REFERENCES[0] else 0, minutes=10)
    with clock(received + delay, fixed=True):
        order = examples._order(desk, serum, "BVDV-PCR")
    with clock(order.ordered_at + timedelta(minutes=30), fixed=True):
        if not result_examples._enter(entrant, supervisor, order, examples.BVDV, False, None):
            raise examples._LeftOut
    completed = order.ordered_at + timedelta(hours=1)
    with clock(completed, fixed=True), connection.cursor() as cursor:
        order.refresh_from_db()
        cursor.execute(
            "SELECT set_config('openbga.indicator_example_order', %s, true)", [str(order.pk)]
        )
        complete_order(actor=entrant, order_id=order.pk, expected_revision=order.revision)
        cursor.execute("SELECT set_config('openbga.indicator_example_order', '', true)")
    with _reviewed_at(completed + timedelta(minutes=15)):
        review_seed._review(reviewer, order.pk, "accepted")
    with clock(completed + timedelta(minutes=30), fixed=True):
        examples._release(reviewer, accession)
    with clock(completed + timedelta(hours=1), fixed=True):
        open_amendment(
            actor=supervisor,
            accession_id=accession.pk,
            shown=proposal(accession.pk).claim,
            reason="The farm confirmed a stray letter in its reference.",
            results=[],
            details={"client_reference": reference},
        )
    with clock(completed + timedelta(hours=2), fixed=True):
        examples._release(reviewer, accession)


def seed_records(ctx):
    client = (ctx.created.get("clients") or {}).get("EXDAIRY")
    if not client or not ctx.created.get("accessions"):
        return
    if not is_sealed(Lab.objects.get(pk=1)) or not ReportVersion.objects.exists():
        return
    site = ClientSite.objects.filter(client=client, code="SOUTH", is_active=True).first()
    held = AnimalIdentifier.objects.filter(
        animal__client=client, value="840 003 123 456 701", is_active=True
    ).first()
    names = (examples.DESK, examples.ENTRANT, examples.PATHOLOGIST, examples.SUPERVISOR)
    people = {user.username: user for user in User.objects.filter(username__in=names)}
    now = timezone.now()
    second = previous(previous(laboratory_date(now).replace(day=1)))
    try:
        with transaction.atomic():
            if not site or not held or len(people) != len(names):
                raise examples._LeftOut
            accounts = [people[name] for name in names]
            for month, reference in zip((previous(second), second), REFERENCES, strict=True):
                _submission(client, site, held.animal, accounts, month, reference)
            close_months(now=now)
    except examples._LeftOut, review_seed._LeftOut, ValidationError, PermissionDenied:
        if ctx.stdout is not None:
            ctx.stdout.write(
                "Left out both monthly indicator examples. Check the dairy, its SOUTH premises, "
                "its animal and the test and specimen catalog."
            )
