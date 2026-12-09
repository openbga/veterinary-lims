"""Demonstration seed for ordered tests (core.seeding, through accessions.seed), written through
accessions.orders.

Records: tests ordered on the accepted specimens the specimens seed recorded in the same run, across
three sections. The practice's dog: a chemistry profile and a heartworm antigen on its serum and a
urinalysis on its urine, asked for by the submitter. The STAT cat: a STAT complete blood count on
its whole blood (accepted with a deviation). The dairy cow: a BVDV PCR on its serum, and one on its
milk, which the catalog does not offer for milk, ordered by the laboratory with its reason. The
agency's calf: a BVDV PCR cancelled with a reason. Nothing is ordered on the rejected feces, the
undecided plasma or the cancelled duplicate. Each order stands or falls alone in its own savepoint.
Every wording is invented.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from catalog.models import Test

from .orders import cancel_order, order_tests
from .specimen_models import Specimen

OUTSIDE_REASON = (
    "Demonstration seed: the molecular section runs this herd's milk for BVDV screening alongside "
    "the serum; the catalog lists the PCR for blood and serum only."
)
WITHDRAWN = (
    "Demonstration seed: the agency withdrew the request, this calf was tested in last month's "
    "round."
)


def _specimen(accession, type_code):
    if accession is None:
        return None
    return (
        Specimen.objects.filter(accession_id=accession.pk, specimen_type__code=type_code)
        .order_by("sequence")
        .first()
    )


def _order(actor, accession, type_code, test_code, **values):
    """Order one example test in its own savepoint: the order, or None when its accession,
    specimen or test is missing or the laboratory's configuration refuses it, which leaves
    nothing of it behind."""
    specimen = _specimen(accession, type_code)
    test = Test.objects.filter(code=test_code).select_related("current_revision").first()
    if specimen is None or test is None or test.current_revision is None:
        return None
    try:
        with transaction.atomic():
            (order,) = order_tests(
                actor=actor,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[test.pk],
                revisions_shown={test.pk: test.current_revision.number},
                **values,
            )
    except ValidationError:
        return None
    return order


def seed_orders(ctx, accessions):
    """Order the example tests on the specimens of `accessions` (the accessions seed's, by name;
    None for one it left out)."""
    desk = User.objects.filter(username="demo_client_services").first()
    technologist = User.objects.filter(username="demo_technologist").first()
    if desk is None or technologist is None:
        return
    first, stat = accessions.get("first"), accessions.get("stat")
    herd, survey = accessions.get("herd"), accessions.get("survey")
    examples = [
        (desk, first, "SERUM", "CHEM", {}),
        (desk, first, "SERUM", "HW-AG", {}),
        (desk, first, "URINE", "UA", {}),
        (desk, stat, "WB-EDTA", "CBC", {"priority": "stat"}),
        (technologist, herd, "SERUM", "BVDV-PCR", {}),
        (
            technologist,
            herd,
            "MILK",
            "BVDV-PCR",
            {
                "requested_by": "laboratory",
                "outside_reason": OUTSIDE_REASON,
            },
        ),
        (desk, survey, "SERUM", "BVDV-PCR", {}),
    ]
    placed = [
        _order(actor, accession, *rest[:2], **rest[2]) for actor, accession, *rest in examples
    ]
    left_out = placed.count(None)
    withdrawn = placed[-1]
    if withdrawn is not None:
        try:
            with transaction.atomic():
                cancel_order(
                    actor=desk,
                    order_id=withdrawn.pk,
                    expected_revision=withdrawn.revision,
                    reason=WITHDRAWN,
                )
        except ValidationError:
            left_out += 1
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example order{'s' if left_out != 1 else ''} whose specimen or "
            "test is missing or which the laboratory's configuration refuses."
        )
