"""Independent review (2026-12-08): terminology.0001_initial on a database that holds the
demonstration's records, then seed_demo; setup_lab loads no maps; the reverse guard on a database
that has maps. Each test migrates the database forward again in a `finally`.

Synthetic data only (the demonstration seed's invented records and maps).
"""

import io

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor

import core.seeding
from core.models import AuditEvent
from terminology import seed, services
from terminology.models import CodeMap

pytestmark = pytest.mark.django_db(transaction=True)
FULL_SEEDS = core.seeding.SEED_APPS


@pytest.fixture(autouse=True)
def passwords(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def seed_demo(monkeypatch, apps):
    monkeypatch.setattr(core.seeding, "SEED_APPS", apps)
    out = io.StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    return out.getvalue()


def test_the_migration_on_a_seeded_demonstration_then_seed_demo_adds_the_maps_once(monkeypatch):
    earlier = tuple(app for app in FULL_SEEDS if app != "terminology")
    try:
        migrate([("terminology", None)])  # the database before this change
        seed_demo(monkeypatch, earlier)  # a demonstration seeded before the change
        events_before = AuditEvent.objects.count()
        migrate()  # the upgrade
        assert CodeMap.objects.count() == 0  # the migration changes no existing row
        assert AuditEvent.objects.count() == events_before
        printed = seed_demo(monkeypatch, FULL_SEEDS)
        maps = list(CodeMap.objects.all())
        assert len(maps) == len(seed.DEMO_MAPS) + 1 == 14, printed
        assert all(m.is_demo and m.system == services.DEMO_SYSTEM for m in maps)
        assert all(m.code.startswith("DEMO-") for m in maps)
        assert "Left out" not in printed
        seed_demo(monkeypatch, FULL_SEEDS)  # a second run adds nothing
        assert CodeMap.objects.count() == 14
        # Now the reverse is refused and leaves the migration applied.
        with pytest.raises(DatabaseError, match="cannot be unapplied"):
            migrate([("terminology", None)])
        assert CodeMap.objects.count() == 14
    finally:
        migrate()


def test_setup_lab_loads_no_maps(monkeypatch):
    from terminology.tests.conftest import PASSWORD

    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", PASSWORD)
    call_command(
        "setup_lab",
        "--lab-name",
        "Example Veterinary Laboratory",
        "--admin-username",
        "owner",
        "--admin-email",
        "owner@example.invalid",
        stdout=io.StringIO(),
    )
    assert not CodeMap.objects.exists()
    assert not AuditEvent.objects.filter(object_type__startswith="terminology.").exists()
