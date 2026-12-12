"""The upgrade path to the method register: a database at catalog 0008 with seeded tests and
revisions moves to 0016 without changing a row, its revisions name no method, every test it holds
is refused as an order until approval, and no migration records an approval. Synthetic data only.

The historical seed runs on catalog 0008. It includes individual and panel orders, results and
released reports. The upgrade must leave their records and released bytes unchanged."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection

from accessions.order_models import OrderedTest
from catalog.method_models import Method
from catalog.models import Test, TestRevision
from core.models import AuditEvent
from reports.models import ReportVersion

from .method_helpers import ask
from .migration_helpers import predecessor_revisions

pytestmark = pytest.mark.django_db(transaction=True)

NEW_TABLES = {"catalog_method", "catalog_methodevidence", "catalog_methodcorrection"}
METHOD_OBJECTS = ("catalog.method", "catalog.methodevidence", "catalog.methodcorrection")
LATEST = "0016"


def migrate(number):
    call_command("migrate", "catalog", number, interactive=False, verbosity=0, stdout=StringIO())


def seed():
    call_command("seed_demo", verbosity=0, stdout=StringIO())


def snapshot():
    """Read the stored rows directly, including orders, results and released report bytes.
    Check each revision's added method reference before comparing the original columns."""
    out = {}
    names = sorted(
        name
        for name in connection.introspection.table_names()
        if name.startswith(
            ("catalog_", "core_", "accounts_", "results_", "reports_", "accessions_orderedtest")
        )
        and name not in NEW_TABLES
    )
    with connection.cursor() as cursor:
        for table in names:
            cursor.execute(f'SELECT * FROM "{table}" ORDER BY 1')
            columns = [column.name for column in cursor.description]
            rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
            if table == "catalog_testrevision":
                for row in rows:
                    assert row.pop("method_id", None) is None
            out[table] = rows
    return out


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")


@pytest.fixture
def at_0008(demo_env):
    """Seed the demonstration with the writers of the release before the register."""
    try:
        migrate("0008")
        assert not NEW_TABLES & set(connection.introspection.table_names())
        with predecessor_revisions():
            seed()
        assert Test.objects.exists() and TestRevision.objects.exists()
        assert OrderedTest.objects.filter(panel_revision__isnull=False).exists()
        assert OrderedTest.objects.filter(panel_revision__isnull=True).exists()
        assert ReportVersion.objects.exists()
        yield snapshot()
    finally:
        migrate(LATEST)


def test_the_upgrade_changes_no_existing_row_and_no_revision_names_a_method(at_0008):
    assert at_0008["catalog_testrevision"] and at_0008["catalog_test"]
    migrate(LATEST)
    assert NEW_TABLES <= set(connection.introspection.table_names())
    assert snapshot() == at_0008  # compares every row, a revision's method (empty) left out
    assert not TestRevision.objects.exclude(method=None).exists()
    assert not Method.objects.exists()


def test_the_upgrade_records_no_approval_and_no_event_of_the_register(at_0008):
    migrate(LATEST)
    assert not AuditEvent.objects.filter(action__startswith="method").exists()
    assert not AuditEvent.objects.filter(object_type__in=METHOD_OBJECTS).exists()
    assert not Method.objects.filter(status="approved").exists()


def test_every_test_it_holds_is_refused_even_with_the_obsolete_setting(at_0008, settings):
    migrate(LATEST)
    tests = list(Test.objects.order_by("pk"))
    assert len(tests) >= 9
    for test in tests:
        answer = ask(test)
        assert not answer.allowed and "none has been recorded" in answer.reason, test.code
        assert answer.method is None and answer.revision_id == test.current_revision_id
    settings.ORDER_TESTS_WITHOUT_METHOD = True
    for test in tests:
        answer = ask(test)
        assert not answer.allowed and answer.method is None, test.code
        assert "none has been recorded" in answer.reason, test.code
    assert not Method.objects.exists()  # asking records nothing


def test_the_new_seed_on_an_existing_demonstration_adds_no_methods_and_changes_nothing(at_0008):
    """The method seed writes only for the tests the demonstration's catalog seed
    creates in the same run. On a demonstration seeded before the register, seed_demo finds its
    catalog there and adds no method (the methods come with the next reset), and changes
    nothing."""
    migrate(LATEST)
    events = AuditEvent.objects.count()
    seed()
    assert not Method.objects.exists() and AuditEvent.objects.count() == events
    after = snapshot_without_register_effects()
    for table in (
        "catalog_test",
        "catalog_testrevision",
        "catalog_component",
        "catalog_section",
        "catalog_unit",
        "catalog_referenceinterval",
    ):
        assert after[table] == at_0008[table], table


def snapshot_without_register_effects():
    """The snapshot, apart from a revision's method (the seed's approvals name one)."""
    out = {}
    with connection.cursor() as cursor:
        for table in (
            "catalog_test",
            "catalog_testrevision",
            "catalog_component",
            "catalog_section",
            "catalog_unit",
            "catalog_referenceinterval",
        ):
            cursor.execute(f'SELECT * FROM "{table}" ORDER BY 1')
            columns = [column.name for column in cursor.description]
            rows = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
            for row in rows:
                row.pop("method_id", None)
            out[table] = rows
    return out


def test_a_laboratorys_own_tests_are_unchanged_by_a_round_trip_through_0008(
    antibody_test, settings
):
    """Tests the laboratory made itself (no demonstration): down to 0008 and up again, every row is
    as it was and the test is refused as an order until a method is approved."""
    before = snapshot()
    try:
        migrate("0008")
        assert not NEW_TABLES & set(connection.introspection.table_names())
    finally:
        migrate(LATEST)
    assert snapshot() == before
    answer = ask(antibody_test)
    assert not answer.allowed and "none has been recorded" in answer.reason
    settings.ORDER_TESTS_WITHOUT_METHOD = True
    assert not ask(antibody_test).allowed
