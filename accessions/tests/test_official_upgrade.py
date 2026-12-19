"""Exercise the precise pre-paperwork schema, seeded releases and individual rollback guards."""

import subprocess
import tarfile
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Q

from accessions.models import Accession, OfficialDeclaration, OfficialOrder
from accessions.order_models import OrderedTest
from authorizations.models import Authorization, Withdrawal
from catalog.lab_tests import create_test
from catalog.models import TestRevision
from catalog.tests.migration_helpers import predecessor_revisions
from core.models import AuditEvent
from reports.models import ReportVersion
from reports.tests.test_upgrade import rows
from results.tests.titre_migrations import before_titre_results

from .migration_helpers import before_official_forms
from .test_check_derived_upgrade_from_main import DEMO_PASSWORD, run_main, table_counts

pytest_plugins = ["accessions.tests.order_fixtures"]
# The predecessor's seed counts its own releases, without the indicators' two dated submissions.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("seed_before_indicators"),
]

BASE = "37d9f457"
OLD_ACCESSIONS = ("accessions", "0051_specimen_decided_at_index")
OLD_CATALOG = ("catalog", "0008_panel_rules")
ACCESSIONS = ("accessions", "0057_official_forms")
CATALOG = ("catalog", "0014_official_forms")
REPORTS = ("reports", "0012_official_forms")
RESULT_AUDIT_ACTIONS = {
    "casesummary.recorded",
    "casesummary.signed",
    "ordercomment.written",
    "orderedtest.completed",
    "orderedtest.file_added",
    "orderedtest.file_withdrawn",
    "orderedtest.image_changed",
    "orderedtest.results_started",
    "orderedtest.returned",
    "orderedtest.reviewed",
    "result.changed",
    "result.entered",
}


@pytest.fixture
def restore_tip():
    try:
        yield
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def reverse(node):
    """Reverse `node` and the applied migrations that follow it, and nothing else.

    Catalog 0008 and accessions 0051 also lead to items that reached main before official forms,
    such as titres. The current demo seed writes their columns, so a seed on a shallow checkout
    stands on a schema without official forms alone.
    """
    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    applied = executor.loader.applied_migrations
    plan = [(graph.nodes[key], True) for key in graph.backwards_plan(node) if key in applied]
    executor.migrate(None, plan=plan)


def apply_official_forms():
    executor = MigrationExecutor(connection)
    assert [
        (m.app_label, m.name, backwards) for m, backwards in executor.migration_plan([REPORTS])
    ] == [(*CATALOG, False), (*ACCESSIONS, False), (*REPORTS, False)]
    executor.migrate([REPORTS])


def previous_models(*models):
    """Read every original column, before the amendment and method links were added."""
    loader = MigrationExecutor(connection).loader
    previous = loader.project_state(list(loader.applied_migrations)).apps
    return tuple(previous.get_model(model._meta.label) for model in models)


def seed_prior_state(monkeypatch):
    """Let current demo services write into a predecessor in a shallow checkout."""
    assert connection.settings_dict["NAME"].startswith("test_")
    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    register = {Authorization._meta.db_table, Withdrawal._meta.db_table}
    assert register.isdisjoint(connection.introspection.table_names())
    write_audit = AuditEvent.objects.create

    def write_predecessor_audit(**event):
        if event["action"] == "authorization.granted":
            assert event["object_type"] == Authorization._meta.label_lower
            with monkeypatch.context() as scratch:
                scratch.setattr(AuditEvent._meta, "db_table", "official_upgrade_staff_audit")
                return write_audit(**event)
        if event["action"] in RESULT_AUDIT_ACTIONS:
            event["after"] = {
                key: value
                for key, value in event["after"].items()
                if key not in ("authorization", "certification")
            }
        return write_audit(**event)

    # Current services need real grants. Keep their register and its audit separate, and
    # write the other events in their pre-authorization format from the outset.
    with connection.schema_editor() as schema:
        schema.create_model(Authorization)
        schema.create_model(Withdrawal)
        schema.execute("CREATE TEMP TABLE official_upgrade_staff_audit (LIKE core_auditevent)")
    # Taking catalog 0014 down also takes down the susceptibility item (catalog 0020, results
    # 0013): read and write only the result columns in place.
    try:
        with (
            before_official_forms(),
            before_titre_results(),
            monkeypatch.context() as previous,
        ):
            previous.setattr(AuditEvent.objects, "create", write_predecessor_audit)
            call_command("seed_demo", verbosity=0, stdout=StringIO())
        grant_ids = {str(pk) for pk in Authorization.objects.values_list("pk", flat=True)}
        assert grant_ids
        with connection.cursor() as cursor:
            cursor.execute("SELECT object_id FROM pg_temp.official_upgrade_staff_audit")
            assert sorted(pk for (pk,) in cursor.fetchall()) == sorted(grant_ids)
    finally:
        with connection.schema_editor() as schema:
            schema.execute("DROP TABLE pg_temp.official_upgrade_staff_audit")
            schema.delete_model(Withdrawal)
            schema.delete_model(Authorization)
    assert register.isdisjoint(connection.introspection.table_names())
    assert not AuditEvent.objects.filter(
        Q(object_type__startswith="authorizations.")
        | Q(after__has_any_keys=["authorization", "certification"])
    ).exists()


