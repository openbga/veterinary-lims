"""An order-release demo keeps its frozen orders and history when turnaround is installed."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.specimen_models import Specimen
from accessions.tests.conftest import PASSWORD
from accounts.models import User
from catalog.models import TestRevision
from core import demo, seeding
from core.models import AuditEvent, Lab
from turnaround.models import Completion, Holiday, Target, WorkingWeek
from turnaround.selectors import monthly_counts


def rows(*models):
    return {m._meta.label: list(m.objects.order_by("pk").values()) for m in models}


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db(transaction=True)
def test_upgrade_preserves_an_order_release_demo_and_records_only_observed_completions(monkeypatch):
    graph = MigrationExecutor(connection).loader.graph
    latest = graph.leaf_nodes()
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    try:
        # Ruled (26): an order release has neither turnaround nor results (a later item).
        MigrationExecutor(connection).migrate([("turnaround", None), ("results", None)])
        with (
            monkeypatch.context() as previous,
            modify_settings(INSTALLED_APPS={"remove": "billing"}),
        ):
            previous.setattr(
                seeding,
                "SEED_APPS",
                tuple(
                    app
                    for app in seeding.SEED_APPS
                    if app not in ("turnaround", "results", "exports")
                ),
            )
            # Ruled (26): nor the derived specimens item's preparations and their order.
            previous.setattr("accessions.seed.seed_derived_specimens", lambda *_: None)
            call_command("seed_demo", verbosity=0, stdout=StringIO())
        assert demo.is_sealed(Lab.objects.get())
        assert OrderedTest.objects.count() == 7
        historical = OrderedTest.objects.get(test__code="CHEM", status=OrderStatus.ORDERED)
        outstanding = OrderedTest.objects.get(test__code="CBC", status=OrderStatus.ORDERED)
        historical_order = OrderedTest.objects.filter(pk=historical.pk)
        current_order = OrderedTest.objects.filter(pk=outstanding.pk)
        historical_order.update(status=OrderStatus.COMPLETE)
        original = (Lab, Accession, Specimen, TestRevision, OrderedTest, AuditEvent)
        before = rows(*original)

        # Ruled (26): install every leaf compatible with the results release before review.
        # Reports and conditions depend on the review rules that prevent this test's direct
        # status transitions. Follow those dependencies across apps, including indirect ones.
        needs_review = set(graph.backwards_plan(("results", "0003_review_and_completion")))
        without_review = [node for node in latest if node not in needs_review] + [
            ("results", "0002_result_database_rules")
        ]
        MigrationExecutor(connection).migrate(without_review)
        applied = MigrationExecutor(connection).loader.applied_migrations
        assert set(without_review).issubset(applied)
        assert needs_review.isdisjoint(applied)
        tables = set(connection.introspection.table_names())
        assert {"turnaround_completion", "results_result"} <= tables
        assert {
            "results_review",
            "results_ordercompletion",
            "reports_reportversion",
            "conditions_match",
        }.isdisjoint(tables)

        assert rows(*original) == before
        assert not any(rows(Completion, Holiday, Target, WorkingWeek).values())
        historical_order.update(status=OrderStatus.REVIEWED)
        assert not Completion.objects.filter(order=historical).exists()
        with modify_settings(INSTALLED_APPS={"remove": "billing"}):
            call_command("seed_demo", verbosity=0, stdout=StringIO())
        supervisor = User.objects.get(username="demo_supervisor")
        counts = monthly_counts(supervisor, laboratory_date(historical.accession.received_at))
        chemistry = next(row for row in counts if row["test_code"] == "CHEM")
        assert (chemistry["on_time"], chemistry["late"], chemistry["unknown_completion"]) == (
            0,
            0,
            1,
        )

        # Reopening a historical order preserves the gap in its first completion history.
        historical_order.update(status=OrderStatus.IN_PROGRESS)
        assert Completion.objects.get(order=historical).completed_at is None
        historical_order.update(status=OrderStatus.COMPLETE)
        assert Completion.objects.get(order=historical).completed_at is None
        recounted = monthly_counts(supervisor, laboratory_date(historical.accession.received_at))
        assert next(row for row in recounted if row["test_code"] == "CHEM") == chemistry

        # A direct timestamp cannot be attached to an open order. The transition records its
        # own instant and rolls it back with the order if the caller's transaction aborts.
        with pytest.raises(IntegrityError), transaction.atomic():
            Completion.objects.create(order=outstanding, completed_at=timezone.now())
        with transaction.atomic():
            current_order.update(status=OrderStatus.COMPLETE)
            assert Completion.objects.filter(order=outstanding).exists()
            transaction.set_rollback(True)
        assert current_order.get().status == OrderStatus.ORDERED
        assert not Completion.objects.filter(order=outstanding).exists()

        # Use the same PostgreSQL clock as the transition, independent of the Python test clock.
        with connection.cursor() as cursor:
            cursor.execute("SELECT clock_timestamp()")
            earliest = cursor.fetchone()[0]
            current_order.update(status=OrderStatus.COMPLETE)
            cursor.execute("SELECT clock_timestamp()")
            latest_possible = cursor.fetchone()[0]
        stamp = Completion.objects.get(order=outstanding)
        first = stamp.completed_at
        assert earliest <= first <= latest_possible
        for status in (OrderStatus.REVIEWED, OrderStatus.IN_PROGRESS, OrderStatus.COMPLETE):
            current_order.update(status=status)
            stamp.refresh_from_db()
            assert stamp.completed_at == first
        with pytest.raises(IntegrityError), transaction.atomic():
            Completion.objects.filter(pk=stamp.pk).update(completed_at=historical.ordered_at)
        with pytest.raises(IntegrityError), transaction.atomic():
            Completion.objects.filter(pk=stamp.pk).delete()
        stamp.refresh_from_db()
        assert stamp.completed_at == first
    finally:
        MigrationExecutor(connection).migrate(latest)
