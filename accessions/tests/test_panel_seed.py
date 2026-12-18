"""The demonstration's panels (catalog.demo_panels) and the dog's wellness screen ordered from one
(accessions.order_seed): three panels, one with an earlier revision kept and one retired; the
chemistry profile and heartworm antigen on the dog's serum carry the panel's revision, and nothing
else does; a refused panel leaves its tests ordered one by one; a second run adds nothing."""

import io

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command

import accessions.order_seed as order_seed
from accessions.order_models import OrderedTest
from catalog.models import Panel, PanelRevision
from core.models import AuditEvent

from .conftest import PASSWORD
from .test_order_seed import audited_pathology_order_ids


@pytest.fixture
def seed(db, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)

    def run():
        out = io.StringIO()
        call_command("seed_demo", verbosity=1, stdout=out)
        return out.getvalue()

    return run


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_the_seed_keeps_three_panels_and_orders_the_wellness_screen_on_the_dogs_serum(seed):
    output = seed()
    assert "example panel" not in output and "example order" not in output, output
    panels = {panel.code: panel for panel in Panel.objects.select_related("current_revision")}
    assert set(panels) == {"WELLNESS", "LIVER", "FELINE"}
    wellness, liver, feline = panels["WELLNESS"], panels["LIVER"], panels["FELINE"]
    assert [test["code"] for test in wellness.current_revision.content["tests"]] == [
        "CHEM",
        "HW-AG",
    ]
    assert [one["code"] for one in wellness.current_revision.content["species"]] == ["DOG"]
    # The liver profile keeps its first revision, before bile acids were added.
    first, second = PanelRevision.objects.filter(panel=liver).order_by("number")
    assert [test["code"] for test in first.content["tests"]] == ["CHEM"]
    assert [test["code"] for test in second.content["tests"]] == ["BILE-ACIDS", "CHEM"]
    assert liver.current_revision == second
    assert not feline.is_active and feline.current_revision.number == 1
    assert AuditEvent.objects.filter(action="panel.created").count() == 3
    assert AuditEvent.objects.filter(action="panel.updated").count() == 2

    from_panel = OrderedTest.objects.filter(panel_revision__isnull=False).select_related(
        "test", "specimen", "panel_revision"
    )
    assert sorted(order.test.code for order in from_panel) == ["CHEM", "HW-AG"]
    assert {order.panel_revision_id for order in from_panel} == {wellness.current_revision_id}
    assert {order.specimen.specimen_type.code for order in from_panel} == {"SERUM"}
    assert all(order.ordered_by.username == "demo_client_services" for order in from_panel)
    events = AuditEvent.objects.filter(
        action="orderedtest.ordered", object_id__in=[str(order.pk) for order in from_panel]
    )
    assert {(event.after["panel"], event.after["panel_revision"]) for event in events} == {
        ("WELLNESS", 1)
    }
    # The seven examples and the derived portion's order, plus the three standalone result examples.
    original = OrderedTest.objects.exclude(pk__in=audited_pathology_order_ids()).exclude(
        test__code__in=["DEMO-TITRE", "DEMO-CALC", "DEMO-FIND", "DEMO-CULT", "DEMO-AST"]
    )
    assert original.count() == 8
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
    assert calculation.panel_revision_id is None and calculation.specimen_id == titre.specimen_id
    assert titre.panel_revision_id is None and titre.specimen_id == from_panel[0].specimen_id
    assert (
        AuditEvent.objects.filter(action="orderedtest.ordered", object_id=str(titre.pk)).count()
        == 1
    )

    counts = (Panel.objects.count(), PanelRevision.objects.count(), OrderedTest.objects.count())
    events_before = AuditEvent.objects.count()
    seed()
    assert (
        Panel.objects.count(),
        PanelRevision.objects.count(),
        OrderedTest.objects.count(),
    ) == counts
    assert AuditEvent.objects.count() == events_before


def test_a_refused_wellness_screen_orders_its_two_tests_one_by_one(seed, monkeypatch):
    def refuse(**values):
        raise ValidationError("Synthetic laboratory refusal of the panel.")

    monkeypatch.setattr(order_seed, "order_panel", refuse)
    seed()
    assert not OrderedTest.objects.filter(panel_revision__isnull=False).exists()
    singly = OrderedTest.objects.filter(
        test__code__in=("CHEM", "HW-AG"), specimen__specimen_type__code="SERUM"
    )
    assert sorted(singly.values_list("test__code", flat=True)) == ["CHEM", "HW-AG"]


def test_the_panel_seed_says_so_when_the_laboratory_keeps_panels_of_its_own(seed):
    """Ruling Q-2 (rule 23): with a panel of the laboratory's own, the seed adds none of its
    examples, changes nothing, and reports how many it left out."""
    from catalog.demo_panels import DEMO_PANELS, seed_demo_panels
    from catalog.models import Test
    from catalog.panels import create_panel
    from core.seeding import SeedContext

    seed()
    keeper = Panel.objects.get(code="WELLNESS").revisions.get(number=1).created_by
    own = create_panel(
        actor=keeper,
        code="OWN-SCREEN",
        name="The laboratory's own screen",
        tests=[Test.objects.get(code="CHEM").pk],
    )
    before = (Panel.objects.count(), PanelRevision.objects.count(), AuditEvent.objects.count())
    out = io.StringIO()
    seed_demo_panels(SeedContext(password=PASSWORD, stdout=out, created={"catalog_tests": {1: 1}}))
    assert f"Left out {len(DEMO_PANELS)} example panels" in out.getvalue()
    assert (Panel.objects.count(), PanelRevision.objects.count(), AuditEvent.objects.count()) == (
        before
    )
    assert Panel.objects.get(pk=own.pk).name == "The laboratory's own screen"
