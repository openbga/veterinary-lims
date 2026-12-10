"""The demonstration seed's systems and identifiers of other systems."""

import io

import pytest
from django.core.management import call_command

from core.models import AuditEvent
from external_ids.models import ExternalIdentifier, ExternalSystem, RecordKind
from external_ids.seed import DEMO_SYSTEMS

SHARED = "synthetic-test-password-only"


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_the_seed_shows_every_kind_a_correction_and_an_ending(seeded):
    assert "example identifier" not in seeded and "example system" not in seeded, seeded
    assert set(ExternalSystem.objects.values_list("code", flat=True)) == {
        code for code, _name, _scheme in DEMO_SYSTEMS
    }
    assert not ExternalSystem.objects.get(code="MAC-REQ").is_active
    assert all(
        name.startswith("Example ")
        for name in ExternalSystem.objects.values_list("name", flat=True)
    )
    kinds = set(ExternalIdentifier.objects.values_list("kind", flat=True))
    assert kinds == set(RecordKind.values)
    corrected = ExternalIdentifier.objects.get(value="V-20931")
    event = AuditEvent.objects.get(
        action="external_identifier.corrected", object_id=str(corrected.pk)
    )
    assert event.before["value"] == "V-20913" and event.after["value"] == "V-20931"
    ended = ExternalIdentifier.objects.get(kind="accession", value="RL-778120")
    assert ended.is_ended and ended.end_reason
    moved = ExternalIdentifier.objects.get(kind="specimen", value="RL-778120")
    assert not moved.is_ended
    assert ExternalIdentifier.objects.count() == 7
    for identifier in ExternalIdentifier.objects.exclude(kind="animal"):
        accession = identifier.accession or identifier.specimen.accession
        assert not accession.is_cancelled


@pytest.mark.django_db
def test_a_second_run_adds_nothing_and_changes_no_configuration(seeded):
    system = ExternalSystem.objects.get(code="CAH-VISIT")
    ExternalSystem.objects.filter(pk=system.pk).update(
        name="Example Hospital (laboratory's wording)"
    )
    count = ExternalIdentifier.objects.count()
    call_command("seed_demo", verbosity=0)
    assert ExternalIdentifier.objects.count() == count
    assert (
        ExternalSystem.objects.get(pk=system.pk).name == "Example Hospital (laboratory's wording)"
    )
