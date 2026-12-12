"""The upgraded demonstration adds its written limits only in the expected printed unit."""

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from accessions.tests.migration_helpers import order_panel_column
from accounts.models import User
from catalog import seed as catalog_seed
from catalog.demo_catalog import seed_test_catalog
from catalog.demo_intervals import SOURCE
from catalog.interval_models import ReferenceInterval
from catalog.intervals import today
from catalog.lab_tests import update_component
from catalog.models import Component, TestRevision, Unit
from catalog.models import Test as LabTest
from catalog.services import create_unit, update_unit
from catalog.tests.migration_helpers import predecessor_revisions
from core.models import AuditEvent
from results import seed as results_seed


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


pytestmark = pytest.mark.django_db(transaction=True)

INTERVAL_TYPE = ReferenceInterval._meta.label_lower
REASON = "Synthetic laboratory unit correction before adding demonstration intervals"


def migrate(number):
    call_command("migrate", "catalog", number, interactive=False, verbosity=0, stdout=StringIO())
    if number == "0006":
        # Rule 26: below 0006 the results app (whose tables name an interval) is unapplied with
        # it; back at the latest catalog, results is brought to its latest too.
        call_command("migrate", "results", interactive=False, verbosity=0, stdout=StringIO())


def run_demo():
    output = StringIO()
    # Rule 26: below catalog 0007 the panels item's accessions 0031 (an order's panel) is
    # unapplied with it; today's order seed writes that column, added for the seed alone.
    with order_panel_column(), predecessor_revisions():
        call_command("seed_demo", verbosity=0, stdout=output)
    return output.getvalue()


@pytest.fixture
def upgraded_demo(monkeypatch, interval_release_seed):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    stamp = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    try:
        migrate("0004")
        assert ReferenceInterval._meta.db_table not in connection.introspection.table_names()
        with monkeypatch.context() as legacy:
            legacy.setattr(catalog_seed, "seed_records", seed_test_catalog)
            legacy.setattr(results_seed, "seed_records", lambda ctx: None)  # Rule 26: later
            run_demo()
    finally:
        migrate("0006")
        try:
            assert not ReferenceInterval.objects.exists()
            assert not AuditEvent.objects.filter(object_type=INTERVAL_TYPE).exists()
        finally:
            # The following edits and seed use today's revision writer.
            call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert not TestRevision.objects.exclude(method=None).exists()
    return User.objects.get(username="demo_supervisor")


def records(model):
    return list(model.objects.order_by("pk").values())


def catalog_state():
    return tuple(records(model) for model in (Unit, Component, LabTest, TestRevision))


@pytest.mark.parametrize(
    ("reassign_glucose", "potassium_correction", "skipped"),
    [
        pytest.param(True, None, 3, id="component-unit-reassigned"),
        pytest.param(False, "symbol", 3, id="unit-symbol-corrected"),
        pytest.param(True, "symbol", 6, id="both-units-changed"),
        pytest.param(False, "ucum", 0, id="ucum-only-corrected"),
        pytest.param(False, "restored", 0, id="printed-symbol-restored"),
        pytest.param(False, "new-record", 0, id="same-printed-symbol-on-new-unit-record"),
    ],
)
@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_upgraded_demo_uses_the_printed_unit_for_each_interval(
    upgraded_demo, reassign_glucose, potassium_correction, skipped
):
    keeper = upgraded_demo
    glucose = Component.objects.get(test__code="CHEM", code="GLU", unit__symbol="mg/dL")
    potassium = Component.objects.get(test__code="CHEM", code="K", unit__symbol="mmol/L")
    if reassign_glucose:
        glucose = update_component(
            actor=keeper,
            component_id=glucose.pk,
            expected_revision=glucose.revision,
            reason=REASON,
            unit=Unit.objects.get(code="UMOL-L"),
        )
    if potassium_correction is not None:
        potassium = correct_potassium_unit(keeper, potassium, potassium_correction)

    before_catalog, before_audit = catalog_state(), records(AuditEvent)

    output = run_demo()

    if skipped:
        assert f"{skipped} of 35 demonstration intervals left out" in output
    else:
        assert "demonstration intervals left out" not in output
    assert catalog_state() == before_catalog
    assert (
        list(AuditEvent.objects.exclude(object_type=INTERVAL_TYPE).order_by("pk").values())
        == before_audit
    )

    day = today()
    recent = day - timedelta(days=365)
    scheduled = day + timedelta(days=30)
    assert windows(glucose) == (
        []
        if reassign_glucose
        else [
            ("CAT", "70", "150", recent, None, glucose.unit_id),
            ("DOG", "65", "125", day - timedelta(days=730), recent, glucose.unit_id),
            ("DOG", "70", "135", recent, None, glucose.unit_id),
        ]
    )
    potassium_accepted = potassium_correction != "symbol"
    assert windows(potassium) == (
        [
            ("CAT", "3.5", "5.4", recent, scheduled, potassium.unit_id),
            ("CAT", "3.6", "5.5", scheduled, None, potassium.unit_id),
            ("DOG", "3.6", "5.6", recent, None, potassium.unit_id),
        ]
        if potassium_accepted
        else []
    )
    assert_interval_audit(keeper, 35 - skipped, scheduled)

    before_intervals, before_audit = records(ReferenceInterval), records(AuditEvent)
    assert "demonstration intervals left out" not in run_demo()
    assert records(ReferenceInterval) == before_intervals
    assert records(AuditEvent) == before_audit


