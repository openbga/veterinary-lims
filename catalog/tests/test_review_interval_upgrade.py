"""PostgreSQL upgrade and reset journeys for the reference interval release."""

from datetime import UTC, datetime, time, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from accessions.tests.migration_helpers import order_panel_column
from accounts.grant_ends import database_today
from accounts.models import User
from accounts.setup import setup_lab
from animals.models import Species
from catalog import seed as catalog_seed
from catalog.demo_catalog import seed_test_catalog
from catalog.interval_models import ReferenceInterval
from catalog.intervals import interval_for, update_interval
from catalog.lab_tests import update_component
from catalog.models import Component, TestRevision
from catalog.tests.titre_migrations import (
    before_titre_settings,
    restore_results_at_interval_release,
)
from core import demo
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab
from results import seed as results_seed


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


pytestmark = pytest.mark.django_db(transaction=True)

TABLE = ReferenceInterval._meta.db_table
INTERVAL_TYPE = ReferenceInterval._meta.label_lower
RULES = {
    "catalog_component_interval_unit",
    "catalog_referenceinterval_check",
    "catalog_referenceinterval_is_fixed",
    "catalog_referenceinterval_is_kept",
}


def migrate(number):
    call_command("migrate", "catalog", number, interactive=False, verbosity=0, stdout=StringIO())
    if number == "0006":
        restore_results_at_interval_release()


def seed():
    # Rule 26: below catalog 0007 the panels item's accessions 0031 (an order's panel) is
    # unapplied with it; today's order seed writes that column, added for the seed alone.
    with order_panel_column(), before_titre_settings():
        call_command("seed_demo", verbosity=0, stdout=StringIO())


def reset():
    with order_panel_column(), before_titre_settings():
        call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture
def before_intervals(interval_release_seed):
    try:
        migrate("0004")
        assert TABLE not in connection.introspection.table_names()
        yield
    finally:
        # Rule 26: back to the latest schema. Catalog 0006 was the latest before the panels item;
        # its 0007 and 0008 (and accessions 0031 and 0032) are not reversed under seeded records.
        call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())


@before_titre_settings()
def catalog_state():
    return (
        list(Component.objects.order_by("pk").values()),
        list(TestRevision.objects.order_by("pk").values()),
    )


def audit_state():
    return list(AuditEvent.objects.order_by("pk").values())


@before_titre_settings()
def interval_state():
    return list(ReferenceInterval.objects.order_by("pk").values())


def interval_rules():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname = ANY(%s)",
            [sorted(RULES)],
        )
        return {row[0] for row in cursor.fetchall()}


@before_titre_settings()
def assert_seeded_intervals(day):
    intervals = ReferenceInterval.objects.all()
    assert intervals.count() == 35
    assert intervals.filter(is_demo=True, created_by__username="demo_supervisor").count() == 35
    events = AuditEvent.objects.filter(object_type=INTERVAL_TYPE)
    assert events.count() == 36
    assert (
        events.filter(
            actor__username="demo_supervisor",
            action="referenceinterval.created",
            after__is_demo=True,
        ).count()
        == 35
    )

    white_cells = intervals.get(component__code="WBC", species__code="DOG")
    assert (str(white_cells.low), str(white_cells.high)) == ("5.50", "16.50")
    assert white_cells.valid_from == day - timedelta(days=365)

    potassium = Component.objects.defer(
        "titre", "calculation", "amount_list", "identification_list"
    ).get(test__code="CHEM", code="K")
    cat = Species.objects.get(code="CAT")
    replacement_day = day + timedelta(days=30)
    current = interval_for(potassium, species=cat, on=replacement_day - timedelta(days=1))
    replacement = interval_for(potassium, species=cat, on=replacement_day)
    assert current.valid_to == replacement.valid_from == replacement_day
    assert (str(current.low), str(replacement.low)) == ("3.5", "3.6")
    return white_cells


