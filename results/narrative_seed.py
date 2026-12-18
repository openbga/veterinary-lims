"""Invented wording on an open example. The seed never acts as a signer."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.orders import order_tests
from accessions.specimen_models import TESTABLE, Specimen
from accounts.models import User
from catalog.demo_methods import example_revision
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind, Section

from .narrative import Narrative, PrintMode
from .narrative_snippets import save_snippet
from .order_image_seed import seed_images
from .services import Line, ShownClaim, save_results

CODE = "DEMO-NARR"
REASON = "Demonstration seed with invented narrative sections."


def seed_narrative(ctx, *, supervisor, entrant):
    first = ctx.created.get("accessions", {}).get("first")
    if first is None or not ctx.created.get("catalog_tests"):
        return
    specimen = (
        Specimen.objects.filter(accession=first, parent__isnull=True, is_demonstration=True)
        .filter(decision__in=TESTABLE)
        .select_related("specimen_type", "subject__species")
        .first()
    )
    section = Section.objects.filter(code="HISTO", is_active=True).first()
    if not specimen or not section:
        return
    try:
        with transaction.atomic():
            test = create_test(
                actor=supervisor,
                code=CODE,
                name="Demonstration pathology report",
                section=section,
                specimen_types=[specimen.specimen_type],
                species=[specimen.subject.species],
                reason=REASON,
            )
            component = add_component(
                actor=supervisor,
                test_id=test.pk,
                code="NARRATIVE",
                name="Narrative findings",
                kind=ResultKind.NARRATIVE,
                reason=REASON,
            )
            (order,) = order_tests(
                actor=entrant,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[test.pk],
                revisions_shown={test.pk: example_revision(ctx, test, supervisor)},
            )
            example = Narrative(
                gross="Example gross description from the supplied record.",
                microscopic="Example microscopic description from the supplied record.",
                diagnoses="Example finding A\nExample finding B",
                comment="Invented wording for a demonstration.",
                print_mode=PrintMode.FULL,
            )
            save_results(
                actor=entrant,
                order_id=order.pk,
                expected_revision=order.revision,
                lines={component.pk: Line(value=example)},
                shown=ShownClaim({}, {}),
                demo=True,
            )
            seed_images(order, entrant)
            for user in User.objects.filter(username__in=("demo_pathologist", "demo_admin")):
                save_snippet(
                    actor=user,
                    title="Example wording",
                    text="The supplied record includes a separate summary.",
                )
    except ValidationError, PermissionDenied:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the demonstration narrative because its settings differ.")
