"""An opt-in example on the sealed, synthetic seed only. No default policy or dates."""

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from core.demo import is_sealed
from core.models import Lab

from . import selectors, services
from .models import Kind


@transaction.atomic
def example(*, days, positive_days, positive, occurred_at):
    """Return one reviewed example from the demonstration's existing final report."""
    lab = Lab.objects.filter(pk=1).first()
    if not lab or not is_sealed(lab):
        raise ValidationError("The retention example requires a sealed demonstration laboratory.")
    supervisor = User.objects.get(username="demo_supervisor")
    specimen = selectors.specimens().get(
        accession__client_reference="CAH-8904", parent__isnull=True, sequence=1
    )
    initial = selectors.read(specimen)
    if (
        initial.event
        or initial.schedule
        or len(initial.orders) != 1
        or initial.orders[0].policy
        or not initial.released_on
    ):
        raise ValidationError("Use an unchanged demonstration record with no retention history.")
    order = initial.orders[0].order
    test = order.test
    services.set_class(
        actor=supervisor,
        test_id=test.pk,
        claim=selectors.class_claim(test, None),
        name="Demonstration class",
        days=days,
        positive_days=positive_days,
        reason="Synthetic example",
    )

    def fresh_claim(action):
        return selectors.read(selectors.specimens().get(pk=specimen.pk)).claim(action)

    services.record(
        actor=supervisor,
        specimen_id=specimen.pk,
        claim=fresh_claim(Kind.LOCATION),
        kind=Kind.LOCATION,
        location="DEMO-REF-7",
        occurred_at=occurred_at,
    )
    return services.review(
        actor=supervisor,
        specimen_id=specimen.pk,
        claim=fresh_claim("review"),
        classifications={order.pk: positive},
        reason="Synthetic example",
    )