@pytest.mark.parametrize(
    ("zone", "hour"),
    [("America/New_York", 4), ("Pacific/Kiritimati", 10), ("Pacific/Honolulu", 10)],
)
@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_upgrade_seed_and_reset_preserve_the_expected_records(
    before_intervals, demo_env, settings, monkeypatch, zone, hour
):
    settings.TIME_ZONE = zone
    stamp = datetime.combine(timezone.now().date(), datetime.min.time(), tzinfo=UTC).replace(
        hour=hour, minute=15
    )
    with timezone.override(zone):
        monkeypatch.setattr(timezone, "now", lambda: stamp)
        with monkeypatch.context() as previous:
            # Prior seed_demo uses this same phase with only the test catalog.
            previous.setattr(catalog_seed, "seed_records", seed_test_catalog)
            previous.setattr(results_seed, "seed_records", lambda ctx: None)  # Rule 26: later
            seed()
        before_catalog, before_audit = catalog_state(), audit_state()
        assert all(before_catalog)
        assert demo.is_sealed(Lab.objects.get())
        with pytest.raises(CommandError, match="migrations the database lacks"):
            reset()
        assert audit_state() == before_audit

        migrate("0006")
        assert interval_rules() == RULES
        assert not ReferenceInterval.objects.exists()
        assert catalog_state() == before_catalog
        assert audit_state() == before_audit

        seed()
        day = stamp.astimezone(ZoneInfo(zone)).date()
        white_cells = assert_seeded_intervals(day)
        assert catalog_state() == before_catalog
        other_events = AuditEvent.objects.exclude(object_type=INTERVAL_TYPE).order_by("pk")
        assert list(other_events.values()) == before_audit

        after_intervals, after_audit = interval_state(), audit_state()
        seed()
        assert interval_state() == after_intervals
        assert audit_state() == after_audit

        with before_titre_settings():
            update_interval(
                actor=white_cells.created_by,
                interval_id=white_cells.pk,
                expected_revision=white_cells.revision,
                source="Synthetic visitor edit",
                reason="Verify reset clears the demo edit and its audit",
            )
        visitor_audit = AuditEvent.objects.get(after__source="Synthetic visitor edit")
        stamp += timedelta(days=1)
        # reset_demo requires the whole installed schema, including dependents of catalog 0006.
        call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
        reset()
        white_cells = assert_seeded_intervals(day + timedelta(days=1))
        assert white_cells.pk == after_intervals[0]["id"]
        assert white_cells.source != "Synthetic visitor edit"
        assert not AuditEvent.objects.filter(pk=visitor_audit.pk).exists()
        assert demo.is_sealed(Lab.objects.get())


def test_setup_lab_ships_no_intervals_and_cannot_be_reset(demo_env):
    setup_lab(
        lab_name=DEMO_LAB_NAME,
        username="upgrade_owner",
        email="owner@example.invalid",
        password="a-long-unique-passphrase-93",
    )
    assert Species.objects.exists()
    assert not Component.objects.filter(kind="titre").exists()
    assert not ReferenceInterval.objects.exists()
    assert not AuditEvent.objects.filter(object_type=INTERVAL_TYPE).exists()
    assert not demo.is_sealed(Lab.objects.get())
    with pytest.raises(CommandError, match="not created by the demonstration seed"):
        reset()


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_upgrade_seed_preserves_a_retired_demo_component(before_intervals, demo_env, monkeypatch):
    with monkeypatch.context() as previous:
        previous.setattr(catalog_seed, "seed_records", seed_test_catalog)
        previous.setattr(results_seed, "seed_records", lambda ctx: None)  # Rule 26: later
        seed()
    with before_titre_settings():
        component = Component.objects.get(test__code="CBC", code="WBC")
        update_component(
            actor=User.objects.get(username="demo_supervisor"),
            component_id=component.pk,
            expected_revision=component.revision,
            reason="Synthetic edit before the reference interval release",
            is_active=False,
        )
    before_catalog = catalog_state()
    migrate("0006")

    seed()

    assert catalog_state() == before_catalog
    assert not ReferenceInterval.objects.filter(component=component).exists()


@pytest.mark.parametrize("zone", ["America/New_York", "Pacific/Kiritimati", "Pacific/Honolulu"])
def test_seed_uses_its_local_day_when_the_database_is_a_day_ahead(
    demo_env, settings, monkeypatch, zone
):
    settings.TIME_ZONE = zone
    day = database_today() - timedelta(days=1)
    stamp = datetime.combine(day, time(23, 59), tzinfo=ZoneInfo(zone)).astimezone(UTC)

    with timezone.override(zone):
        monkeypatch.setattr(timezone, "now", lambda: stamp)
        seed()
        assert_seeded_intervals(day)


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.parametrize("guarded_number", ["0005", "0006"])
@pytest.mark.parametrize("kept", ["row", "audit"])
def test_each_unapply_guard_refuses_to_discard_rows_or_reuse_audited_ids(
    before_intervals, demo_env, monkeypatch, guarded_number, kept
):
    with monkeypatch.context() as previous:
        previous.setattr(catalog_seed, "seed_records", seed_test_catalog)
        previous.setattr(results_seed, "seed_records", lambda ctx: None)  # Rule 26: later
        seed()
    migrate(guarded_number)
    actor = User.objects.get(username="demo_supervisor")
    component = Component.objects.defer(
        "titre", "calculation", "amount_list", "identification_list"
    ).get(test__code="CBC", code="WBC")
    if kept == "row":
        with before_titre_settings():
            ReferenceInterval.objects.create(
                component=component,
                species=Species.objects.get(code="DOG"),
                unit=component.unit,
                low="5.50",
                source="Synthetic data",
                valid_from=timezone.localdate(),
                created_by=actor,
            )
    else:
        AuditEvent.objects.create(
            actor=actor,
            action="referenceinterval.created",
            object_type=INTERVAL_TYPE,
            object_id="1",
            after={"source": "Synthetic audit data"},
        )

    after_intervals, after_audit = interval_state(), audit_state()
    with pytest.raises(DatabaseError, match=rf"catalog\.{guarded_number}_.+ cannot be unapplied"):
        migrate("0004")
    assert interval_state() == after_intervals
    assert audit_state() == after_audit
    assert any(
        app == "catalog" and migration.startswith(guarded_number)
        for app, migration in MigrationRecorder(connection).applied_migrations()
    )
    assert interval_rules() == (RULES if guarded_number == "0006" else set())
