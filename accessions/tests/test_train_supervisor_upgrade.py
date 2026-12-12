"""Upgrade a demonstration made by the exact predecessor to the supervisor's index."""

import subprocess
import tarfile
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.models import Accession, Subject
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from accessions.tests.test_check_derived_upgrade_from_main import run_main, table_counts
from core.audit import record_event
from core.models import AuditEvent
from reports.models import ReportedOrder, ReportVersion
from reports.tests.test_upgrade import rows
from results.models import OrderCompletion, Review

pytestmark = pytest.mark.django_db(transaction=True)

BASE = "b6fcdb1"
BEFORE = ("accessions", "0050_report_statuses")
AFTER = ("accessions", "0051_specimen_decided_at_index")
AMEND = ("accessions", "0052_amended_reports")
JOBS = ("jobs", "0002_report_notices")
NOTICES = ("reports", "0003_report_notices")
REPORTS = ("reports", "0004_amended_reports")
INPUTS = ("reports", "0005_amendment_inputs")
REPORT_FINDINGS = ("reports", "0006_culture_findings")
TITRES = ("catalog", "0009_titre_settings")
FORMULAS = ("catalog", "0010_calculation_settings")
LIMITS = ("catalog", "0011_critical_limits")
LISTS = ("catalog", "0012_culture_lists")
ENDPOINTS = ("results", "0005_titre_results")
CALCULATIONS = ("results", "0006_calculated_results")
CRITICAL = ("results", "0007_critical_results")
FINDINGS = ("results", "0008_culture_findings")
NARRATIVE = ("catalog", "0013_narrative")
SIGN_OUT = ("results", "0009_narrative")
SIGNED_REPORTS = ("reports", "0007_narrative")
ORDER_FILES = ("results", "0010_order_images")
PRINT_IMAGES = ("reports", "0008_order_images")
CASES = ("results", "0011_necropsy_cases")
PATHOLOGY_ASSIGNMENTS = ("results", "0012_pathology_assignments")
CASE_REPORTS = ("reports", "0009_necropsy_cases")
UPGRADE = (
    AFTER,
    AMEND,
    TITRES,
    FORMULAS,
    LIMITS,
    LISTS,
    NARRATIVE,
    JOBS,
    ENDPOINTS,
    CALCULATIONS,
    CRITICAL,
    FINDINGS,
    SIGN_OUT,
    ORDER_FILES,
    CASES,
    NOTICES,
    REPORTS,
    INPUTS,
    REPORT_FINDINGS,
    SIGNED_REPORTS,
    PRINT_IMAGES,
    CASE_REPORTS,
    PATHOLOGY_ASSIGNMENTS,
)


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
    for target in (
        ("reports", "0002_report_rules"),
        ("jobs", "0001_initial"),
        ("catalog", "0008_panel_rules"),
    ):
        MigrationExecutor(connection).migrate([target])
    executor = MigrationExecutor(connection)
    prior = set(executor.loader.applied_migrations)
    assert set(UPGRADE).isdisjoint(prior)
    old = executor.loader.project_state(list(prior)).apps
    with connection.cursor() as cursor:
        for table, name in (
            ("accessions_subject", "amended_name"),
            ("reports_reportversion", "amendment_id"),
        ):
            columns = connection.introspection.get_table_description(cursor, table)
            assert name not in {c.name for c in columns}
        notices = connection.introspection.get_table_description(cursor, "jobs_notice")
        assert next(c for c in notices if c.name == "recipient_id").null_ok is False
    assert _index() is None
    assert connection.settings_dict["NAME"].startswith("test_")
    run_main(predecessor_tree, "migrate", "--check")
    run_main(predecessor_tree, "seed_demo", "--verbosity=0")

    models = tuple(
        old.get_model(model._meta.label)
        for model in (
            Accession,
            Subject,
            Specimen,
            OrderedTest,
            OrderCompletion,
            Review,
            ReportVersion,
            ReportedOrder,
            AuditEvent,
        )
    )
    before_rows = rows(*models)
    before_counts = table_counts()
    assert all(before_rows.values())
    old_versions = old.get_model("reports.ReportVersion")
    assert {"preliminary", "final"} <= set(old_versions.objects.values_list("kind", flat=True))
    assert not any(table.startswith("reports_amendment") for table in before_counts)

    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    leaves = graph.leaf_nodes()
    assert graph.leaf_nodes("accessions") == [AMEND]
    assert graph.leaf_nodes("reports") == [CASE_REPORTS]
    assert graph.leaf_nodes("catalog") == [NARRATIVE]
    assert graph.leaf_nodes("results") == [PATHOLOGY_ASSIGNMENTS]
    assert graph.leaf_nodes("jobs") == [JOBS]
    assert {parent.key for parent in graph.node_map[INPUTS].parents} == {REPORTS, CALCULATIONS}
    assert {parent.key for parent in graph.node_map[REPORT_FINDINGS].parents} == {INPUTS, FINDINGS}
    assert {parent.key for parent in graph.node_map[SIGNED_REPORTS].parents} == {
        REPORT_FINDINGS,
        SIGN_OUT,
    }
    assert {parent.key for parent in graph.node_map[PRINT_IMAGES].parents} == {
        SIGNED_REPORTS,
        ORDER_FILES,
    }
    assert {parent.key for parent in graph.node_map[CASE_REPORTS].parents} == {PRINT_IMAGES, CASES}
    assert len(leaves) == len({app for app, _ in leaves})
    assert {parent.key for parent in graph.node_map[AFTER].parents} == {BEFORE}
    assert [
        (migration.app_label, migration.name, backwards)
        for migration, backwards in executor.migration_plan(leaves)
    ] == [(*step, False) for step in UPGRADE]

    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    index = _index()
    assert index is not None
    assert "USING btree (decided_at) WHERE (decided_at IS NOT NULL)" in index
    assert rows(*models) == before_rows
    assert table_counts() == {
        **before_counts,
        "reports_reportnoticeroute": 0,
        "reports_reportnoticepreference": 0,
        "reports_amendment": 0,
        "reports_amendmenttarget": 0,
        "results_resultcall": 0,
        "results_callline": 0,
        "results_narrativesnippet": 0,
        "results_orderfile": 0,
        "results_orderfilerevision": 0,
        "results_necropsycase": 0,
        "results_casesummary": 0,
        "results_casedisposition": 0,
        "results_caseapproval": 0,
        "results_caseassignment": 0,
        "results_preliminaryreportdeadline": 0,
    }
    assert not Subject.objects.filter(amended_name__isnull=False).exists()
    assert not ReportVersion.objects.filter(amendment__isnull=False).exists()

    with pytest.raises(
        IntegrityError, match="Accession records or their history exist.*manage.py migrate"
    ):
        _reverse()
    assert AFTER in MigrationExecutor(connection).loader.applied_migrations
    assert _index() == index
    assert rows(*models) == before_rows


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
