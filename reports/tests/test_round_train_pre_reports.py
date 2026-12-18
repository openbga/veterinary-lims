"""T2 evidence from the real PostgreSQL schema before the reports tables exist."""

from functools import partial

import pytest
from django.apps import apps
from django.db import ProgrammingError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings
from django.test.utils import CaptureQueriesContext

from accessions import orders
from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.migration_helpers import current_subject_columns
from accessions.tests.order_fixtures import place
from authorizations.models import Authorization, Withdrawal
from catalog.tests.titre_migrations import before_titre_settings
from core.models import AuditEvent
from reports.selectors import reported_status
from results.tests.conftest import enter
from results.tests.titre_migrations import before_titre_results


@pytest.fixture
def predecessor_schema():
    """The 5b08fdb app leaves, with the report reader still registered."""
    for target in (
        ("reports", None),
        ("jobs", "0001_initial"),
        ("catalog", "0008_panel_rules"),
        ("animals", "0005_species_and_breed_keep_their_ids"),
        ("results", "0002_result_database_rules"),
        ("accounts", "0004_single_sign_on"),
        ("accessions", "0032_order_panel_rules"),
    ):
        MigrationExecutor(connection).migrate([target])
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(cursor, "accessions_subject")
        names = {c.name for c in columns}
        assert "group_id" not in names and "amended_name" not in names
    # Today's fixtures and service reads use the later subject columns. This check exercises
    # them without report tables. The archived seed checks use the exact predecessor schema.
    # Today's result entry also needs a personal grant. The register's migration follows the
    # catalog's later rules and was reversed with them: keep its tables for this check only.
    register = (Authorization, Withdrawal)
    assert not {m._meta.db_table for m in register} & set(connection.introspection.table_names())
    with connection.schema_editor() as schema:
        for model in register:
            schema.create_model(model)
    try:
        with (
            current_subject_columns(),
            before_titre_settings(),
            modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing"]}),
        ):
            yield
    finally:
        with connection.schema_editor() as schema:
            for model in reversed(register):
                schema.delete_model(model)


@pytest.mark.django_db(transaction=True)
def test_order_and_results_services_work_in_the_predecessor_schema(
    predecessor_schema, specimen, panel, tech, monkeypatch
):
    assert apps.is_installed("reports")
    assert reported_status in orders.REPORTED_STATUS.values()
    names = set(connection.introspection.table_names())
    assert {"accessions_orderedtest", "results_result"} <= names
    assert {"reports_reportversion", "reports_reportedorder"}.isdisjoint(names)
    assert Accession.objects.get(pk=specimen.accession_id).status == Status.RECEIVED

    with monkeypatch.context() as forced:
        # Exercise the existing report-reader branch on ordinary ordering, as an unconditional
        # reader would. Everything else follows the actual order service and uses PostgreSQL.
        forced.setattr(orders, "follow_orders", partial(orders.follow_orders, released=True))
        with (
            CaptureQueriesContext(connection) as attempted,
            pytest.raises(ProgrammingError, match="reports_reportversion") as failure,
        ):
            place(tech, specimen, panel)
    assert failure.value.__cause__.sqlstate == "42P01"  # undefined_table
    assert any('FROM "reports_reportversion"' in query["sql"] for query in attempted)
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()

    with before_titre_results(), CaptureQueriesContext(connection) as normal:
        (order,) = place(tech, specimen, panel)
        assert Accession.objects.get(pk=specimen.accession_id).status == Status.RECEIVED
        enter(tech, order, {"ALB": "31.5"})
    assert not any('"reports_reportversion"' in query["sql"] for query in normal)
    order.refresh_from_db()
    assert order.status == OrderStatus.IN_PROGRESS
    assert Accession.objects.get(pk=specimen.accession_id).status == Status.IN_PROGRESS
    assert AuditEvent.objects.get(action="orderedtest.ordered").object_id == str(order.pk)
    change = AuditEvent.objects.get(action="accession.status_followed")
    assert (change.before["status"], change.after["status"]) == (
        Status.RECEIVED,
        Status.IN_PROGRESS,
    )
