"""The demonstration's accessions (accessions.seed): received through the services as client
services, numbered in order, one STAT, one cancelled, one with an animal recorded on receipt and
one corrected, and none added again by a second run."""

import pytest
from django.core.management import call_command

from accessions.dashboard_seed import REFERENCES as DASHBOARD_EXAMPLES
from accessions.models import Accession
from core.models import AuditEvent


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)


def test_the_seed_receives_synthetic_accessions_across_the_clients(seeded):
    # The accessions seed's own (the dashboards item adds its examples after them).
    own = Accession.objects.exclude(client_reference__in=DASHBOARD_EXAMPLES)
    accessions = list(own.order_by("year", "sequence"))
    assert len(accessions) == 6
    assert {a.submitter.account_number for a in accessions} == {
        "EXCAH",
        "EXMAC",
        "EXAGENCY",
        "EXOWNER",
    }
    assert sum(a.is_stat for a in accessions) == 1
    assert [a.status for a in accessions].count("cancelled") == 1
    assert all(a.subjects.exists() for a in accessions)
    assert all(
        a.received_by.username in {"demo_client_services", "demo_supervisor"} for a in accessions
    )
    dairy = next(
        a
        for a in accessions
        if a.owner and a.owner.account_number == "EXDAIRY" and a.bill_to == a.owner
    )
    assert dairy.subjects.count() == 2 and dairy.veterinarian_licence.startswith("SYN-")
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 1
    assert AuditEvent.objects.filter(action="accession.cancelled").count() == 1


def test_a_second_run_adds_no_accession(seeded):
    call_command("seed_demo", verbosity=0)
    assert Accession.objects.exclude(client_reference__in=DASHBOARD_EXAMPLES).count() == 6


def test_an_example_animal_left_out_leaves_out_the_accessions_that_need_it(db, monkeypatch):
    from io import StringIO

    import accessions.seed as accession_seed

    found = accession_seed._animal

    def without_maple(client, **which):
        return None if which.get("name") == "Maple" else found(client, **which)

    monkeypatch.setattr(accession_seed, "_animal", without_maple)
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    assert Accession.objects.exclude(client_reference__in=DASHBOARD_EXAMPLES).count() == 4
    assert not Accession.objects.filter(submitter__account_number="EXOWNER").exists()
    assert "Left out 2 example accessions" in out.getvalue()
