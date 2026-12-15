"""Demonstration seed for ordered tests (core.seeding, through accessions.seed), written through
accessions.orders.

Records: tests ordered on the accepted specimens the specimens seed recorded in the same run, across
three sections. The practice's dog: a chemistry profile and a heartworm antigen on its serum,
ordered together as the demonstration's canine wellness screen (catalog.demo_panels; each on its
own when the panel is missing or refused), and a urinalysis on its urine, asked for by the
submitter. The STAT cat: a STAT complete blood count on its whole blood (accepted with a
deviation). The dairy cow: a BVDV PCR on its serum, and one on its milk, which the catalog does not
offer for milk, ordered by the laboratory with its reason. The agency's calf: a BVDV PCR cancelled
with a reason. Nothing is ordered on the rejected feces, the undecided plasma or the cancelled
duplicate. Each example stands or falls whole in its own savepoint, the withdrawn one with its
cancellation. Every wording is invented.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from catalog.demo_panels import WELLNESS
from catalog.models import Panel, Test

from .orders import cancel_order, order_panel, order_tests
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


def seed_order(actor, specimen, test_code, then=None, **values):
    """Order one example test in its own savepoint, with what `then` does to the order (cancel
    it) in the same savepoint: the order, or None when its accession, specimen or test is missing
    or the laboratory's configuration refuses either step, which leaves nothing of it behind."""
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
            if then is not None:
                order = then(order)
    except ValidationError:
        return None
    return order


def seed_panel_order(actor, specimen, panel_code, **values):
    """Order every test of one example panel in its own savepoint: the orders, or None when the
    specimen, the panel or one of its tests is missing or the laboratory's configuration refuses
    the panel, which leaves nothing of it behind."""
    panel = Panel.objects.filter(code=panel_code).select_related("current_revision").first()
    if specimen is None or panel is None or panel.current_revision is None:
        return None
    tests = Test.objects.filter(pk__in=panel.current_revision.test_ids).select_related(
        "current_revision"
    )
    shown = {test.pk: test.current_revision.number for test in tests if test.current_revision}
    try:
        with transaction.atomic():
            return order_panel(
                actor=actor,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                panel=panel.pk,
                panel_revision_shown=panel.current_revision.number,
                revisions_shown=shown,
                **values,
            )
    except ValidationError:
        return None


def seed_orders(ctx, accessions):
    """Order the example tests on the specimens of `accessions` (the accessions seed's, by name;
    None for one it left out)."""
    desk = User.objects.filter(username="demo_client_services").first()
    technologist = User.objects.filter(username="demo_technologist").first()
    if desk is None or technologist is None:
        return

    def withdraw(order):
        return cancel_order(
            actor=desk, order_id=order.pk, expected_revision=order.revision, reason=WITHDRAWN
        )

    first, stat = accessions.get("first"), accessions.get("stat")
    herd, survey = accessions.get("herd"), accessions.get("survey")
    serum = _specimen(first, "SERUM")
    wellness = seed_panel_order(desk, serum, WELLNESS)
    # The panel's two tests on their own when the panel is missing or refused.
    singly = (
        []
        if wellness
        else [(desk, first, "SERUM", "CHEM", {}), (desk, first, "SERUM", "HW-AG", {})]
    )
    examples = [
        *singly,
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
        (desk, survey, "SERUM", "BVDV-PCR", {"then": withdraw}),
    ]
    placed = [
        seed_order(actor, _specimen(accession, type_code), test_code, **values)
        for actor, accession, type_code, test_code, values in examples
    ]
    left_out = placed.count(None)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example order{'s' if left_out != 1 else ''} whose specimen or "
            "test is missing or which the laboratory's configuration refuses."
        )
