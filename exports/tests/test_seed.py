"""Neither startup examples nor releases made later from those records queue exports."""

import pytest
from django.core.management import call_command

from accessions.models import Accession
from accounts.models import User
from core.concurrency import record_token
from core.seeding import demonstration
from exports.models import Dispatch, Export, Handoff, Target
from exports.services import revise_target
from reports.models import ReportVersion
from reports.tests.conftest import release
from reports.tests.test_seed import run_seed


@pytest.fixture(autouse=True)
def laboratory():
    """The command sets up the example laboratory."""
    return None


def test_existing_target_in_unsealed_test_lab_never_exports_seed_records(monkeypatch, enabled):
    run_seed(monkeypatch)
    assert not demonstration() and Target.objects.get() == enabled
    assert ReportVersion.objects.exists() and not Export.objects.exists()
    accession = Accession.objects.get(client_reference="CAH-8821")
    assert accession.specimens.filter(is_demonstration=True).exists()
    assert release(User.objects.get(username="demo_pathologist"), accession).version
    assert not Dispatch.objects.exists() and not Handoff.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_fresh_example_starts_off_and_reseeding_and_reset_stay_quiet(monkeypatch):
    run_seed(monkeypatch)
    assert demonstration()
    original = Target.objects.get()
    assert not original.enabled
    revise_target(
        actor=User.objects.get(username="demo_admin"),
        pk=original.pk,
        original_state=record_token(original),
        reason="Exercise the demo warning",
        enabled=True,
        system=original.system,
    )
    run_seed(monkeypatch)
    assert Target.objects.count() == 2 and not Dispatch.objects.exists()
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    call_command("reset_demo", interactive=False, verbosity=0)
    assert demonstration() and not Target.objects.get().enabled
    assert not Export.objects.exists() and not Handoff.objects.exists()
