"""Check what the label decision signs, including the immutable identifiers in the preview."""

import pytest
from django.core.exceptions import ValidationError

from accessions.specimen_selectors import accession_specimens
from core.models import AuditEvent
from labels.content import content
from labels.models import LabelPrint
from labels.services import NONE_CHOSEN, print_labels, text_digest
from labels.tests.conftest import *  # noqa: F403

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("entity", "field", "new"),
    [
        ("animal", "number", "AN-000987"),
        ("animal", "name", "Clover"),
        ("specimen_type", "code", "SYN"),
        ("specimen_type", "name", "Synthetic serum"),
    ],
)
def test_claim_digest_covers_each_recorded_preview_value(add, accession, entity, field, new):
    specimen = accession_specimens(accession).get(pk=add().pk)
    preview = content(specimen)
    before = text_digest(specimen, preview)
    # Isolate each recorded value from the rendered fallback. The number and code are
    # immutable on disk. Change only the in-memory object passed to the claim builder.
    record = specimen.subject.animal if entity == "animal" else specimen.specimen_type
    assert getattr(record, field) != new
    setattr(record, field, new)
    assert text_digest(specimen, preview) != before


@pytest.mark.parametrize("kind", [frozenset, iter])
def test_unlisted_specimen_collection_is_refused_without_printing(kind, add, accession, cs, claim):
    specimen = add()
    with pytest.raises(ValidationError) as rejected:
        print_labels(
            actor=cs,
            accession_id=accession.pk,
            specimens=kind([specimen.pk]),
            copies=1,
            shown=claim(accession),
        )
    assert rejected.value.message_dict == {"specimens": [NONE_CHOSEN]}
    assert not LabelPrint.objects.exists()
    assert not AuditEvent.objects.filter(action="labels.printed").exists()
