"""Independent review (review-portal, 2026-12-11): the seed's farm example and the portal home's
counts across seed_demo run twice and reset_demo (rules from reviews 23 and 24). Synthetic data."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession
from accounts.models import User
from reports.models import ReportVersion
from reports.portal import home_figures

DEMO_ACCOUNTS = ("demo_client", "demo_client_farm")


@pytest.fixture(autouse=True)
def laboratory():  # the seed sets up its own laboratory profile
    return None


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "test-password-729!")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def _state():
    return (
        Accession.objects.count(),
        ReportVersion.objects.count(),
        {name: tuple(home_figures(User.objects.get(username=name)))[:4] for name in DEMO_ACCOUNTS},
    )


@pytest.mark.usefixtures("demo_env")
@pytest.mark.django_db(transaction=True)
def test_seed_twice_and_reset_each_show_both_counts_on_both_demo_accounts():
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    assert "Left out" not in out.getvalue(), out.getvalue()
    first = _state()
    for name, (access, new, at_laboratory, _preliminary) in first[2].items():
        assert access and new >= 1 and at_laboratory >= 1, (name, first[2][name])
    assert first[2]["demo_client_farm"][3] >= 1  # the farm's example: a preliminary report
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    assert _state() == first  # a second run adds nothing and changes no count
    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    assert _state() == first
    example = Accession.objects.get(client_reference="DF-0912")
    assert example.received_at < timezone.now()
    assert example.collected_on <= laboratory_date(example.received_at)


@pytest.mark.usefixtures("demo_env")
@pytest.mark.django_db
@pytest.mark.parametrize("failing", ["_recheck", "_dairy"])
def test_each_report_example_stands_or_falls_alone_and_is_counted(monkeypatch, failing):
    """Rule 23: each example in its own savepoint; one refused is left out whole and counted, the
    other still seeded."""
    from reports import seed

    def refused(ctx, accounts):
        raise seed._LeftOut

    monkeypatch.setattr(seed, failing, refused)
    out = StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    assert "Left out 1 example report " in out.getvalue(), out.getvalue()
    farm = home_figures(User.objects.get(username="demo_client_farm"))
    if failing == "_dairy":
        assert not Accession.objects.filter(client_reference="DF-0912").exists()
        assert ReportVersion.objects.exists()  # the recheck example stands
    else:
        versions = ReportVersion.objects.filter(accession__client_reference="DF-0912")
        assert versions.filter(amendment__isnull=True).count() == 1
        assert versions.filter(amendment__isnull=False).count() == 1
        assert farm.new == 2 and farm.preliminary == 1
    assert ReportVersion.objects.filter(accession__client_reference="GR-DEMO-17").count() == 1
