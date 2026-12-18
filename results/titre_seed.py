"""An invented reporting example for a fresh demonstration only, never laboratory defaults."""

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.orders import order_tests
from accessions.specimen_models import Specimen
from catalog.demo_methods import example_revision
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind, Section

from .services import Line, ShownClaim, save_results

CODE = "DEMO-TITRE"
REASON = "Demonstration seed with invented dilutions and species cutoffs."


def seed_titre(ctx, *, supervisor, entrant):
    """Keep one independent order open for changes on this run's first accession."""
    first = ctx.created.get("accessions", {}).get("first")
    if first is None or not ctx.created.get("catalog_tests"):
        return
    specimen = (
        Specimen.objects.filter(
            accession=first, parent__isnull=True, specimen_type__code="SERUM", is_demonstration=True
        )
        .select_related("specimen_type", "subject__species")
        .first()
    )
    section = Section.objects.filter(code="SEROLOGY", is_active=True).first()
    if not specimen or not section or specimen.subject.species.code != "DOG":
        return
    try:
        with transaction.atomic():
            test = create_test(
                actor=supervisor,
                code=CODE,
                name="Demonstration titre",
                section=section,
                specimen_types=[specimen.specimen_type],
                species=[specimen.subject.species],
                reason=REASON,
            )
            component = add_component(
                actor=supervisor,
                test_id=test.pk,
                code="ENDPOINT",
                name="Reported titre",
                kind=ResultKind.TITRE,
                titre_series="1:11 1:37 1:83 1:141",
                titre_cutoffs="DOG 1:11 1:83",
                titre_demo=True,
                reason=REASON,
            )
            (order,) = order_tests(
                actor=entrant,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[test.pk],
                revisions_shown={test.pk: example_revision(ctx, test, supervisor)},
            )
            save_results(
                actor=entrant,
                order_id=order.pk,
                expected_revision=order.revision,
                lines={component.pk: Line(value="1:37")},
                shown=ShownClaim({}, {}),
                demo=True,
            )
    except ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the demonstration titre because its settings differ.")
