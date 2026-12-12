"""The demonstration seed's reports (reports.seed): the recheck accession with a preliminary R1 and
a final R2 that replaces it, every value marked as a demonstration value; the practice's first
accession left reviewed and not released; nothing added again by a second run; and the example left
out whole when the laboratory's configuration refuses it."""

import io
import json

import pytest
from django.core.management import call_command

from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.conftest import PASSWORD
from catalog.models import Test
from reports.models import Kind, ReportedOrder, ReportVersion
from reports.selectors import unreleased_accessions, unreleased_figures
from reports.tests.conftest import pdf_text

pytestmark = pytest.mark.django_db


def run_seed(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.fixture(autouse=True)
def laboratory():  # the seed sets up its own laboratory profile
    return None


def test_the_seed_releases_a_preliminary_and_a_final_version(monkeypatch):
    out = run_seed(monkeypatch)
    assert "example report" not in out, out
    recheck = Accession.objects.get(client_reference="CAH-8904")
    first, final = ReportVersion.objects.filter(accession=recheck).order_by("number")
    assert (first.code, first.kind, first.released_by.username) == (
        f"{recheck.number}-R1",
        Kind.PRELIMINARY,
        "demo_pathologist",
    )
    assert (final.code, final.kind, final.released_by.username) == (
        f"{recheck.number}-R2",
        Kind.FINAL,
        "demo_supervisor",
    )
    assert json.loads(final.release)["replaces"] == [first.code]
    states = dict(
        ReportedOrder.objects.filter(version=first).values_list("order__test__code", "state")
    )
    assert states == {"BILE-ACIDS": "reviewed", "FEC-FLOT": "pending"}
    assert set(OrderedTest.objects.filter(accession=recheck).values_list("status", flat=True)) == {
        OrderStatus.REVIEWED
    }
    text = "\n".join(pdf_text(final.pdf))
    assert "41.5 (demonstration value)" in text
    assert "µmol/L" in text
    assert f"This final report replaces the preliminary version {first.code}." in text
    assert ReportVersion.objects.filter(accession=recheck).count() == 2


def test_the_seed_gives_the_farm_a_preliminary_report_from_its_premises(monkeypatch):
    """The portal items: the dairy farm's own submission from its NORTH premises, R1 preliminary,
    for its portal account narrowed to that site."""
    run_seed(monkeypatch)
    farm = Accession.objects.get(client_reference="DF-0912")
    assert (farm.submitter.account_number, farm.submitter_site.code) == ("EXDAIRY", "NORTH")
    (version,) = ReportVersion.objects.filter(accession=farm)
    assert (version.code, version.kind) == (f"{farm.number}-R1", Kind.PRELIMINARY)
    states = dict(
        ReportedOrder.objects.filter(version=version).values_list("order__test__code", "state")
    )
    assert states == {"BVDV-PCR": "reviewed", "FEC-FLOT": "pending"}
    assert farm.status == "preliminary"


def test_the_first_accession_stays_reviewed_and_not_released(monkeypatch):
    run_seed(monkeypatch)
    first = Accession.objects.get(client_reference="CAH-8821")
    assert list(unreleased_accessions()) == [first]
    figure = unreleased_figures()
    assert figure.count == 1 and figure.oldest is not None
    assert OrderedTest.objects.get(test__code="HW-AG").status == OrderStatus.COMPLETE


def test_a_second_run_adds_nothing(monkeypatch):
    run_seed(monkeypatch)
    before = list(ReportVersion.objects.values_list("code", flat=True))
    run_seed(monkeypatch)
    assert list(ReportVersion.objects.values_list("code", flat=True)) == before


def test_an_example_the_configuration_refuses_is_left_out_whole(monkeypatch):
    from catalog import demo_catalog

    original = demo_catalog.DEMO_TESTS
    monkeypatch.setattr(
        demo_catalog,
        "DEMO_TESTS",
        tuple(spec for spec in original if spec["code"] != "FEC-FLOT"),
    )
    out = run_seed(monkeypatch)
    assert not Test.objects.filter(code="FEC-FLOT").exists()
    assert "Left out 3 example reports" in out  # both original reports and the group use this test
    assert not Accession.objects.filter(client_reference__in=["DF-0912", "GR-DEMO-17"]).exists()
    from animals.models import AnimalGroup, GroupNumberCounter

    assert not AnimalGroup.objects.exists() and not GroupNumberCounter.objects.exists()
    assert not ReportVersion.objects.exists()
    assert not Accession.objects.filter(client_reference="CAH-8904").exists()
