"""The dashboards item's demonstration examples (accessions.dashboard.seed): two receipts the
minute the seed runs, on the laboratory's today at any hour in any zone, kept by a reset, added
once, and left out with a count when an animal they need is missing."""

import datetime as dt
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from accessions.dashboard.seed import LAST_MONTH, REFERENCES
from accessions.days import laboratory_date
from accessions.models import Accession, Priority, Status
from accessions.specimen_models import Decision, Specimen

pytestmark = pytest.mark.django_db


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def examples():
    return {
        a.client_reference: a for a in Accession.objects.filter(client_reference__in=REFERENCES)
    }


def check(moment):
    found = examples()
    assert set(found) == set(REFERENCES)
    waiting, unconsulted = found[REFERENCES[0]], found[REFERENCES[1]]
    for accession in found.values():
        assert accession.status == Status.RECEIVED
        assert accession.received_at <= moment
        assert laboratory_date(accession.received_at) == laboratory_date(moment)
    assert waiting.priority == Priority.STAT and not waiting.specimens.exists()
    (specimen,) = Specimen.objects.filter(accession=unconsulted)
    assert specimen.decision == Decision.DEVIATION and not specimen.client_consulted
    # The previous calendar month's example: received and decided then, nothing in the future.
    (earlier,) = Accession.objects.filter(client_reference__in=LAST_MONTH)
    first = laboratory_date(moment).replace(day=1)
    previous = first - dt.timedelta(days=1)
    assert laboratory_date(earlier.received_at).replace(day=1) == previous.replace(day=1)
    decisions = Specimen.objects.filter(accession=earlier).order_by("sequence")
    assert [s.decision for s in decisions] == [
        Decision.ACCEPTED,
        Decision.REJECTED,
        Decision.DEVIATION,
    ]
    for decided in decisions:
        assert laboratory_date(decided.decided_at).replace(day=1) == previous.replace(day=1)
        assert decided.decided_at <= moment


@pytest.mark.parametrize(
    "zone, moment",
    [
        ("Pacific/Kiritimati", dt.datetime(2026, 12, 31, 10, 0, 30, tzinfo=dt.UTC)),  # 00:00
        ("Pacific/Pago_Pago", dt.datetime(2027, 1, 1, 10, 59, 59, tzinfo=dt.UTC)),  # 23:59
        ("America/New_York", dt.datetime(2026, 12, 8, 8, 0, tzinfo=dt.UTC)),  # hosted reset
    ],
)
def test_seed_and_reset_at_extreme_laboratory_hours(settings, monkeypatch, demo_env, zone, moment):
    settings.TIME_ZONE = zone
    monkeypatch.setattr(timezone, "now", lambda: moment)
    call_command("seed_demo", verbosity=0, stdout=StringIO())
    check(moment)
    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    check(moment)


def test_a_second_run_adds_nothing(demo_env):
    call_command("seed_demo", verbosity=0)
    count = Accession.objects.count()
    call_command("seed_demo", verbosity=0)
    assert Accession.objects.count() == count
    assert len(examples()) == 2


def test_a_missing_animal_leaves_out_only_its_example(demo_env, monkeypatch):
    import accessions.seed as accession_seed

    found = accession_seed._animal

    def without_pepper(client, **which):
        return None if which.get("name") == "Pepper" else found(client, **which)

    monkeypatch.setattr(accession_seed, "_animal", without_pepper)
    monkeypatch.setattr("accessions.dashboard.seed._animal", without_pepper)
    out = StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    assert set(examples()) == {REFERENCES[1]}
    assert "Left out 1 dashboard example " in out.getvalue()
