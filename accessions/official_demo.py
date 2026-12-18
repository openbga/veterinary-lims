"""Opt-in paperwork example for a freshly seeded, synthetic demonstration database.

The caller supplies the example window. Neither setup_lab nor seed_demo sets a policy.
"""

from django.core.exceptions import PermissionDenied
from django.db import transaction

from accounts.models import User
from catalog.demo_methods import approve_example
from catalog.lab_tests import add_component, create_test
from catalog.models import Section
from core.demo import is_sealed
from core.models import Lab

from .official import record_official_form
from .official_models import OfficialDeclaration
from .specimen_models import Specimen


@transaction.atomic
def seed_official_example(*, window_days):
    """Return a fictional declaration, keeping the default demonstration intact."""
    lab = Lab.objects.select_for_update().filter(pk=1).first()
    if lab is None or not is_sealed(lab):
        raise PermissionDenied(
            "The example is only available in the sealed demonstration laboratory."
        )
    specimen = Specimen.objects.select_related("accession", "specimen_type").get(
        accession__client_reference="CAH-8821",
        specimen_type__code="SERUM",
        is_demonstration=True,
        parent_id__isnull=True,
    )
    existing = OfficialDeclaration.objects.filter(
        subject_id=specimen.subject_id, test__code="DEMO-FORM", replacement__isnull=True
    ).first()
    if existing:
        return existing
    supervisor = User.objects.get(username="demo_supervisor")
    example = create_test(
        actor=supervisor,
        code="DEMO-FORM",
        name="Example office record",
        section=Section.objects.get(code="CLINPATH"),
        specimen_types=[specimen.specimen_type],
        official_form={
            "number": "DEMO-7",
            "edition": "Example A",
            "max_days": window_days,
            "required_fields": ["description", "markings"],
        },
    )
    add_component(
        actor=supervisor,
        test_id=example.pk,
        code="ENTRY",
        name="Example entry",
        kind="text",
    )
    approve_example(example, supervisor)
    example.refresh_from_db()
    return record_official_form(
        actor=User.objects.get(username="demo_client_services"),
        accession_id=specimen.accession_id,
        expected_revision=specimen.accession.revision,
        subject_id=specimen.subject_id,
        test_id=example.pk,
        revision=example.current_revision.number,
        serial="DEMO-0009",
        drawn_on=specimen.collection_date,
        description="Gray coat",
        no_markings=True,
        reason="Fictional paperwork for the demonstration",
    )
