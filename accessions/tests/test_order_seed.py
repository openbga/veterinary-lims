"""The demonstration seed's orders (accessions.order_seed), placed through accessions.orders as the
demonstration's staff: across sections, one STAT, one ordered outside the catalog's rule with its
reason, one cancelled with its reason, none on a specimen that takes no test, no accession's status
moved, and nothing added again by a second run."""

import io

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

import accessions.order_seed as order_seed
from accessions.models import Accession, Priority
from accessions.order_models import OrderedTest, OrderStatus
from accessions.order_seed import OUTSIDE_REASON, WITHDRAWN
from accessions.specimen_models import Specimen
from catalog.models import ResultKind, Test, TestRevision
from catalog.revisions import revision_components
from core.models import AuditEvent
from results import narrative_seed, pathology_seed
from results.pathology_models import CaseAssignment

from .conftest import PASSWORD

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")


def audited_narrative_order():
    """Verify the later narrative example before counting the original order seed."""
    order = OrderedTest.objects.select_related("ordered_by", "test_revision").get(
        test__code="DEMO-NARR"
    )
    assert order.test_code == "DEMO-NARR"
    assert order.priority == Priority.ROUTINE
    assert order.panel_revision_id is None
    assert order.ordered_by.username == "demo_technologist"
    (line,) = revision_components(order.test_revision)
    assert (line.code, line.kind) == ("NARRATIVE", ResultKind.NARRATIVE)
    assert order.results.get(component_id=line.component_id).kind == ResultKind.NARRATIVE
    event = AuditEvent.objects.get(
        action="orderedtest.ordered", object_type="accessions.orderedtest", object_id=str(order.pk)
    )
    assert event.actor_id == order.ordered_by_id
    assert event.after["test_code"] == order.test_code
    assert event.after["test_revision"] == order.test_revision.number
    assert event.after["priority"] == Priority.ROUTINE
    assert "panel" not in event.after
    return order


def audited_pathology_order_ids():
    """Check the two later examples separately from the original order seed."""
    narrative = audited_narrative_order()
    assert narrative.test_code == narrative_seed.CODE
    assert not narrative.case_assignments.exists() and not narrative.is_stat
    case = OrderedTest.objects.select_related("test_revision").get(test__code=pathology_seed.CODE)
    assert case.is_stat and not case.panel_revision_id
    assignment = CaseAssignment.objects.get(order=case)
    assert assignment.pathologist.username == "demo_pathologist"
    assert assignment.recorded_by.username == "demo_supervisor"
    assert (
        AuditEvent.objects.filter(
            action="results.case_assignment_changed", object_id=str(assignment.pk)
        ).count()
        == 1
    )
    ids = [case.pk, narrative.pk]
    for order_id in ids:
        assert (
            AuditEvent.objects.filter(action="orderedtest.ordered", object_id=str(order_id)).count()
            == 1
        )
    return ids


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_the_seed_orders_tests_across_at_least_two_sections(seeded):
    assert "example order" not in seeded, seeded
    orders = OrderedTest.objects.select_related("test__section")
    assert orders.count() >= 6
    assert len({order.test.section_id for order in orders}) >= 2
    assert {order.ordered_by.username for order in orders} <= {
        "demo_client_services",
        "demo_technologist",
    }


@pytest.mark.django_db
def test_exactly_one_order_is_stat_one_outside_the_rule_and_one_cancelled(seeded):
    original = OrderedTest.objects.exclude(pk__in=audited_pathology_order_ids())
    assert original.filter(priority="stat").count() == 1
    (outside,) = OrderedTest.objects.filter(outside_rule=True)
    assert outside.outside_reason == OUTSIDE_REASON
    assert outside.requested_by == "laboratory"
    (cancelled,) = OrderedTest.objects.filter(status=OrderStatus.CANCELLED)
    assert cancelled.cancel_reason == WITHDRAWN
    assert cancelled.cancelled_by.username == "demo_client_services"
    assert cancelled.cancelled_at is not None
    # Anything invented says so wherever it is shown.
    for text in (outside.outside_reason, cancelled.cancel_reason):
        assert text.startswith("Demonstration seed: ")
    assert OrderedTest.objects.filter(outside_rule=False).exclude(outside_reason="").count() == 0


