"""Demonstration seed for specimens and rejection reasons (core.seeding, through accessions.seed),
written through accessions.specimens.

Setup: a few rejection reasons, added by the demonstration's supervisor in the run that seeds the
catalog, when the laboratory has none, each in its own savepoint; one refused is left out, and
nothing already there is changed.

Records: specimens on the accessions the accessions seed received in the same run, recorded by
client services and decided by the technologist: serum and urine accepted for the practice's dog;
whole blood accepted with a deviation for the STAT cat (an under-filled tube, the client consulted
and asking for testing to go ahead, with the statement for the report); serum and milk accepted for
the dairy cow and feces rejected for the heifer (the container leaked); serum collected the day
before the submission for the agency's calf; and a citrate plasma not decided yet beside the
accepted serum of the export horse. The cancelled duplicate takes none. Each specimen stands or
falls alone in its own savepoint. Every wording is invented.
"""

import datetime

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from catalog.models import SpecimenType

from .specimen_models import RejectionReason
from .specimens import add_specimen, create_rejection_reason

REASON = "Demonstration seed"
# (code, wording)
DEMO_REJECTION_REASONS = (
    ("LEAKED", "Container leaked in transit"),
    ("UNLABELLED", "Container not labelled"),
    ("WRONG-TUBE", "Wrong tube for the testing asked for"),
    ("HAEMOLYSED", "Too haemolysed to test"),
    ("QNS", "Not enough specimen to test"),
)


def seed_reasons(ctx):
    """Add the demonstration's rejection reasons once: in the run that seeds the catalog's
    specimen types (a fresh demonstration), when the laboratory has none. A demonstration seeded
    before this release gets them at its next reset."""
    if not ctx.created.get("catalog") or RejectionReason.objects.exists():
        return
    actor = User.objects.filter(username="demo_supervisor").first()
    if actor is None:
        return
    left_out = 0
    for code, label in DEMO_REJECTION_REASONS:
        if RejectionReason.objects.filter(code=code).exists():
            continue
        try:
            with transaction.atomic():
                create_rejection_reason(actor=actor, code=code, label=label, reason=REASON)
        except ValidationError:
            left_out += 1
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example rejection reason{'s' if left_out != 1 else ''} the "
            "laboratory's own list refuses."
        )


def _record(actor, accession, *, animal=0, type_code, **values):
    """Record one example specimen in its own savepoint: True when recorded, False when its
    accession, animal, type or reason is missing or the laboratory's configuration refuses it,
    which leaves nothing of it behind."""
    if accession is None:
        return False
    subjects = list(accession.subjects.order_by("sequence"))
    specimen_type = SpecimenType.objects.filter(code=type_code).first()
    if animal >= len(subjects) or specimen_type is None:
        return False
    reason_code = values.pop("reason_code", None)
    if reason_code is not None:
        reason = RejectionReason.objects.filter(code=reason_code, is_active=True).first()
        if reason is None:
            return False
        values.update(rejection_reason=reason.pk, reason_shown=reason.label)
    try:
        with transaction.atomic():
            add_specimen(
                actor=actor,
                accession_id=accession.pk,
                subject=subjects[animal].pk,
                specimen_type=specimen_type.pk,
                type_shown=specimen_type.name,
                is_demonstration=True,
                **values,
            )
    except ValidationError:
        return False
    return True


def seed_specimens(ctx, accessions):
    """Record the example specimens on `accessions` (the accessions seed's, by name; None for
    one it left out)."""
    recorder = User.objects.filter(username="demo_client_services").first()
    technologist = User.objects.filter(username="demo_technologist").first()
    if recorder is None or technologist is None:
        return
    first, stat = accessions.get("first"), accessions.get("stat")
    herd, survey, kept = accessions.get("herd"), accessions.get("survey"), accessions.get("kept")
    examples = [
        (recorder, first, {"type_code": "SERUM", "coolant_state": "cold", "decision": "accepted"}),
        (
            recorder,
            first,
            {"type_code": "URINE", "coolant_state": "cold", "decision": "accepted"},
        ),
        (
            technologist,
            stat,
            {
                "type_code": "WB-EDTA",
                "coolant_state": "cold",
                "decision": "deviation",
                "deviation": "Tube about one third full: the blood to EDTA ratio is low.",
                "client_consulted": True,
                "client_asked": True,
                "report_statement": "The tube was under-filled: the haematocrit and red cell "
                "indices may read low.",
            },
        ),
        (
            recorder,
            herd,
            {"type_code": "SERUM", "coolant_state": "cold", "decision": "accepted"},
        ),
        (
            recorder,
            herd,
            {"type_code": "MILK", "containers": 2, "coolant_state": "cold", "decision": "accepted"},
        ),
        (
            technologist,
            herd,
            {
                "animal": 1,
                "type_code": "FECES",
                "coolant_state": "warm",
                "container_problems": ["leaked"],
                "decision": "rejected",
                "reason_code": "LEAKED",
                "rejection_note": "Lid not closed; the cup arrived nearly empty. The practice was "
                "told to send a fresh sample.",
            },
        ),
        (
            recorder,
            survey,
            {
                "type_code": "SERUM",
                "coolant_state": "cold",
                "decision": "accepted",
                "collected_on": (survey.collected_on - datetime.timedelta(days=1))
                if survey is not None
                else None,
                "collected_shown": survey.collected_on if survey is not None else None,
            },
        ),
        (recorder, kept, {"type_code": "SERUM", "coolant_state": "none", "decision": "accepted"}),
        (recorder, kept, {"type_code": "PLASMA-CIT", "coolant_state": "dry_ice_gone"}),
    ]
    left_out = sum(not _record(actor, accession, **values) for actor, accession, values in examples)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example specimen{'s' if left_out != 1 else ''} whose accession, "
            "animal, specimen type or rejection reason is missing or which the laboratory's "
            "configuration refuses."
        )
