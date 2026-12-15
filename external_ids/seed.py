"""Demonstration seed for identifiers of other systems (core.seeding), written through
external_ids.services.

Systems: the other systems of the demonstration's organizations, added by the demonstration's
supervisor in the run that seeds the organizations (a fresh demonstration, in the records phase,
after them), when the laboratory has none: the hospital's visit and patient numbers, the state
agency's record numbers, a referral laboratory's accession numbers, and the mixed clinic's paper
requisition numbers, retired. Each in its own savepoint; one refused is left out, and nothing
already there is changed.

Records: identifiers on the accessions, animals and specimens the accessions and animals seeds
made in the same run, added by client services: the hospital's visit numbers on its two
accessions (one typed with two digits swapped and corrected, so the history keeps the first value
and the reason), its patient numbers on its two animals, the agency's record number on its
survey, and the referral laboratory's number on the survey's specimen, after it was first put on
the accession and ended there. Each identifier stands or falls alone in its own savepoint. Every
organization, system and number is invented: each system's name says Example, and each
identifier is added as a demonstration value, marked as one wherever it is shown, whatever its
system is later renamed to.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.models import Accession, Status
from accounts.models import User
from animals.models import Animal

from .models import ExternalIdentifier, ExternalSystem, RecordKind
from .services import (
    add_identifier,
    correct_identifier,
    create_system,
    end_identifier,
    update_system,
)

REASON = "Demonstration seed"
# (code, name, scheme)
DEMO_SYSTEMS = (
    ("CAH-VISIT", "Example Companion Animal Hospital", "Visit number"),
    ("CAH-PATIENT", "Example Companion Animal Hospital", "Patient number"),
    ("STATE-AH", "Example State Animal Health Agency", "Record number"),
    ("REF-LAB", "Example Referral Laboratory", "Accession number"),
    ("MAC-REQ", "Example Mixed Animal Clinic", "Paper requisition number"),
)
RETIRED = {"MAC-REQ": "Demonstration seed: the clinic stopped using paper requisitions"}


def seed_setup(ctx):
    """Nothing: the systems name the demonstration's organizations, so seed_records adds them
    after those (core.seeding runs every setup before any records)."""


def _seed_systems(ctx):
    """Add the demonstration's systems once: in the run that seeds the organizations (a fresh
    demonstration), when the laboratory keeps none. A demonstration seeded before this release
    gets them at its next reset. Returns them by code."""
    if not ctx.created.get("clients") or ExternalSystem.objects.exists():
        return {}
    actor = User.objects.filter(username="demo_supervisor").first()
    if actor is None:
        return {}
    created, left_out = {}, 0
    for code, name, scheme in DEMO_SYSTEMS:
        try:
            with transaction.atomic():
                system = create_system(
                    actor=actor, code=code, name=name, scheme=scheme, reason=REASON
                )
                if code in RETIRED:
                    system = update_system(
                        actor=actor,
                        system_id=system.pk,
                        expected_revision=system.revision,
                        reason=RETIRED[code],
                        is_active=False,
                    )
        except ValidationError:
            left_out += 1
            continue
        created[code] = system
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example system{'s' if left_out != 1 else ''} of other "
            "identifiers the laboratory's own list refuses."
        )
    return created


def _accession(reference):
    return (
        Accession.objects.filter(client_reference=reference)
        .exclude(status=Status.CANCELLED)
        .order_by("pk")
        .first()
    )


def _animal(account, name):
    return Animal.objects.filter(client__account_number=account, name=name).order_by("pk").first()


def _first_specimen(accession):
    """The accession's first received specimen: a derived specimen (an aliquot) also holds place 1
    under its parent, and the referral laboratory's number is the received specimen's."""
    if accession is None:
        return None
    return accession.specimens.filter(parent__isnull=True).order_by("sequence").first()


def _add(actor, systems, record, kind, code, value):
    """Add one example identifier in its own savepoint: the identifier, or None when its record
    or system is missing or the laboratory's records refuse it, which leaves nothing behind."""
    system = systems.get(code)
    if record is None or system is None:
        return None
    try:
        with transaction.atomic():
            return add_identifier(
                actor=actor,
                kind=kind,
                record_id=record.pk,
                system=system.pk,
                value=value,
                system_shown=str(system),
                demonstration=True,
            )
    except ValidationError:
        return None


def _then(change, **values):
    """Correct or end an example identifier in its own savepoint: True when done."""
    try:
        with transaction.atomic():
            change(**values)
    except ValidationError:
        return False
    return True


def seed_records(ctx):
    """Add the demonstration's systems and then the example identifiers once, in the run that
    seeds the organizations, when the laboratory keeps no system and no identifier exists."""
    systems = _seed_systems(ctx)
    ctx.created["external_ids"] = systems
    if not systems or ExternalIdentifier.objects.exists():
        return
    actor = User.objects.filter(username="demo_client_services").first()
    if actor is None:
        return
    first, stat, survey = _accession("CAH-8821"), _accession("CAH-8830"), _accession("SURV-26-031")
    accession, animal, specimen = RecordKind.ACCESSION, RecordKind.ANIMAL, RecordKind.SPECIMEN
    outcomes = []  # True for each example step done, False for each left out
    visit = _add(actor, systems, first, accession, "CAH-VISIT", "V-20913")
    outcomes.append(visit is not None)
    if visit is not None:
        outcomes.append(
            _then(
                correct_identifier,
                actor=actor,
                identifier_id=visit.pk,
                expected_revision=visit.shown_revision,
                value="V-20931",
                reason="Demonstration seed: two digits were swapped; the form reads V-20931",
            )
        )
    examples = [
        (stat, accession, "CAH-VISIT", "V-20944"),
        (_animal("EXCAH", "Biscuit"), animal, "CAH-PATIENT", "P-4471"),
        (_animal("EXCAH", "Pepper"), animal, "CAH-PATIENT", "P-5102"),
        (survey, accession, "STATE-AH", "AH-26-0317"),
    ]
    outcomes += [_add(actor, systems, *example) is not None for example in examples]
    misplaced = _add(actor, systems, survey, accession, "REF-LAB", "RL-778120")
    outcomes.append(misplaced is not None)
    if misplaced is not None:
        outcomes.append(
            _then(
                end_identifier,
                actor=actor,
                identifier_id=misplaced.pk,
                expected_revision=misplaced.shown_revision,
                reason="Demonstration seed: the referral laboratory's number is the specimen's, "
                "not the accession's",
            )
        )
    moved = _add(actor, systems, _first_specimen(survey), specimen, "REF-LAB", "RL-778120")
    outcomes.append(moved is not None)
    left_out = outcomes.count(False)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example identifier change{'s' if left_out != 1 else ''} whose "
            "record or system is missing or which the laboratory's records refuse."
        )