@pytest.mark.django_db
def test_nothing_is_ordered_on_a_specimen_that_takes_no_test(seeded):
    takes_none = Specimen.objects.filter(parent__isnull=True).exclude(
        decision__in=["accepted", "deviation"]
    )
    assert takes_none.exists()  # the rejected and the undecided specimens are there
    assert not OrderedTest.objects.filter(specimen__in=takes_none).exists()
    cancelled = Accession.objects.filter(status="cancelled")
    assert not OrderedTest.objects.filter(accession__in=cancelled).exists()
    # No open order on a received specimen that is not accepted. A derived specimen follows
    # its received ancestor and has no receipt decision of its own.
    assert (
        not OrderedTest.objects.filter(specimen__parent__isnull=True)
        .exclude(status="cancelled")
        .exclude(specimen__decision__in=["accepted", "deviation"])
        .exists()
    )


@pytest.fixture
def seeded_orders_only(db, monkeypatch):
    """The seed without the results item's, which enters results and so moves two accessions to
    in progress (results/tests/test_seed.py): what the order seed alone leaves."""
    from core import seeding

    monkeypatch.setattr(seeding, "SEED_APPS", tuple(a for a in seeding.SEED_APPS if a != "results"))
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    call_command("seed_demo", verbosity=0)


@pytest.mark.django_db
def test_accession_statuses_are_still_received_or_cancelled(seeded_orders_only):
    statuses = sorted(Accession.objects.values_list("status", flat=True))
    assert statuses == ["cancelled"] + ["received"] * 5
    assert not AuditEvent.objects.filter(action="accession.status_followed").exists()


@pytest.mark.django_db
def test_every_order_is_audited(seeded):
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == (
        OrderedTest.objects.count()
    )
    cancelled = AuditEvent.objects.get(action="orderedtest.cancelled")
    assert cancelled.reason == WITHDRAWN
    ordered = AuditEvent.objects.filter(action="orderedtest.ordered", after__outside_rule=True)
    assert [event.after["outside_reason"] for event in ordered] == [OUTSIDE_REASON]


@pytest.mark.django_db
def test_a_second_run_adds_nothing_and_changes_no_configuration(seeded):
    orders = list(OrderedTest.objects.order_by("pk").values())
    events = AuditEvent.objects.count()
    tests = list(Test.objects.order_by("pk").values_list("pk", "revision", "current_revision_id"))
    revisions = TestRevision.objects.count()
    statuses = list(Accession.objects.order_by("pk").values_list("pk", "status", "revision"))
    call_command("seed_demo", verbosity=0)
    assert list(OrderedTest.objects.order_by("pk").values()) == orders
    assert AuditEvent.objects.count() == events
    assert (
        list(Test.objects.order_by("pk").values_list("pk", "revision", "current_revision_id"))
        == tests
    )
    assert TestRevision.objects.count() == revisions
    assert (
        list(Accession.objects.order_by("pk").values_list("pk", "status", "revision")) == statuses
    )


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db
def test_an_order_the_laboratory_refuses_is_left_out_alone(db, monkeypatch):
    """Each order stands or falls alone (its own savepoint), and the run says how many it left."""
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    placed = order_seed.order_tests

    def refusing_bvdv(**values):
        test = Test.objects.get(pk=values["tests"][0])
        if test.code == "BVDV-PCR":
            raise ValidationError("The laboratory's configuration refuses this test.")
        return placed(**values)

    monkeypatch.setattr(order_seed, "order_tests", refusing_bvdv)
    out = io.StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    assert not OrderedTest.objects.filter(test__code="BVDV-PCR").exists()
    assert not OrderedTest.objects.filter(status="cancelled").exists()
    pathology_ids = audited_pathology_order_ids()
    original = OrderedTest.objects.exclude(pk__in=pathology_ids).exclude(
        test__code__in=["DEMO-TITRE", "DEMO-CALC", "DEMO-FIND", "DEMO-CULT", "DEMO-AST"]
    )
    assert original.count() == 4
    finding = OrderedTest.objects.get(test__code="DEMO-FIND")
    assert finding.panel_revision_id is None
    assert (
        AuditEvent.objects.filter(action="orderedtest.ordered", object_id=str(finding.pk)).count()
        == 1
    )
    calculation = OrderedTest.objects.get(test__code="DEMO-CALC")
    assert (
        AuditEvent.objects.filter(
            action="orderedtest.ordered", object_id=str(calculation.pk)
        ).count()
        == 1
    )
    titre = OrderedTest.objects.get(test__code="DEMO-TITRE")
    assert (
        AuditEvent.objects.filter(action="orderedtest.ordered", object_id=str(titre.pk)).count()
        == 1
    )
    assert "Left out 3 example orders" in out.getvalue()
