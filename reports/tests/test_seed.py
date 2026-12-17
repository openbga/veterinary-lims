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
    version, amended = ReportVersion.objects.filter(accession=farm).order_by("number")
    assert amended.code == f"{farm.number}-R2" and amended.kind == Kind.PRELIMINARY
    assert amended.amendment.base_id == version.pk
    assert amended.amendment.opened_by.username == "demo_supervisor"
    target = amended.amendment.targets.get()
    assert target.original.result.component.code == "BVDV-NOTE"
    assert target.original.result.revisions.count() == 2
    assert target.reported.review_id != amended.reported_orders.get(state="reviewed").review_id
    assert json.loads(version.content)["accession"]["client_reference"] == "DF-0921"
    assert json.loads(amended.content)["accession"]["client_reference"] == "DF-0912"
    assert json.loads(amended.release)["replaces"] == [version.code]
    assert "Demonstration note checked" in amended.content
    assert "Demonstration note checked" not in version.content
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


def test_manual_release_of_a_demo_specimen_stays_quiet_in_a_lab_without_a_seal(
    monkeypatch, settings, django_capture_on_commit_callbacks, mailoutbox
):
    from accounts.models import User
    from accounts.setup import setup_lab
    from core import demo
    from core.management.commands.seed_demo import DEMO_LAB_NAME
    from core.models import Lab
    from jobs.models import Notice, NoticeStatus, NotSentReason
    from reports import notices
    from reports.tests.conftest import release

    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PUBLIC_URL = "https://lab.example.invalid"
    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="owner",
        email="owner@example.invalid",
        password=PASSWORD,
    )
    with django_capture_on_commit_callbacks(execute=True):
        run_seed(monkeypatch)
    assert not demo.is_sealed(Lab.objects.get())
    assert notices.mail_enabled()  # Ordinary releases remain enabled on this installation.
    assert not mailoutbox
    first = Accession.objects.get(client_reference="CAH-8821")
    assert first.specimens.filter(is_demonstration=True).exists()
    with django_capture_on_commit_callbacks(execute=True):
        version = release(User.objects.get(username="demo_pathologist"), first).version
    rows = Notice.objects.filter(topic=notices.TOPIC, object_id=version.pk)
    assert rows.exists()
    assert all(
        row.status == NoticeStatus.NOT_SENT
        and row.not_sent_reason == NotSentReason.MAIL_OFF
        and row.attempts == 0
        for row in rows
    )
    assert not mailoutbox
