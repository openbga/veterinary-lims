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
from accessions.tests.test_check_derived_upgrade_from_main import (
    CUSTODY,
    EMPTY_CUSTODY,
    EMPTY_DELIVERY_TABLES,
    EMPTY_METHODS,
    EMPTY_RECEIPT_TABLES,
    EMPTY_RETENTION,
    EMPTY_SUBMISSION_TABLES,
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
AMEND = ("accessions", "0052_amended_reports")
ORDERS = ("accessions", "0053_add_on_tests")
JOBS = ("jobs", "0002_report_notices")
NOTICES = ("reports", "0003_report_notices")
REPORTS = ("reports", "0004_amended_reports")
INPUTS = ("reports", "0005_amendment_inputs")
REPORT_FINDINGS = ("reports", "0006_culture_findings")
# An empty merge migration joins the culture findings item to the add-on tests merge.
FINDINGS_MERGE = ("reports", "0016_merge_0006_culture_findings_0015_merge")
CALCULATIONS = ("results", "0006_calculated_results")
LISTS = ("catalog", "0012_culture_lists")
FINDINGS = ("results", "0008_culture_findings")
NARRATIVE = ("catalog", "0013_narrative")
SIGN_OUT = ("results", "0009_narrative")
SIGNED_REPORTS = ("reports", "0007_narrative")
# An empty merge migration joins the narrative sign-out item to the culture findings merge.
NARRATIVE_MERGE = ("reports", "0017_merge_0007_narrative_0016_merge")
ORDER_FILES = ("results", "0010_order_images")
PRINT_IMAGES = ("reports", "0008_order_images")
# And another joins the order images item to that merge.
IMAGES_MERGE = ("reports", "0018_merge_0008_order_images_0017_merge")
CASES = ("results", "0011_necropsy_cases")
CASE_REPORTS = ("reports", "0009_necropsy_cases")
# And another joins the necropsy cases item to that merge.
CASES_MERGE = ("reports", "0019_merge_0009_necropsy_cases_0018_merge")
# The pathology assignments item builds on the necropsy cases.
PATHOLOGY_ASSIGNMENTS = ("results", "0012_pathology_assignments")
# The antimicrobial susceptibility item follows the necropsy cases and the catalog's narrative
# merge; a results merge joins it to the pathology assignments.
SUSCEPTIBILITY_CATALOG = ("catalog", "0020_susceptibility")
SUSCEPTIBILITY = ("results", "0013_susceptibility")
SUSCEPTIBILITY_REPORTS = ("reports", "0022_susceptibility")
REPORTS_SUSCEPTIBILITY_MERGE = (
    "reports",
    "0023_merge_0021_group_count_corrections_0022_susceptibility",
)
RESULTS_LEAF = ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility")
ADD_ONS = ("reports", "0005_add_on_tests")
BILLING = ("billing", "0001_price_lists_and_charges")
INVOICES = ("billing", "0002_invoices")
DELIVERIES = ("reports", "0006_report_recipients")
# An empty merge migration joins the report recipients item to the necropsy cases merge.
DELIVERIES_MERGE = ("reports", "0020_merge_0006_report_recipients_0019_merge")
SUBMISSIONS = ("submissions", "0001_initial")
REFERRALS = ("referrals", "0001_referral_laboratories")
HOLDS = ("holds", "0001_result_holds")
# The run holds item (holds 0002) follows the result holds item and the runs item.
RUN_HOLDS = ("holds", "0002_run_holds")
# The staff authorizations item needs the official forms' catalog (0014).
AUTHORIZATIONS = ("authorizations", "0001_initial")
FORMS = ("accessions", "0057_official_forms")
# The amended reports item (0052) and the official forms item (0057) follow 0051; 0058 merges them.
ACCESSIONS_LEAF = ("accessions", "0058_merge_0052_amended_reports_0057_official_forms")
CATALOG_FORMS = ("catalog", "0014_official_forms")
REPORT_FORMS = ("reports", "0012_official_forms")
# An empty merge migration joins the two reports leaves (0003 and 0012).
REPORTS_MERGE = ("reports", "0013_merge_0003_report_notices_0012_official_forms")
# Another joins the amended reports item's 0004 to them.
REPORTS_LEAF = ("reports", "0014_merge_0004_amended_reports_0013_merge")
# Merges join the add-on tests item (accessions 0053, reports 0005) to them.
ORDERS_MERGE = ("accessions", "0059_merge_0053_add_on_tests_0058_merge")
ADD_ONS_MERGE = ("reports", "0015_merge_0005_add_on_tests_0014_merge")
# The group subjects item (accessions 0052) joins them in 0060.
GROUPS = ("accessions", "0052_group_subjects")
ANIMAL_GROUPS = ("animals", "0006_animal_groups")
GROUPS_MERGE = ("accessions", "0060_merge_0052_group_subjects_0059_merge")
# The many animals item (0053) follows the group subjects item; 0061 merges it with 0060.
MANY = ("accessions", "0053_many_animals")
MANY_MERGE = ("accessions", "0061_merge_0053_many_animals_0060_merge")
# The pooled specimens item (0054) follows the many animals item; 0062 merges it with 0061.
POOLS = ("accessions", "0054_pool_records")
POOLS_MERGE = ("accessions", "0062_merge_0054_pool_records_0061_merge")
# The group subjects item lets the database accept a count correction (reports 0021).
GROUP_COUNTS = ("reports", "0021_group_count_corrections")
# The titre, calculation, critical limit and culture list items, reversed with catalog 0008, and
# their merges.
LATER_CATALOG = (
    ("catalog", "0009_titre_settings"),
    ("catalog", "0015_merge_0009_titre_settings_0014_official_forms"),
    ("catalog", "0010_calculation_settings"),
    ("catalog", "0016_merge_0010_calculation_settings_0015_merge"),
    ("catalog", "0011_critical_limits"),
    ("catalog", "0017_merge_0011_critical_limits_0016_merge"),
    LISTS,
    ("catalog", "0018_merge_0012_culture_lists_0017_merge"),
    NARRATIVE,
    ("catalog", "0019_merge_0013_narrative_0018_merge"),
    SUSCEPTIBILITY_CATALOG,
    ("catalog", "0021_method_register"),
    ("catalog", "0022_method_register_rules"),
)
LATER_RESULTS = (
    ("results", "0005_titre_results"),
    ("results", "0006_calculated_results"),
    ("results", "0007_critical_results"),
    FINDINGS,
)
# Tables the full upgrade adds to the predecessor's, all empty.
UPGRADE_TABLES = {
    **EMPTY_METHODS,
    "catalog_breakpoint": 0,
    "catalog_organismgroup": 0,
    "catalog_organismgroup_members": 0,
    "reports_reportnoticeroute": 0,
    "reports_reportnoticepreference": 0,
    "reports_amendment": 0,
    "reports_amendmenttarget": 0,
    "reports_amendmentwithdrawal": 0,
    "accessions_officialdeclaration": 0,
    "accessions_officialorder": 0,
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
    "accessions_addonrequest": 0,
    "referrals_laboratory": 0,
    "referrals_referral": 0,
    "referrals_resultsource": 0,
    "referrals_reviewsource": 0,
    "billing_assignedprice": 0,
    "billing_charge": 0,
    "billing_chargeorder": 0,
    "billing_invoice": 0,
    "billing_invoiceline": 0,
    "billing_payerchange": 0,
    "billing_price": 0,
    "billing_pricelist": 0,
    "billing_readiness": 0,
    "billing_reversal": 0,
    "holds_hold": 0,
    "holds_heldorder": 0,
    "holds_lift": 0,
    "authorizations_authorization": 0,
    "authorizations_withdrawal": 0,
    "authorizations_notice": 0,
    **EMPTY_DELIVERY_TABLES,
    **EMPTY_RECEIPT_TABLES,
    **EMPTY_RETENTION,
    **EMPTY_CUSTODY,
    **EMPTY_SUBMISSION_TABLES,
}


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
    for target in (
        ("reports", "0002_report_rules"),
        ("jobs", "0001_initial"),
        ("catalog", "0008_panel_rules"),
    ):
        MigrationExecutor(connection).migrate([target])
    executor = MigrationExecutor(connection)
    prior = set(executor.loader.applied_migrations)
    assert (
        not {
            AFTER,
            AMEND,
            ORDERS,
            JOBS,
            NOTICES,
            REPORTS,
            ADD_ONS,
            INPUTS,
            REPORT_FINDINGS,
            FINDINGS,
            LISTS,
            NARRATIVE,
            SIGN_OUT,
            SIGNED_REPORTS,
            ORDER_FILES,
            PRINT_IMAGES,
            CASES,
            CASE_REPORTS,
            PATHOLOGY_ASSIGNMENTS,
            SUSCEPTIBILITY_CATALOG,
            SUSCEPTIBILITY,
            SUSCEPTIBILITY_REPORTS,
            RESULTS_LEAF,
            BILLING,
            INVOICES,
            REFERRALS,
            DELIVERIES,
            HOLDS,
            AUTHORIZATIONS,
        }
        & prior
    )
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
    assert EMPTY_RETENTION.keys().isdisjoint(before_counts)
    assert EMPTY_CUSTODY.keys().isdisjoint(before_counts)
    assert EMPTY_RECEIPT_TABLES.keys().isdisjoint(before_counts)
    assert all(before_rows.values())
    old_versions = old.get_model("reports.ReportVersion")
    assert {"preliminary", "final"} <= set(old_versions.objects.values_list("kind", flat=True))
    assert not any(table.startswith("reports_amendment") for table in before_counts)

    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    leaves = graph.leaf_nodes()
    assert graph.leaf_nodes("accessions") == [POOLS_MERGE]
    assert {parent.key for parent in graph.node_map[POOLS_MERGE].parents} == {POOLS, MANY_MERGE}
    assert {parent.key for parent in graph.node_map[POOLS].parents} == {
        MANY,
        ("accounts", "0001_initial"),
    }
    assert {parent.key for parent in graph.node_map[MANY_MERGE].parents} == {MANY, GROUPS_MERGE}
    assert {parent.key for parent in graph.node_map[MANY].parents} == {GROUPS}
    assert graph.leaf_nodes("reports") == [REPORTS_SUSCEPTIBILITY_MERGE]
    assert {parent.key for parent in graph.node_map[GROUP_COUNTS].parents} == {
        DELIVERIES_MERGE,
        GROUPS_MERGE,
    }
    assert {parent.key for parent in graph.node_map[DELIVERIES].parents} == {
        ORDERS,
        ("clients", "0003_site_premises_numbers"),
        JOBS,
        ADD_ONS,
        ("accounts", "0001_initial"),
    }
    assert {parent.key for parent in graph.node_map[DELIVERIES_MERGE].parents} == {
        DELIVERIES,
        CASES_MERGE,
    }
    assert graph.leaf_nodes("results") == [RESULTS_LEAF]
    assert {parent.key for parent in graph.node_map[INPUTS].parents} == {REPORTS, CALCULATIONS}
    assert {parent.key for parent in graph.node_map[REPORT_FINDINGS].parents} == {INPUTS, FINDINGS}
    assert {parent.key for parent in graph.node_map[FINDINGS_MERGE].parents} == {
        REPORT_FINDINGS,
        ADD_ONS_MERGE,
    }
    assert {parent.key for parent in graph.node_map[SIGNED_REPORTS].parents} == {
        REPORT_FINDINGS,
        SIGN_OUT,
    }
    assert {parent.key for parent in graph.node_map[NARRATIVE_MERGE].parents} == {
        SIGNED_REPORTS,
        FINDINGS_MERGE,
    }
    assert {parent.key for parent in graph.node_map[PRINT_IMAGES].parents} == {
        SIGNED_REPORTS,
        ORDER_FILES,
    }
    assert {parent.key for parent in graph.node_map[IMAGES_MERGE].parents} == {
        PRINT_IMAGES,
        NARRATIVE_MERGE,
    }
    assert {parent.key for parent in graph.node_map[CASE_REPORTS].parents} == {PRINT_IMAGES, CASES}
    assert {parent.key for parent in graph.node_map[CASES_MERGE].parents} == {
        CASE_REPORTS,
        IMAGES_MERGE,
    }
    assert {parent.key for parent in graph.node_map[PATHOLOGY_ASSIGNMENTS].parents} == {
        AMEND,
        ("accounts", "0001_initial"),  # the user model it records
        ("core", "0002_database_rules"),
        CASE_REPORTS,
        CASES,
    }
    assert AFTER in graph.forwards_plan(ACCESSIONS_LEAF)
    assert {parent.key for parent in graph.node_map[GROUPS].parents} == {
        AFTER,
        ANIMAL_GROUPS,
    }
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
        (*step, False)
        for step in (
            CATALOG_FORMS,
            AFTER,
            FORMS,
            AMEND,
            ACCESSIONS_LEAF,
            ORDERS,
            ORDERS_MERGE,
            GROUPS,
            GROUPS_MERGE,
            MANY,
            MANY_MERGE,
            POOLS,
            POOLS_MERGE,
            # Staff authorizations sort before billing and need only the official forms' catalog.
            AUTHORIZATIONS,
            # Billing's leaf sorts before the catalog's and needs the add-on tests item.
            JOBS,
            NOTICES,
            REPORTS,
            ADD_ONS,
            BILLING,
            INVOICES,
            *LATER_CATALOG,
            CUSTODY,  # Ruled (34): custody follows the index.
            # The result holds item sorts before the later results and needs the report
            # recipients item.
            DELIVERIES,
            HOLDS,
            RUN_HOLDS,
            *LATER_RESULTS,
            SIGN_OUT,
            ORDER_FILES,
            INPUTS,
            REPORT_FINDINGS,
            SIGNED_REPORTS,
            PRINT_IMAGES,
            REFERRALS,  # after the reports wrappers of its correction rule
            CASES,
            SUSCEPTIBILITY,
            REPORT_FORMS,
            REPORTS_MERGE,
            REPORTS_LEAF,
            ADD_ONS_MERGE,
            FINDINGS_MERGE,
            NARRATIVE_MERGE,
            IMAGES_MERGE,
            CASE_REPORTS,
            CASES_MERGE,
            SUSCEPTIBILITY_REPORTS,
            DELIVERIES_MERGE,
            GROUP_COUNTS,
            REPORTS_SUSCEPTIBILITY_MERGE,
            PATHOLOGY_ASSIGNMENTS,
            RESULTS_LEAF,
            RETENTION,
            RETENTION_LEAF,
            SUBMISSIONS,
        )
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
    # The later items, built on the supervisor release, upgrade with empty tables.
    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert table_counts() == before_counts | UPGRADE_TABLES
    assert not Subject.objects.filter(amended_name__isnull=False).exists()
    assert not ReportVersion.objects.filter(amendment__isnull=False).exists()

    with pytest.raises(
        IntegrityError, match="Accession records or their history exist.*manage.py migrate"
    ):
        _reverse()
    assert {AFTER, GROUPS, MANY, POOLS} <= set(
        MigrationExecutor(connection).loader.applied_migrations
    )
    assert _index() == index
    assert rows(*models) == before_rows
    # The empty submissions, retention and custody apps came down before the accession guard
    # refused; restore them.
    gone = EMPTY_SUBMISSION_TABLES | EMPTY_RETENTION | EMPTY_CUSTODY
    assert table_counts() == {
        name: count for name, count in (before_counts | UPGRADE_TABLES).items() if name not in gone
    }
    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert table_counts() == before_counts | UPGRADE_TABLES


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
