"""Fixtures of the specimen tests, on top of accessions/tests/conftest.py: specimen types, the
laboratory's rejection reasons, an open accession of the clinic's dog, and the staff who record,
correct and keep reasons."""

import pytest

from accessions.specimen_models import RejectionReason
from catalog.models import SpecimenType

RECORDERS = ("admin", "supervisor", "client_services", "technologist")
NOT_RECORDERS = ("pathologist", "billing")
CORRECTORS = ("admin", "supervisor", "client_services")
NOT_CORRECTORS = ("technologist", "pathologist", "billing")


@pytest.fixture
def serum(db):
    return SpecimenType.objects.create(
        code="SERUM", name="Serum", container="Red-top tube", coolant="cold_packs"
    )


@pytest.fixture
def edta(db):
    return SpecimenType.objects.create(
        code="WB-EDTA",
        name="Whole blood, EDTA",
        container="Lavender-top tube",
        coolant="cold_packs",
    )


@pytest.fixture
def leaked(db):
    return RejectionReason.objects.create(code="LEAKED", label="Container leaked in transit")


@pytest.fixture
def unlabelled(db):
    return RejectionReason.objects.create(code="UNLABELLED", label="Container not labelled")


@pytest.fixture
def tech(make_user):
    return make_user("tech", "technologist")


@pytest.fixture
def sup(make_user):
    return make_user("sup", "supervisor")


@pytest.fixture
def accession(receive, rex):
    return receive(animals=[rex])


@pytest.fixture
def subject(accession):
    return accession.subjects.get()


@pytest.fixture
def add(cs, accession, subject, serum):
    """Record a specimen on the accession (defaults: the dog, serum, one container, cold)."""
    from accessions.specimens import add_specimen

    def run(actor=None, **values):
        values.setdefault("accession_id", accession.pk)
        values.setdefault("subject", subject.pk)
        values.setdefault("specimen_type", serum.pk)
        values.setdefault("coolant_state", "cold")
        if "type_shown" not in values:
            from catalog.models import SpecimenType

            chosen = values["specimen_type"]
            values["type_shown"] = SpecimenType.objects.get(pk=getattr(chosen, "pk", chosen)).name
        reason = values.get("rejection_reason")
        if reason is not None and "reason_shown" not in values:
            values["reason_shown"] = RejectionReason.objects.get(
                pk=getattr(reason, "pk", reason)
            ).label
        return add_specimen(actor=actor or cs, **values)

    return run


@pytest.fixture(autouse=True)
def _clock_at(monkeypatch):
    """With TEST_CLOCK_UTC=HH:MM (01:30, 23:30), "now" is today's UTC date at that time, moving on
    with the real clock from there, so that no test depends on the hour it runs (rules: run the
    specimen tests at 01:30 and 23:30 UTC)."""
    import datetime
    import os
    import time as wall

    from django.utils import timezone

    wanted = os.environ.get("TEST_CLOCK_UTC")
    if not wanted:
        return
    hour, minute = (int(part) for part in wanted.split(":"))
    real = timezone.now()
    start = real.replace(hour=hour, minute=minute, second=0, microsecond=0, tzinfo=datetime.UTC)
    began = wall.monotonic()
    monkeypatch.setattr(
        timezone,
        "now",
        lambda: start + datetime.timedelta(seconds=wall.monotonic() - began),
    )
