"""Transactions against real PostgreSQL, including simultaneous first entries."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.specimen_models import Specimen
from accessions.tests.test_check_derived_upgrade_from_main import RETENTION, RETENTION_LEAF
from core.models import AuditEvent
from reports.models import ReportVersion
from reports.tests.test_upgrade import rows
from retention import selectors, services
from retention.models import Event, Kind, RetentionClass, Schedule
from retention.tests.conftest import event, facts, policy
from retention.tests.test_cancelled_records import cancel

pytestmark = pytest.mark.django_db(transaction=True)


def simultaneous(save):
    common = Barrier(2)

    def attempt(name):
        try:
            common.wait(timeout=30)
            save(name)
            return "saved"
        except ValidationError as exc:
            assert exc.messages == [services.STALE]
            return "stale"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(attempt, ("Example A", "Example B"), timeout=60))
    assert sorted(answers) == ["saved", "stale"]


def test_concurrent_first_class_then_first_location(sup, tech, specimen, first, final):
    test = first.test
    original = selectors.class_claim(test, None)
    simultaneous(
        lambda name: services.set_class(
            actor=sup,
            test_id=test.pk,
            claim=original,
            days=2,
            name=name,
            reason="Synthetic example",
        )
    )
    assert RetentionClass.objects.get().number == 1
    shown = facts(specimen).claim(Kind.LOCATION)
    simultaneous(
        lambda name: services.record(
            actor=tech,
            specimen_id=specimen.pk,
            claim=shown,
            kind=Kind.LOCATION,
            location=name,
            occurred_at=timezone.now(),
        )
    )
    assert Event.objects.count() == 1
    assert AuditEvent.objects.filter(action__startswith="retention.").count() == 2


def test_concurrent_outcome_has_one_writer(scheduled, specimen, tech, monkeypatch):
    from accessions.days import day_start

    now = day_start(scheduled.due_on)
    monkeypatch.setattr(timezone, "now", lambda: now)
    shown = facts(specimen).claim(Kind.DISPOSAL)
    simultaneous(
        lambda _: services.record(
            actor=tech, specimen_id=specimen.pk, claim=shown, kind=Kind.DISPOSAL, occurred_at=now
        )
    )
    assert Event.objects.count() == 1
    assert AuditEvent.objects.filter(action="retention.disposal").count() == 1


def test_stronger_isolation_is_refused_before_writing(sup, first):
    test = first.test
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        with pytest.raises(ValidationError, match="READ COMMITTED"):
            policy(sup, test)
    assert not RetentionClass.objects.exists()


def test_upgrade_creates_no_schedules_and_preserves_existing_reports(final, first, sup):
    def stored():
        return (
            list(ReportVersion.objects.values_list("pk", "pdf_sha256", "content_sha256")),
            list(Specimen.objects.order_by("pk").values_list("pk", "revision")),
        )

    before = stored()
    leaves = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate([("retention", None)])
        assert stored() == before
        MigrationExecutor(connection).migrate(leaves)
        assert stored() == before
        assert not Schedule.objects.exists()
        assert not RetentionClass.objects.exists()
        assert selectors.specimens().get().due_day is None
        policy(sup, first.test)
        with pytest.raises(DatabaseError, match="history exists"):
            MigrationExecutor(connection).migrate([("retention", None)])
        assert RetentionClass.objects.count() == 1
        assert stored() == before
    finally:
        MigrationExecutor(connection).migrate(leaves)


def test_reverse_refuses_when_only_a_retention_audit_link_exists(sup):
    audit = AuditEvent.objects.create(
        actor=sup, action="retention.correction", object_type="retention.event", object_id="100001"
    )
    assert not Event.objects.exists()
    with pytest.raises(DatabaseError, match="history exists"):
        MigrationExecutor(connection).migrate([("retention", None)])
    assert RETENTION in MigrationExecutor(connection).loader.applied_migrations
    assert AuditEvent.objects.filter(pk=audit.pk).exists()
    assert not Event.objects.exists()


def test_cancellation_rule_round_trip_preserves_location_and_audit(sup, tech, specimen, accession):
    when = timezone.now()
    event(tech, specimen, Kind.LOCATION, occurred_at=when, location="REF-A")
    cancel(sup, accession)
    before = rows(Event, AuditEvent)

    def insert():
        Event.objects.create(
            specimen=specimen,
            kind=Kind.LOCATION,
            occurred_at=when,
            location="REF-B",
            recorded_by=tech,
            recorded_at=when,
        )

    try:
        MigrationExecutor(connection).migrate([RETENTION])
        applied = MigrationExecutor(connection).loader.applied_migrations
        assert RETENTION in applied and RETENTION_LEAF not in applied
        assert rows(Event, AuditEvent) == before
        # Prove the old rule is back without leaving an unaudited entry behind.
        with transaction.atomic():
            insert()
            transaction.set_rollback(True)
    finally:
        MigrationExecutor(connection).migrate([RETENTION_LEAF])

    with pytest.raises(IntegrityError, match="specimen history"), transaction.atomic():
        insert()
    assert rows(Event, AuditEvent) == before
