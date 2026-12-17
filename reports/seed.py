"""Demonstration seed for released reports (core.seeding runs it after results), written through
the services of every step, as the demonstration's own accounts.

Records, once, when the earlier seeds created organizations and accessions in this run and no
report version exists:

- a recheck of the practice's dog, received five days before the seed runs and collected that
  day (by client services): its serum and feces accepted (by the technologist), bile acids
  ordered on the serum and a fecal flotation on the feces; the bile acids entered by the
  technologist (both numbers in µmol/L), marked complete and accepted by the demonstration's
  pathologist; then the preliminary report R1 released by the pathologist, with the flotation
  pending; then the flotation entered, marked complete and accepted, and the final report R2
  released by the supervisor, naming R1 as the version it replaces. Neither test is one the
  earlier seeds order, so their examples read as they did.

- the dairy farm's own submission from its NORTH premises, received three days before the seed
  runs: a cow's serum and feces accepted, a BVDV PCR (reviewed) and a fecal flotation (still to
  do). The supervisor corrects the farm's reference and reopens a note reported in R1. The
  technologist changes just that note. An independent review and amended preliminary report R2
  follow. The farm's portal account, narrowed to NORTH, can read both versions.

- one group submission with a final report at the same farm site (reports.group_seed).

The practice's first accession is left as the earlier seeds leave it: its chemistry profile is
reviewed and no version reports it, so the Accessions list's filter Reviewed, not yet released
shows it, and its heartworm antigen still waits for review.

Every value is invented and saved as a demonstration value: each page and each PDF that prints
one says so. Each example stands or falls whole in its own savepoint: one whose organization or
animal is missing, whose test or unit reads otherwise, or which the laboratory's configuration
refuses at any step is left out and counted. The accession is received in the past, whatever the
hour and the zone, and nothing is dated in the future.
"""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.order_models import OrderedTest
from accessions.orders import order_tests
from accessions.services import receive_accession
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen
from accounts.models import User
from animals.models import Animal
from catalog.models import SpecimenType, Test
from clients.models import ClientSite
from results import seed as results_seed
from results.models import Review
from results.reviews import ReviewClaim, received_of, review_order
from results.services import complete_order, save_results

from . import group_seed
from .amendments import open_amendment, proposal
from .content import content_sha256, read_accession
from .models import ReportVersion
from .services import ReleaseClaim, release_report

DESK = "demo_client_services"
ENTRANT = "demo_technologist"
PATHOLOGIST = "demo_pathologist"
SUPERVISOR = "demo_supervisor"
# Both numbers in µmol/L, as the bile acids test's lines read.
BILE_ACIDS = {"PRE": ("6.8", "µmol/L"), "POST": ("41.5", "µmol/L")}
FLOTATION = {
    "OVA": ("choice", "NONE"),
    "ORGANISMS": ("Demonstration seed: no parasites seen on flotation.", None),
}


class _LeftOut(Exception):
    """Something the example needs is missing or reads otherwise."""


def _receive(desk, client):
    received = timezone.now().replace(second=0, microsecond=0) - datetime.timedelta(days=5)
    animal = Animal.objects.filter(client=client, name="Biscuit").order_by("number").first()
    site = ClientSite.objects.filter(client=client, code="MAIN").first()
    if animal is None or site is None:
        raise _LeftOut
    return receive_accession(
        actor=desk,
        submitter_id=client.pk,
        submitter_site=site,
        owner_name="Sam Example",
        client_reference="CAH-8904",
        purpose="diagnostic",
        collected_on=laboratory_date(received),
        received_at=received,
        route="courier",
        history="Recheck after two weeks of treatment; eating well, no vomiting since.",
        animals=[animal],
    )


def _specimen(entrant, accession, type_code):
    specimen_type = SpecimenType.objects.filter(code=type_code).first()
    if specimen_type is None:
        raise _LeftOut
    add_specimen(
        actor=entrant,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=specimen_type.pk,
        type_shown=specimen_type.name,
        coolant_state="cold",
        decision="accepted",
        is_demonstration=True,  # marked as every seeded specimen is (accessions.specimen_seed)
    )
    return Specimen.objects.filter(accession=accession).order_by("-sequence").first()


def _order(desk, specimen, code):
    test = Test.objects.filter(code=code).select_related("current_revision").first()
    if test is None or test.current_revision is None:
        raise _LeftOut
    (order,) = order_tests(
        actor=desk,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        tests=[test.pk],
        revisions_shown={test.pk: test.current_revision.number},
    )
    return order


def _finish(order, values, entrant, reviewer, *, reason=""):
    """Enter `values` on `order` as demonstration values, mark it complete and accept it."""
    order = OrderedTest.objects.select_related("test_revision").get(pk=order.pk)
    try:
        lines, shown = results_seed._lines(order, values)
    except results_seed._LeftOut:
        raise _LeftOut from None
    save_results(
        actor=entrant,
        order_id=order.pk,
        expected_revision=order.revision,
        lines=lines,
        shown=shown,
        reason=reason,
        demo=True,
    )
    complete_order(
        actor=entrant,
        order_id=order.pk,
        expected_revision=OrderedTest.objects.get(pk=order.pk).revision,
    )
    order = OrderedTest.objects.select_related("accession", "specimen").get(pk=order.pk)
    review_order(
        actor=reviewer,
        order_id=order.pk,
        expected_revision=order.revision,
        shown=ReviewClaim(
            accession=order.accession.revision,
            specimen=order.specimen.revision,
            received=received_of(order.specimen).revision,
            comment=0,
        ),
        decision="accepted",
    )


