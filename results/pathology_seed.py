"""A synthetic assigned case waiting on another section. The existing narrative stays unassigned."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.models import Priority
from accessions.orders import order_tests
from accessions.specimen_models import Decision
from accessions.specimens import add_specimen
from accounts.models import User
from catalog.demo_methods import example_revision
from catalog.lab_tests import add_component, create_test
from catalog.models import Coolant, ResultKind, Section
from catalog.services import create_specimen_type

from .case_selectors import BODY_CODE, opening_claim
from .cases import open_case
from .pathology_assignments import assign_case, assignment_claim

REASON = "Invented case for the Pathologist dashboard demonstration."
CODE = "DEMO-CASE"


def seed_pathology(ctx, *, supervisor, entrant):
    accession = ctx.created.get("accessions", {}).get("stat")
    if accession is None or not ctx.created.get("catalog"):
        return
    desk = User.objects.filter(username="demo_client_services").first()
    pathologist = User.objects.filter(username="demo_pathologist").first()
    section = Section.objects.filter(code="HISTO", is_active=True).first()
    subject = accession.subjects.select_related("species").first()
    if desk is None or pathologist is None or section is None or subject is None:
        return
    try:
        with transaction.atomic():
            kind = create_specimen_type(
                actor=supervisor,
                code=BODY_CODE,
                name="Body",
                coolant=Coolant.AMBIENT,
                divisible=True,
                reason=REASON,
            )
            specimen = add_specimen(
                actor=desk,
                accession_id=accession.pk,
                subject=subject.pk,
                specimen_type=kind.pk,
                type_shown=kind.name,
                coolant_state="none",
                decision=Decision.ACCEPTED,
                is_demonstration=True,
            )
            test = create_test(
                actor=supervisor,
                code=CODE,
                name="Demonstration necropsy case",
                section=section,
                species=[subject.species],
                specimen_types=[kind],
                reason=REASON,
            )
            add_component(
                actor=supervisor,
                test_id=test.pk,
                code="GROSS",
                name="Gross findings",
                kind=ResultKind.TEXT,
                reason=REASON,
            )
            (order,) = order_tests(
                actor=entrant,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                tests=[test.pk],
                revisions_shown={test.pk: example_revision(ctx, test, supervisor)},
                priority=Priority.STAT,
            )
            order.refresh_from_db()
            case = open_case(
                actor=entrant,
                order_id=order.pk,
                shown=opening_claim(entrant, order),
                gross="Invented wording from a supplied demonstration record.",
                demo=True,
            )
            current = case.order
            current.refresh_from_db()
            assign_case(
                actor=supervisor,
                order_id=current.pk,
                pathologist_id=pathologist.pk,
                shown=assignment_claim(supervisor, current, None),
            )
    except ValidationError, PermissionDenied:
        if ctx.stdout is not None:
            ctx.stdout.write("Left out the demonstration case because its settings differ.")
