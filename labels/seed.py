"""Demonstration seed for specimen labels (core.seeding), written through labels.services.

Setup: nothing. The label size is the laboratory's configuration, which the seed never sets: the
demonstration prints at the default, 2 x 1 inches.

Records: labels printed for the accessions the accessions seed received in the same run, each in
its own savepoint: client services prints one label for each specimen of the practice's dog, the
technologist reprints two labels of its serum (one for each aliquot tube), and client services
prints the dairy herd's specimens, which leaves out the heifer's rejected feces (a rejected
specimen takes no label). A print the laboratory's configuration refuses (a label size too small)
is left out, and the seed says how many.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.specimen_models import Decision
from accessions.specimen_selectors import accession_specimens
from accounts.models import User

from .services import label_settings, print_claim, print_labels


def seed_setup(ctx):
    """Nothing: the seed never sets the laboratory's label size."""


def _print(actor, accession, *, copies=1, only=None):
    """Print one example in its own savepoint: True when printed, False when the accession or its
    specimens are missing or the laboratory's configuration refuses it."""
    if actor is None or accession is None:
        return False
    specimens = list(accession_specimens(accession))
    chosen = [
        specimen
        for specimen in specimens
        if specimen.decision != Decision.REJECTED
        and (only is None or specimen.specimen_type.code == only)
    ]
    if not chosen:
        return False
    try:
        with transaction.atomic():
            print_labels(
                actor=actor,
                accession_id=accession.pk,
                specimens=[specimen.pk for specimen in chosen],
                copies=copies,
                shown=print_claim(accession, specimens, label_settings()),
            )
    except ValidationError:
        return False
    return True


def seed_records(ctx):
    """Print the example labels once, when the accessions seed received its accessions in this
    run."""
    accessions = ctx.created.get("accessions")
    if not accessions:
        return
    recorder = User.objects.filter(username="demo_client_services").first()
    technologist = User.objects.filter(username="demo_technologist").first()
    examples = [
        (recorder, accessions.get("first"), {}),
        (technologist, accessions.get("first"), {"copies": 2, "only": "SERUM"}),
        (recorder, accessions.get("herd"), {}),
    ]
    left_out = sum(not _print(actor, accession, **values) for actor, accession, values in examples)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example label print{'s' if left_out != 1 else ''} whose "
            "accession or specimens are missing or which the laboratory's label size refuses."
        )
