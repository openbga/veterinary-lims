"""An open, invented administrative record on a fresh demonstration only."""

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.order_models import OrderedTest
from accessions.orders import order_tests
from catalog.choice_lists import add_choice_value, create_choice_list
from catalog.demo_methods import example_revision
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind

from .findings import NO_GROWTH
from .services import Line, ShownClaim, save_results

CODE = "DEMO-FIND"
REASON = "Demonstration seed with invented local codes and a supplied finding."


def _list(supervisor, code, name, entries):
    vocabulary = create_choice_list(actor=supervisor, code=code, name=name, reason=REASON)
    for key in entries:
        add_choice_value(
            actor=supervisor,
            choice_list_id=vocabulary.pk,
            code=key,
            label=f"Example {key}",
            reason=REASON,
        )
    return vocabulary


def seed_findings(ctx, *, supervisor, entrant):
    first = ctx.created.get("accessions", {}).get("first")
    if first is None or not ctx.created.get("catalog_tests"):
        return
    # Reuse the first demonstration order's existing scope.
    example = (
        OrderedTest.objects.filter(
            accession=first, specimen__parent__isnull=True, specimen__is_demonstration=True
        )
        .select_related("specimen__specimen_type", "specimen__subject__species", "test__section")
        .order_by("pk")
        .first()
    )
    if not example:
        return
    specimen = example.specimen
    try:
        with transaction.atomic():
            test = create_test(
                actor=supervisor,
                code=CODE,
                name="Demonstration supplied findings",
                section=example.test.section,
                specimen_types=[specimen.specimen_type],
                species=[specimen.subject.species],
                reason=REASON,
            )
            component = add_component(
                actor=supervisor,
                test_id=test.pk,
                code="FINDING",
                name="Supplied finding",
                kind=ResultKind.CULTURE,
                amount_list=_list(supervisor, "DEMO-AMT", "Example amounts", ("AX7", "AX8")),
                identification_list=_list(
                    supervisor, "DEMO-ID", "Example identifications", ("IX3", "IX4")
                ),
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
                lines={component.pk: Line(value=NO_GROWTH)},
                shown=ShownClaim({}, {}),
                demo=True,
            )
    except ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the supplied finding because the example settings differ.")
