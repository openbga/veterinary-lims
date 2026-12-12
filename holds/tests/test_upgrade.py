"""An existing release and its deliveries survive installation unchanged."""

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from core.models import AuditEvent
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
