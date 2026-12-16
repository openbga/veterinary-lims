"""Upgrade a demonstration made by the exact predecessor to the supervisor's index."""

import subprocess
import tarfile
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from accessions.tests.test_check_derived_upgrade_from_main import (
    CUSTODY,
    EMPTY_CUSTODY,
    EMPTY_RETENTION,
    RETENTION,
    RETENTION_LEAF,
    run_main,
    table_counts,
)
from core.audit import record_event
from core.models import AuditEvent
from reports.models import ReportedOrder, ReportVersion
from reports.tests.test_upgrade import rows
from results.models import OrderCompletion, Review

pytestmark = pytest.mark.django_db(transaction=True)

BASE = "b6fcdb1"
BEFORE = ("accessions", "0050_report_statuses")
AFTER = ("accessions", "0051_specimen_decided_at_index")
SUBMISSIONS = ("submissions", "0001_initial")
FORMS = ("accessions", "0057_official_forms")
REPORT_FORMS = ("reports", "0012_official_forms")
# An empty merge migration joins the two reports leaves (0003 and 0012).
REPORTS_MERGE = ("reports", "0013_merge_0003_report_notices_0012_official_forms")


@pytest.fixture(autouse=True)
def restore_tip():
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.fixture
def predecessor_tree(tmp_path):
    repo = Path(__file__).resolve().parents[2]
    found = subprocess.run(
        ["git", "cat-file", "-e", f"{BASE}^{{commit}}"], cwd=repo, capture_output=True
    )
    if found.returncode:
        pytest.skip(f"needs baseline commit {BASE}, absent from a shallow clone")
    archive = subprocess.check_output(["git", "archive", BASE], cwd=repo)
    with tarfile.open(fileobj=BytesIO(archive)) as source:
        source.extractall(path=tmp_path, filter="data")
    return tmp_path


def _index():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
            "AND tablename = 'accessions_specimen' AND indexname = 'specimen_decided_at'"
        )
        found = cursor.fetchone()
        return found[0] if found else None


def _reverse():
    MigrationExecutor(connection).migrate([BEFORE])


def test_the_exact_seeded_predecessor_gets_only_the_index_and_refuses_reverse(predecessor_tree):
    _reverse()
    assert _index() is None
    assert connection.settings_dict["NAME"].startswith("test_")
    run_main(predecessor_tree, "migrate", "--check")
    run_main(predecessor_tree, "seed_demo", "--verbosity=0")

    models = (
        Accession,
        Specimen,
        OrderedTest,
        OrderCompletion,
        Review,
        ReportVersion,
        ReportedOrder,
        AuditEvent,
    )
    before_rows = rows(*models)
    before_counts = table_counts()
    assert EMPTY_RETENTION.keys().isdisjoint(before_counts)
    assert EMPTY_CUSTODY.keys().isdisjoint(before_counts)
    assert all(before_rows.values())
    assert {"preliminary", "final"} <= set(ReportVersion.objects.values_list("kind", flat=True))

    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    leaves = graph.leaf_nodes()
    assert graph.leaf_nodes("accessions") == [("accessions", "0057_official_forms")]
    assert AFTER in graph.forwards_plan(("accessions", "0057_official_forms"))
    assert len(leaves) == len({app for app, _ in leaves})
    assert {parent.key for parent in graph.node_map[AFTER].parents} == {BEFORE}
    assert graph.leaf_nodes("retention") == [RETENTION_LEAF]
    assert {parent.key for parent in graph.node_map[RETENTION_LEAF].parents} == {RETENTION}
    assert {parent.key for parent in graph.node_map[RETENTION].parents} == {
        AFTER,
        ("accounts", "0001_initial"),
        ("catalog", "0008_panel_rules"),
        ("reports", "0002_report_rules"),
    }
    assert [
        (migration.app_label, migration.name, backwards)
        for migration, backwards in executor.migration_plan(leaves)
    ] == [
        (*AFTER, False),
        (*FORMS, False),
        (*CUSTODY, False),  # Ruled (34): custody follows the index.
        (*REPORT_FORMS, False),
        (*REPORTS_MERGE, False),
        (*RETENTION, False),
        (*RETENTION_LEAF, False),
        (*SUBMISSIONS, False),
    ]
    # Stop at the supervisor release to exercise its exact schema before the later apps.
    assert [
        (migration.app_label, migration.name, backwards)
        for migration, backwards in executor.migration_plan([AFTER])
    ] == [(*AFTER, False)]

    call_command("migrate", *AFTER, interactive=False, verbosity=0, stdout=StringIO())
    assert SUBMISSIONS not in MigrationExecutor(connection).loader.applied_migrations
    index = _index()
    assert index is not None
    assert "USING btree (decided_at) WHERE (decided_at IS NOT NULL)" in index
    assert rows(*models) == before_rows
    assert table_counts() == before_counts
    # The retention app and custody, both built on the supervisor release, upgrade with empty
    # tables.
    MigrationExecutor(connection).migrate([RETENTION_LEAF, CUSTODY])
    assert table_counts() == before_counts | EMPTY_RETENTION | EMPTY_CUSTODY

    with pytest.raises(
        IntegrityError, match="Accession records or their history exist.*manage.py migrate"
    ):
        _reverse()
    assert AFTER in MigrationExecutor(connection).loader.applied_migrations
    assert _index() == index
    assert rows(*models) == before_rows
    # The empty retention app and custody came down before the accession guard refused; restore
    # them.
    assert table_counts() == before_counts
    MigrationExecutor(connection).migrate([RETENTION_LEAF, CUSTODY])
    assert table_counts() == before_counts | EMPTY_RETENTION | EMPTY_CUSTODY


def test_empty_rollback_succeeds_and_history_only_rollback_refuses(cs):
    _reverse()
    assert _index() is None
    before = MigrationExecutor(connection).loader.applied_migrations
    assert BEFORE in before and AFTER not in before
    MigrationExecutor(connection).migrate([AFTER])
    index = _index()
    assert index is not None

    with transaction.atomic():
        event = record_event(
            actor=cs,
            action="accession.received",
            obj=Accession(pk=100_000),
            reason="Synthetic accession history for the migration guard.",
        )
    assert not Accession.objects.exists() and not Specimen.objects.exists()
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        _reverse()
    assert AFTER in MigrationExecutor(connection).loader.applied_migrations
    assert _index() == index
    assert AuditEvent.objects.filter(pk=event.pk).exists()
