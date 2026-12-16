"""The demonstration seed's specimens and rejection reasons."""

import io

import pytest
from django.core.management import call_command

from accessions.models import Accession
from accessions.specimen_models import Decision, RejectionReason, Specimen
from accessions.specimen_seed import DEMO_REJECTION_REASONS
from accessions.specimen_selectors import deviation_statements, rejected_specimens

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples
# and the monthly indicators' two dated submissions (their rejected and deviation specimens).
pytestmark = pytest.mark.usefixtures("seed_without_dashboards", "seed_before_indicators")

SHARED = "synthetic-test-password-only"


@pytest.fixture
def seeded(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", SHARED)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_the_seed_records_specimens_of_every_decision(seeded):
    assert "example specimen" not in seeded, seeded
    assert set(RejectionReason.objects.values_list("code", flat=True)) == {
        code for code, _label in DEMO_REJECTION_REASONS
    }
    received = Specimen.objects.filter(parent__isnull=True)
    decisions = set(received.values_list("decision", flat=True))
    assert decisions == set(Decision.values)
    assert Specimen.objects.values("specimen_type").distinct().count() >= 5
    for specimen in received.select_related("accession"):
        assert specimen.code == f"{specimen.accession.number}-{specimen.sequence}"
        assert specimen.is_demonstration
        assert not specimen.accession.is_cancelled
    rejected = Specimen.objects.get(decision=Decision.REJECTED)
    assert rejected_specimens(rejected.accession_id).get().rejection_reason.code == "LEAKED"
    deviation = Specimen.objects.get(decision=Decision.DEVIATION)
    assert deviation_statements(deviation.accession_id) == [
        (deviation.code, deviation.report_statement)
    ]
    assert Specimen.objects.exclude(collected_on=None).count() == 1
    cancelled = Accession.objects.get(status="cancelled")
    assert not cancelled.specimens.exists()


@pytest.mark.django_db
def test_a_second_run_adds_nothing_and_changes_no_configuration(seeded, monkeypatch):
    reason = RejectionReason.objects.get(code="LEAKED")
    RejectionReason.objects.filter(pk=reason.pk).update(label="Leaked (laboratory's wording)")
    count = Specimen.objects.count()
    call_command("seed_demo", verbosity=0)
    assert Specimen.objects.count() == count
    assert RejectionReason.objects.get(pk=reason.pk).label == "Leaked (laboratory's wording)"