def test_populated_predecessor_keeps_every_revision_order_and_released_byte(
    tmp_path, restore_tip, monkeypatch
):
    assert connection.settings_dict["NAME"].startswith("test_")
    repo = Path(__file__).resolve().parents[2]
    found = subprocess.run(
        ["git", "cat-file", "-e", f"{BASE}^{{commit}}"], cwd=repo, capture_output=True
    )
    if found.returncode:
        reverse(CATALOG)
        seed_prior_state(monkeypatch)
    else:
        migrate(OLD_ACCESSIONS, OLD_CATALOG)
        archive = subprocess.check_output(["git", "archive", BASE], cwd=repo)
        with tarfile.open(fileobj=BytesIO(archive)) as source:
            source.extractall(path=tmp_path, filter="data")
        run_main(tmp_path, "migrate", "--check")
        run_main(tmp_path, "seed_demo", "--verbosity=0")
    models = previous_models(Accession, OrderedTest, TestRevision, ReportVersion, AuditEvent)
    before = rows(*models)
    # The current seed adds the dairy farm's amended R2, the final reports of the two billing
    # examples and the herd's final report; the archived release seeds three.
    assert len(before["reports.ReportVersion"]) == (7 if found.returncode else 3)
    assert all(v["content"] and bytes(v["pdf"]) for v in before["reports.ReportVersion"])
    assert all(
        "official_form" not in item["content"]["test"] for item in before["catalog.TestRevision"]
    )
    counts = table_counts()
    assert "accessions_officialdeclaration" not in counts
    apply_official_forms()
    assert rows(*models) == before
    assert table_counts() == {
        **counts,
        "accessions_officialdeclaration": 0,
        "accessions_officialorder": 0,
    }
    assert not OfficialDeclaration.objects.exists() and not OfficialOrder.objects.exists()
    with pytest.raises(IntegrityError, match="Accession records or their history exist"):
        reverse(ACCESSIONS)
    assert ACCESSIONS in MigrationExecutor(connection).loader.applied_migrations
    assert rows(*models) == before


def test_empty_reverse_and_catalog_guard_in_isolation(restore_tip, sup, serum, clinpath):
    reverse(CATALOG)  # the current catalog code reads the titre settings column
    assert "accessions_officialorder" not in connection.introspection.table_names()
    migrate(CATALOG)
    with predecessor_revisions():
        test = create_test(
            actor=sup,
            code="PAPER",
            name="Example office record",
            section=clinpath,
            specimen_types=[serum],
            official_form={
                "number": "EX-2",
                "edition": "Example",
                "max_days": 1,
                "required_fields": [],
            },
        )
        original = test.current_revision.content
    with pytest.raises(IntegrityError, match="Official form requirements exist"):
        reverse(CATALOG)
    assert CATALOG in MigrationExecutor(connection).loader.applied_migrations
    test.refresh_from_db()
    (revision,) = previous_models(TestRevision)
    assert revision.objects.get(pk=test.current_revision_id).content == original


def test_shallow_checkout_fixture_seeds_real_predecessor_releases(restore_tip, monkeypatch):
    reverse(CATALOG)
    seed_prior_state(monkeypatch)
    models = previous_models(ReportVersion, TestRevision, OrderedTest, AuditEvent)
    before = rows(*models)
    # With the dairy farm's amended R2, the final reports of the two billing examples and the
    # herd's final report.
    assert len(before["reports.ReportVersion"]) == 7
    assert all(v["content"] and bytes(v["pdf"]) for v in before["reports.ReportVersion"])
    apply_official_forms()
    assert rows(*models) == before
