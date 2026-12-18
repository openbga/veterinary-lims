"""An invented ratio on a fresh demonstration order, left open for correction."""

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.orders import order_tests
from accessions.specimen_models import Specimen
from catalog.demo_methods import example_revision
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind, Section

from .services import Line, ShownClaim, save_results

CODE = "DEMO-CALC"
REASON = "Demonstration seed with invented numbers and a rounding example."


def seed_calculation(ctx, *, supervisor, entrant):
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
    section = Section.objects.filter(code="CLINPATH", is_active=True).first()
    if not specimen or not section or specimen.subject.species.code != "DOG":
        return
    try:
        with transaction.atomic():
            test = create_test(
                actor=supervisor,
                code=CODE,
                name="Demonstration calculation",
                section=section,
                specimen_types=[specimen.specimen_type],
                species=[specimen.subject.species],
                reason=REASON,
            )

            def number(code, name, **settings):
                return add_component(
                    actor=supervisor,
                    test_id=test.pk,
                    code=code,
                    name=name,
                    kind=ResultKind.NUMERIC,
                    decimals=2,
                    reason=REASON,
                    **settings,
                )

            part = number("PART", "Example part")
            total = number("TOTAL", "Example total")
            number(
                "SHARE",
                "Example share",
                operation="ratio",
                first_input=part,
                second_input=total,
                rounding="half_even",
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
                lines={part.pk: Line(value="5.00"), total.pk: Line(value="8.00")},
                shown=ShownClaim({}, {}),
                demo=True,
            )
    except ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the demonstration calculation because its settings differ.")