def correct_potassium_unit(keeper, potassium, correction):
    unit = potassium.unit
    unit = update_unit(
        actor=keeper,
        unit_id=unit.pk,
        expected_revision=unit.revision,
        reason=REASON,
        symbol="mmol/L" if correction == "ucum" else "mmol/l",
        ucum_code="mmol/L",
    )
    if correction == "restored":
        update_unit(
            actor=keeper,
            unit_id=unit.pk,
            expected_revision=unit.revision,
            reason=REASON,
            symbol="mmol/L",
            ucum_code="mmol/l",
        )
    if correction == "new-record":
        replacement = create_unit(actor=keeper, code="NEW-MMOL-L", symbol="mmol/L", reason=REASON)
        return update_component(
            actor=keeper,
            component_id=potassium.pk,
            expected_revision=potassium.revision,
            reason=REASON,
            unit=replacement,
        )
    return potassium


def windows(component):
    return [
        (species, str(low), str(high), first, end, unit)
        for species, low, high, first, end, unit in component.reference_intervals.order_by(
            "species__code", "valid_from"
        ).values_list("species__code", "low", "high", "valid_from", "valid_to", "unit_id")
    ]


def assert_interval_audit(keeper, count, scheduled):
    rows = list(ReferenceInterval.objects.select_related("component", "species"))
    assert len(rows) == count
    events = AuditEvent.objects.filter(object_type=INTERVAL_TYPE)
    created = events.filter(action="referenceinterval.created")
    assert created.count() == count
    assert not events.exclude(actor=keeper).exists()
    creations = {event.object_id: event.after for event in created}
    assert creations.keys() == {str(row.pk) for row in rows}

    # Demo potassium is initially open and then given its end. Its separately created
    # successor has no update. Historical glucose already has its end when it is created.
    ended = []
    for row in rows:
        assert row.is_demo and row.created_by_id == keeper.pk and row.source == SOURCE
        event = creations[str(row.pk)]
        assert event["is_demo"] is True
        assert event["unit"] == row.unit_id == row.component.unit_id
        assert event["valid_from"] == row.valid_from.isoformat()
        assert (event["low"], event["high"]) == (
            None if row.low is None else str(row.low),
            str(row.high),
        )
        if row.component.code == "K" and row.species.code == "CAT" and row.valid_to == scheduled:
            ended.append(row)
            assert event["valid_to"] is None
        else:
            assert event["valid_to"] == (row.valid_to.isoformat() if row.valid_to else None)

    updates = list(events.exclude(action="referenceinterval.created"))
    assert len(updates) == len(ended)
    if ended:
        (event,) = updates
        (current,) = ended
        assert event.action == "referenceinterval.updated"
        assert event.object_id == str(current.pk)
        assert event.before == creations[event.object_id]
        assert event.after == {**event.before, "valid_to": scheduled.isoformat(), "revision": 2}
