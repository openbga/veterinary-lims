"""An existing release and its deliveries survive installation unchanged."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from core.models import AuditEvent
from holds.migrations import _rules
from holds.models import Hold
from holds.tests.examples import place
from reports.models import ReportDelivery, ReportedOrder, ReportVersion
from reports.tests.delivery_examples import grant, publish
from reports.tests.test_upgrade import rows

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = [("holds", None)]


def test_before_and_after_installation(accession, reviewed_order, releaser, other, cs, sup):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    earlier = ReportVersion, ReportedOrder, ReportDelivery, AuditEvent
    try:
        MigrationExecutor(connection).migrate(BEFORE)
        assert "holds_hold" not in connection.introspection.table_names()
        with modify_settings(INSTALLED_APPS={"remove": "holds"}):
            grant(cs, accession, other)
            version = publish(releaser, accession)
            assert version.deliveries.count() == 1
            frozen = rows(*earlier)
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert not Hold.objects.exists() and rows(*earlier) == frozen
    hold = place(sup, reviewed_order)
    with pytest.raises(IntegrityError, match="Keep the result holds"):
        MigrationExecutor(connection).migrate(BEFORE)
    # Without run holds, 0002 reverses before 0001 refuses: the holds stay, as 0001 left them.
    MigrationExecutor(connection).migrate(latest)
    assert Hold.objects.get() == hold
    frozen.pop(AuditEvent._meta.label)  # Placing a hold appended its own audit event.
    assert rows(*earlier[:-1]) == frozen


def test_audit_history_alone_also_prevents_downgrade(sup):
    AuditEvent.objects.create(
        actor=sup, object_type="holds.hold", object_id="1", action="hold.placed"
    )
    with pytest.raises(IntegrityError, match="Keep the result holds"):
        MigrationExecutor(connection).migrate(BEFORE)
    assert not Hold.objects.exists()


def _guard_source():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_get_functiondef('holds_check_result'::regproc)")
        return cursor.fetchone()[0]


def _first_guard_source():
    """The guard exactly as holds.0001 creates it, read back inside a rolled-back transaction."""
    start = _rules.CREATE.index("CREATE FUNCTION holds_check_result()")
    end = _rules.CREATE.index("$$ LANGUAGE plpgsql;", start) + len("$$ LANGUAGE plpgsql;")
    sql = _rules.CREATE[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql)
        source = _guard_source()
        transaction.set_rollback(True)
    return source


def test_run_holds_keep_their_migration_and_reversing_restores_the_guard(sup, tech, panel, order):
    from runs.tests.conftest import new_run

    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    assert "runs_position" in _guard_source()
    try:
        MigrationExecutor(connection).migrate([("holds", "0001_result_holds")])
        assert _guard_source() == _first_guard_source()
        assert "runs_position" not in _guard_source()
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert "runs_position" in _guard_source()
    hold = place(sup, run_id=new_run(tech, panel).pk)
    with pytest.raises(IntegrityError, match="Keep the run holds"):
        MigrationExecutor(connection).migrate([("holds", "0001_result_holds")])
    assert Hold.objects.get() == hold and "runs_position" in _guard_source()
