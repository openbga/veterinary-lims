"""Independent check (2026-12-10): an identifier's own page names a demonstration specimen with
its demonstration label wherever it shows it to a person (rule 24), its history included; the
audit payload keeps the plain identifier. Synthetic data only."""

import html as htmllib

import pytest
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.specimen_models import DerivedKind
from accessions.specimens import add_specimen
from core.models import AuditEvent
from external_ids.services import add_identifier

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("which", ["received", "derived"])
def test_the_identifier_history_names_a_demonstration_specimen_with_its_label(
    client, cs, accession, serum, visits, which
):
    root = add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
        is_demonstration=True,
    )
    record = root
    if which == "derived":
        record = add_derived_specimen(
            actor=cs,
            parent_id=root.pk,
            expected_revision=root.revision,
            kind=DerivedKind.ALIQUOT,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )
    held = add_identifier(
        actor=cs,
        kind="specimen",
        record_id=record.pk,
        system=visits.pk,
        value="DEMO-77",
        system_shown=str(visits),
    )
    event = AuditEvent.objects.get(action="external_identifier.added")
    assert event.after["record_label"] == f"Specimen {record.code}"  # plain in the payload
    client.force_login(cs)
    page = htmllib.unescape(
        client.get(reverse("external_ids:detail", args=[held.pk])).content.decode()
    )
    assert "Identifier added" in page
    entry = strip_tags(page[page.index("Identifier added") :][:1500])
    assert "DEMO-77 on Specimen" in entry
    assert f"DEMO-77 on Specimen {record.display_code}." in entry, entry
