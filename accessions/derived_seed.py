"""Demonstration aliquots on the surveillance calf's serum, and an order on a portion of one."""

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User

from .days import laboratory_date
from .derived import add_derived_specimen
from .order_seed import seed_order
from .specimen_models import DerivedKind


def _aliquot(actor, parent, made_on):
    if actor is None or parent is None:
        return None
    try:
        with transaction.atomic():
            return add_derived_specimen(
                actor=actor,
                parent_id=parent.pk,
                expected_revision=parent.revision,
                kind=DerivedKind.ALIQUOT,
                specimen_type=parent.specimen_type_id,
                type_shown=parent.specimen_type.name,
                made_on=made_on,
                is_demonstration=True,
            )
    except ValidationError:
        return None


def seed_derived_specimens(ctx, accession):
    """Called once, after receiving this run's accessions. Keep each example independently."""
    actor = User.objects.filter(username="demo_technologist").first()
    source = made_on = None
    if accession is not None:
        source = (
            accession.specimens.filter(parent__isnull=True, specimen_type__code="SERUM")
            .select_related("specimen_type")
            .first()
        )
        made_on = laboratory_date(accession.received_at)
    first = _aliquot(actor, source, made_on)
    second = _aliquot(actor, source, made_on)
    nested = _aliquot(actor, first, made_on)
    left_out = (first, second, nested).count(None)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example derived specimen{'s' if left_out != 1 else ''} "
            "whose parent or recorder is unavailable or which the laboratory's configuration "
            "refuses."
        )
    order = seed_order(actor, nested, "BVDV-PCR", requested_by="laboratory")
    if order is None and ctx.stdout is not None:
        ctx.stdout.write(
            "Left out 1 example order on a derived specimen whose specimen or test is "
            "unavailable or which the laboratory's configuration refuses."
        )