def _release(actor, accession):
    """Release the accession's next version as a release page drawn now would."""
    reading = read_accession(accession.pk)
    versions = ReportVersion.objects.filter(accession_id=accession.pk).count()
    return release_report(
        actor=actor,
        accession_id=accession.pk,
        shown=ReleaseClaim(content_sha256(reading.content), versions),
    )


def _recheck(ctx, accounts):
    client = (ctx.created.get("clients") or {}).get("EXCAH")
    if client is None:
        raise _LeftOut
    accession = _receive(accounts[DESK], client)
    serum = _specimen(accounts[ENTRANT], accession, "SERUM")
    feces = _specimen(accounts[ENTRANT], accession, "FECES")
    bile_acids = _order(accounts[DESK], serum, "BILE-ACIDS")
    flotation = _order(accounts[DESK], feces, "FEC-FLOT")
    _finish(bile_acids, BILE_ACIDS, accounts[ENTRANT], accounts[PATHOLOGIST])
    _release(accounts[PATHOLOGIST], accession)  # R1, preliminary: the flotation is pending
    _finish(flotation, FLOTATION, accounts[ENTRANT], accounts[PATHOLOGIST])
    _release(accounts[SUPERVISOR], accession)  # R2, final, replacing R1
    return accession


BVDV = {
    "BVDV": ("choice", "ND"),
    "BVDV-NOTE": ("Demonstration seed: no BVDV RNA detected in this sample.", None),
}


def _dairy(ctx, accounts):
    """The dairy farm's own submission from its NORTH premises, three days before the seed runs:
    a cow's serum (BVDV PCR, reviewed) and feces (a fecal flotation still to do), with R1
    preliminary. The farm's portal account, narrowed to NORTH, sees it with a new report and
    work at the laboratory."""
    from animals.models import AnimalIdentifier

    client = (ctx.created.get("clients") or {}).get("EXDAIRY")
    if client is None:
        raise _LeftOut
    site = ClientSite.objects.filter(
        client=client, code="NORTH", kind=ClientSite.Kind.PREMISES, is_active=True
    ).first()
    held = AnimalIdentifier.objects.filter(
        animal__client=client, value="840 003 123 456 701", is_active=True
    ).first()
    if site is None or held is None:
        raise _LeftOut
    received = timezone.now().replace(second=0, microsecond=0) - datetime.timedelta(days=3)
    accession = receive_accession(
        actor=accounts[DESK],
        submitter_id=client.pk,
        submitter_site=site,
        client_reference="DF-0921",
        purpose="diagnostic",
        collected_on=laboratory_date(received),
        received_at=received,
        route="courier",
        history="Screening before the cow joins the milking herd.",
        animals=[held.animal],
    )
    serum = _specimen(accounts[ENTRANT], accession, "SERUM")
    feces = _specimen(accounts[ENTRANT], accession, "FECES")
    pcr = _order(accounts[DESK], serum, "BVDV-PCR")
    _order(accounts[DESK], feces, "FEC-FLOT")  # still to do: the report is preliminary
    _finish(pcr, BVDV, accounts[ENTRANT], accounts[PATHOLOGIST])
    _release(accounts[PATHOLOGIST], accession)  # R1, preliminary
    page = proposal(accession.pk)
    note = pcr.results.get(component__code="BVDV-NOTE")
    open_amendment(
        actor=accounts[SUPERVISOR],
        accession_id=accession.pk,
        shown=page.claim,
        reason="The farm confirmed typing errors in its reference and the note.",
        results=[note.pk],
        details={"client_reference": "DF-0912"},
    )
    _finish(
        pcr,
        {"BVDV-NOTE": ("Demonstration note checked against the signed submission.", None)},
        accounts[ENTRANT],
        accounts[PATHOLOGIST],
        reason="Corrected the note against the signed submission.",
    )
    _release(accounts[PATHOLOGIST], accession)  # R2, amended and still preliminary
    accession.refresh_from_db()
    return accession


def seed_records(ctx):
    """The report examples, each in its own savepoint. Returns how many were left out."""
    if not ctx.created.get("clients") or not ctx.created.get("accessions"):
        return 0
    if ReportVersion.objects.exists() or not Review.objects.exists():
        return 0
    names = (DESK, ENTRANT, PATHOLOGIST, SUPERVISOR)
    accounts = {account.username: account for account in User.objects.filter(username__in=names)}
    if len(accounts) < len(names):
        return 0
    left_out = 0
    for example in (_recheck, _dairy, group_seed.example):
        try:
            with transaction.atomic():
                example(ctx, accounts)
        except _LeftOut, ValidationError, PermissionDenied:
            left_out += 1
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example report{'s' if left_out != 1 else ''} whose "
            "organization, animal or test is missing, or which the laboratory's configuration "
            "refuses; each is left out whole."
        )
    return left_out


def seed_setup(ctx):
    """Reports need no configuration of their own."""
