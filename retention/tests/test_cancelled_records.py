"""Cancellation preserves past location history and closes it to further writes."""

from functools import partial

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accessions.services import cancel_accession
from accessions.tests.test_order_concurrency import race
from core.models import AuditEvent
from retention.models import Event, Kind
from retention.tests.conftest import event, facts


def cancel(actor, accession):
    accession.refresh_from_db()
    return cancel_accession(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Duplicate reference",
    )


def test_cancelled_history_refuses_direct_entries_and_corrections(sup, tech, specimen, accession):
    when = timezone.now()
    previous = event(tech, specimen, Kind.LOCATION, occurred_at=when, location="REF-A")
    cancel(sup, accession)
    before = AuditEvent.objects.count()
    for kind, reason, target in (
        (Kind.LOCATION, "", None),
        (Kind.CORRECTION, "Transposed reference", previous),
    ):
        with pytest.raises(ValidationError, match="cancelled"):
            event(sup, specimen, kind, occurred_at=when, location="REF-B", reason=reason)
        with pytest.raises(IntegrityError, match="specimen history"), transaction.atomic():
            Event.objects.create(
                specimen=specimen,
                kind=kind,
                occurred_at=when,
                location="REF-B",
                recorded_by=sup,
                recorded_at=when,
                reason=reason,
                corrects=target,
            )
    assert AuditEvent.objects.count() == before
    assert Event.objects.get() == previous
    assert facts(specimen).specimen.location_ref == "REF-A"


@pytest.mark.django_db(transaction=True)
def test_direct_entry_waits_for_cancellation_then_refuses(cs, tech, accession, specimen):
    when = timezone.now()

    def insert():
        with pytest.raises(IntegrityError, match="specimen history"), transaction.atomic():
            Event.objects.create(
                specimen=specimen,
                kind=Kind.LOCATION,
                occurred_at=when,
                location="REF-A",
                recorded_by=tech,
                recorded_at=when,
            )

    race(partial(cancel, cs, accession), insert)
    assert not Event.objects.exists()
    assert not AuditEvent.objects.filter(action__startswith="retention.").exists()
