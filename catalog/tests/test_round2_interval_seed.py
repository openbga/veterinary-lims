"""Second review of the demonstration interval seed on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.db import DataError, connection
from django.utils import timezone

from accounts.models import User
from animals.models import Breed, Species
from animals.services import update_breed
from catalog import demo_intervals, intervals
from catalog.demo_intervals import DEMO_INTERVALS, REPLACED, SCHEDULED, SOURCE
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import update_component, update_test
from catalog.models import Component, TestRevision, Unit
from catalog.models import Test as LabTest
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)

INTERVAL_TYPE = ReferenceInterval._meta.label_lower
EDIT_REASON = "Synthetic edit made before the reference interval upgrade"


@pytest.fixture(autouse=True)
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def run_demo(command="seed_demo"):
    output = StringIO()
    options = {"interactive": False} if command == "reset_demo" else {}
    call_command(command, verbosity=0, stdout=output, **options)
    return output.getvalue()


def seed_legacy_demo(monkeypatch):
    with monkeypatch.context() as legacy:
        legacy.setattr(demo_intervals, "seed_reference_intervals", lambda ctx: None)
        run_demo()
    assert not ReferenceInterval.objects.exists()


def catalog_state():
    return tuple(
        list(model.objects.order_by("pk").values())
        for model in (
            Species,
            Breed,
            Unit,
            Component,
            LabTest,
            LabTest.species.through,
            TestRevision,
        )
    )


def records(model):
    return list(model.objects.order_by("pk").values())


def interval_events():
    return AuditEvent.objects.filter(object_type=INTERVAL_TYPE)


def assert_demo_audits(count, *, scheduled):
    rows = ReferenceInterval.objects.all()
    assert rows.count() == count
    assert (
        rows.filter(is_demo=True, created_by__username="demo_supervisor", source=SOURCE).count()
        == count
    )
    created = interval_events().filter(action="referenceinterval.created")
    assert created.count() == count
    assert set(created.values_list("object_id", flat=True)) == {str(row.pk) for row in rows}
    assert created.filter(actor__username="demo_supervisor", after__is_demo=True).count() == count
    assert interval_events().count() == count + int(scheduled)


def test_upgrade_adds_each_eligible_interval_and_preserves_combined_demo_edits(monkeypatch):
    seed_legacy_demo(monkeypatch)
    keeper = User.objects.get(username="demo_supervisor")
    dog = Species.objects.get(code="DOG")
    white_cells = Component.objects.get(test__code="CBC", code="WBC")
    shepherd = Breed.objects.get(species=dog, name="German Shepherd Dog")
    chemistry = LabTest.objects.get(code="CHEM")
    update_component(
        actor=keeper,
        component_id=white_cells.pk,
        expected_revision=white_cells.revision,
        reason=EDIT_REASON,
        is_active=False,
    )
    update_breed(
        actor=keeper,
        breed_id=shepherd.pk,
        expected_revision=shepherd.revision,
        reason=EDIT_REASON,
        name="Synthetic Shepherd Breed",
    )
    update_test(
        actor=keeper,
        test_id=chemistry.pk,
        expected_revision=chemistry.revision,
        reason=EDIT_REASON,
        species=[dog],
    )
    before_catalog = catalog_state()
    before_audit = records(AuditEvent)

    output = run_demo()

    # Compare identities and exact limits so an extra row cannot conceal a missing interval.
    expected = {
        (test, code, species, low, high)
        for test, code, species, low, high, subject in DEMO_INTERVALS
        if code != "WBC" and "breed" not in subject and (test, species) != ("CHEM", "CAT")
    }
    expected.update(
        ("CHEM", "GLU", "DOG", low, high) for low, high in [("65", "125"), ("70", "135")]
    )
    actual = {
        (test, code, species, None if low is None else str(low), str(high))
        for test, code, species, low, high in ReferenceInterval.objects.values_list(
            "component__test__code", "component__code", "species__code", "low", "high"
        )
    }
    assert actual == expected
    assert "14 of 35 demonstration intervals left out" in output
    assert_demo_audits(21, scheduled=False)
    assert catalog_state() == before_catalog
    assert (
        list(AuditEvent.objects.exclude(object_type=INTERVAL_TYPE).order_by("pk").values())
        == before_audit
    )

    before_intervals, before_audit = records(ReferenceInterval), records(AuditEvent)
    assert "demonstration intervals left out" not in run_demo()
    assert records(ReferenceInterval) == before_intervals
    assert records(AuditEvent) == before_audit


@pytest.mark.parametrize("laboratory_window", ["current", "future"])
def test_upgrade_keeps_each_eligible_scheduled_interval_after_a_concurrent_save(
    monkeypatch, laboratory_window
):
    seed_legacy_demo(monkeypatch)
    keeper = User.objects.get(username="demo_supervisor")
    cat = Species.objects.get(code="CAT")
    potassium = Component.objects.get(test__code="CHEM", code="K")
    day = intervals.today()
    replacement_day = day + timedelta(days=30)
    valid_from, valid_to = (
        (day - timedelta(days=700), replacement_day)
        if laboratory_window == "current"
        else (replacement_day, None)
    )
    laboratory = None

    def add_laboratory_interval():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '5s'")
            return intervals.create_interval(
                actor=keeper,
                component=potassium,
                # The laboratory's own limits, typed for the unit the component has (round 3).
                # A complete claim of the unit wording the limits were typed for (round 3).
                unit_shown=intervals.UnitShown(potassium.unit_id, potassium.unit.revision),
                species=cat,
                low="3.7",
                high="5.6",
                source="Synthetic laboratory limits",
                valid_from=valid_from,
                valid_to=valid_to,
            )
        finally:
            connection.close()

    def commit_after_the_empty_table_check():
        nonlocal laboratory
        with ThreadPoolExecutor(max_workers=1) as worker:
            laboratory = worker.submit(add_laboratory_interval).result(timeout=10)
        return day

    monkeypatch.setattr(demo_intervals, "intervals_today", commit_after_the_empty_table_check)
    output = run_demo()

    windows = {
        "current": intervals.interval_for(
            potassium, species=cat, on=replacement_day - timedelta(days=1)
        ),
        "future": intervals.interval_for(potassium, species=cat, on=replacement_day),
    }
    assert windows[laboratory_window] == laboratory and not laboratory.is_demo
    demo_window = "future" if laboratory_window == "current" else "current"
    assert windows[demo_window] is not None, output
    assert windows[demo_window].is_demo
    assert windows["current"].valid_to == windows["future"].valid_from == replacement_day
    assert "1 of 35 demonstration intervals left out" in output


@pytest.mark.parametrize("command", ["seed_demo", "reset_demo"])
def test_database_failure_after_interval_and_audit_writes_rolls_back_seed_or_reset(
    monkeypatch, command
):
    if command == "seed_demo":
        seed_legacy_demo(monkeypatch)
    else:
        run_demo()
    before_catalog = catalog_state()
    before_intervals, before_audit = records(ReferenceInterval), records(AuditEvent)
    real_record_event = intervals.record_event
    written = []

    def fail_after_third_event(**event):
        real_record_event(**event)
        written.append(event["obj"].pk)
        if len(written) == 3:
            assert ReferenceInterval.objects.count() == interval_events().count() == 3
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 / 0")

    with monkeypatch.context() as failure:
        failure.setattr(intervals, "record_event", fail_after_third_event)
        with pytest.raises(DataError, match="division by zero"):
            run_demo(command)

    assert len(written) == 3
    assert catalog_state() == before_catalog
    assert records(ReferenceInterval) == before_intervals
    assert records(AuditEvent) == before_audit
    run_demo(command)
    assert_demo_audits(35, scheduled=True)


@pytest.mark.parametrize("zone", ["Pacific/Honolulu", "Pacific/Kiritimati"])
def test_seed_and_reset_use_their_local_day_at_midnight_in_read_committed(
    settings, monkeypatch, zone
):
    with connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_DATE, current_setting('transaction_isolation')")
        database_day, isolation = cursor.fetchone()
    assert isolation == "read committed"
    settings.TIME_ZONE = zone
    local_day = database_day - timedelta(days=1) if zone == "Pacific/Honolulu" else database_day
    stamp = datetime.combine(local_day, time(23, 59, 59), ZoneInfo(zone)).astimezone(UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)

    with timezone.override("UTC"):
        run_demo()
        assert_date_windows(local_day)
        stamp += timedelta(seconds=1)
        run_demo("reset_demo")
        assert_date_windows(local_day + timedelta(days=1))


def assert_date_windows(day):
    assert_demo_audits(len(DEMO_INTERVALS) + 2 * (len(REPLACED) + len(SCHEDULED)), scheduled=True)
    assert set(ReferenceInterval.objects.values_list("valid_from", flat=True)) == {
        day - timedelta(days=730),
        day - timedelta(days=365),
        day + timedelta(days=30),
    }
    potassium = Component.objects.get(test__code="CHEM", code="K")
    cat = Species.objects.get(code="CAT")
    next_month = day + timedelta(days=30)
    before = intervals.interval_for(potassium, species=cat, on=next_month - timedelta(days=1))
    after = intervals.interval_for(potassium, species=cat, on=next_month)
    assert before.valid_to == after.valid_from == next_month
    assert (str(before.low), str(after.low)) == ("3.5", "3.6")
    update = interval_events().get(action="referenceinterval.updated")
    assert (update.object_id, update.after["valid_to"]) == (str(before.pk), next_month.isoformat())


@pytest.fixture
def glucose_with_edited_unit(monkeypatch):
    seed_legacy_demo(monkeypatch)
    keeper = User.objects.get(username="demo_supervisor")
    glucose = Component.objects.select_related("unit").get(test__code="CHEM", code="GLU")
    assert glucose.unit.symbol == "mg/dL"
    glucose = update_component(
        actor=keeper,
        component_id=glucose.pk,
        expected_revision=glucose.revision,
        reason=EDIT_REASON,
        unit=Unit.objects.get(symbol="mmol/L"),
    )
    return keeper, glucose


def test_new_limits_entered_in_the_current_unit_use_that_unit(glucose_with_edited_unit):
    keeper, glucose = glucose_with_edited_unit
    entry = intervals.create_interval(
        actor=keeper,
        component=glucose,
        # New limits typed for the current unit, said so (round 3: the claim is required).
        unit_shown=intervals.UnitShown(glucose.unit_id, glucose.unit.revision),
        species=Species.objects.get(code="DOG"),
        low="3.5",
        high="6.2",
        source="Synthetic entry in the current unit",
        valid_from=intervals.today(),
    )
    assert entry.unit.symbol == "mmol/L"
    assert interval_events().get().after["unit"] == glucose.unit_id


def test_upgrade_does_not_retag_hardcoded_demo_limits_with_a_different_unit(
    glucose_with_edited_unit,
):
    _, glucose = glucose_with_edited_unit

    output = run_demo()

    glucose.refresh_from_db()
    assert glucose.unit.symbol == "mmol/L"
    relabeled = list(
        glucose.reference_intervals.values_list("species__code", "low", "high", "unit__symbol")
    )
    assert relabeled == []
    assert "3 of 35 demonstration intervals left out" in output
    assert_demo_audits(32, scheduled=True)


def test_clean_upgrade_seed_at_each_utc_hour(settings, monkeypatch):
    from django.db import transaction

    seed_legacy_demo(monkeypatch)
    settings.TIME_ZONE = "America/New_York"
    with connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_DATE")
        server_day = cursor.fetchone()[0]
    with timezone.override("Asia/Tokyo"):
        for hour in range(24):
            stamp = datetime.combine(server_day, time(hour, 30), tzinfo=UTC)
            monkeypatch.setattr(timezone, "now", lambda stamp=stamp: stamp)
            with transaction.atomic():
                assert not ReferenceInterval.objects.exists()
                run_demo()
                assert_date_windows(stamp.astimezone(ZoneInfo(settings.TIME_ZONE)).date())
                transaction.set_rollback(True)
