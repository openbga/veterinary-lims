"""Exercise the exact train predecessor's seed, upgrade guards and newly released examples."""

import json
import subprocess
import tarfile
from contextlib import contextmanager
from datetime import UTC, datetime
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, Status, Subject
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accessions.tests.order_fixtures import cancel
from accessions.tests.test_check_derived_upgrade_from_main import (
    CUSTODY,
    DEMO_PASSWORD,
    EMPTY_RETENTION,
    RETENTION,
    RETENTION_LEAF,
    run_main,
    table_counts,
)
from accounts.models import User
from authorizations.models import Authorization
from authorizations.tests.helpers import authorize
from catalog.interval_models import ReferenceInterval
from catalog.models import Component, Section, TestRevision
from catalog.revisions import revision_components
from catalog.tests.migration_helpers import predecessor_orders
from catalog.tests.titre_migrations import before_titre_settings
from core.models import AuditEvent, Lab
from exports.models import Dispatch, Export, Target
from indicators.models import Member, MonthlyRevision
from jobs.actor import system_account_id
from reports import pdf
from reports.content import canonical, person, read_accession
from reports.models import Kind, ReportedOrder, ReportedState, ReportVersion
from reports.tests.conftest import pdf_text, release
from reports.tests.delivery_migrations import before_recipients
from reports.tests.test_amendments import REASON, amend, line
from reports.tests.test_database import sha
from reports.tests.test_upgrade import rows
from results.models import OrderCompletion, Result, ResultCall, ResultRevision, Review
from results.pathology_models import CaseAssignment, PreliminaryReportDeadline
from results.tests.conftest import complete, enter, grant_review, review
from results.tests.titre_migrations import before_titre_results
from turnaround.models import Completion

pytestmark = pytest.mark.django_db(transaction=True)

BASE = "5b08fdb"
BASE_ACCESSIONS = ("accessions", "0032_order_panel_rules")
BASE_ACCOUNTS = ("accounts", "0004_single_sign_on")
BASE_RESULTS = ("results", "0002_result_database_rules")
BASE_CATALOG = ("catalog", "0008_panel_rules")
BASE_JOBS = ("jobs", "0001_initial")
BASE_TURNAROUND = ("turnaround", "0001_initial")
TURNAROUND_LEAF = ("turnaround", "0002_dated_demonstration")
NO_INDICATORS = ("indicators", None)
INDICATORS_LEAF = ("indicators", "0001_monthly_indicators")
NOTICE_JOBS = ("jobs", "0002_report_notices")
CATALOG = ("catalog", "0009_titre_settings")
CALCULATIONS = ("catalog", "0010_calculation_settings")
CRITICAL_LIMITS = ("catalog", "0011_critical_limits")
CULTURE_LISTS = ("catalog", "0012_culture_lists")
ACCESSIONS = ("accessions", "0050_report_statuses")
DASHBOARD = ("accessions", "0051_specimen_decided_at_index")
AMEND = ("accessions", "0052_amended_reports")
ACCESSIONS_FORMS = ("accessions", "0057_official_forms")
# An empty merge migration with the accession guard joins 0052 and 0057.
ACCESSIONS_LEAF = ("accessions", "0058_merge_0052_amended_reports_0057_official_forms")
# The add-on tests item (0053) follows 0052; 0059 merges it with 0058 and carries the guard too.
ORDERS = ("accessions", "0053_add_on_tests")
ORDERS_MERGE = ("accessions", "0059_merge_0053_add_on_tests_0058_merge")
BASE_ANIMALS = ("animals", "0005_species_and_breed_keep_their_ids")
ANIMAL_GROUPS = ("animals", "0006_animal_groups")
# The group subjects item (0052) follows 0051 and animals 0006; 0060 merges it with 0059.
GROUPS = ("accessions", "0052_group_subjects")
GROUPS_MERGE = ("accessions", "0060_merge_0052_group_subjects_0059_merge")
# The many animals item (0053) follows the group subjects item; 0061 merges it with 0060.
MANY = ("accessions", "0053_many_animals")
MANY_MERGE = ("accessions", "0061_merge_0053_many_animals_0060_merge")
# The pooled specimens item (0054) follows the many animals item; 0062 merges it with 0061.
POOLS = ("accessions", "0054_pool_records")
POOLS_MERGE = ("accessions", "0062_merge_0054_pool_records_0061_merge")
ACCOUNTS = ("accounts", "0005_review_results_capability")
RESULTS = ("results", "0004_review_database_rules")
TITRE_RESULTS = ("results", "0005_titre_results")
CALCULATED_RESULTS = ("results", "0006_calculated_results")
CRITICAL_RESULTS = ("results", "0007_critical_results")
CULTURE_FINDINGS = ("results", "0008_culture_findings")
RESULTS_NARRATIVE = ("results", "0009_narrative")
RESULTS_IMAGES = ("results", "0010_order_images")
RESULTS_CASES = ("results", "0011_necropsy_cases")
RESULTS_ASSIGNMENTS = ("results", "0012_pathology_assignments")
RESULTS_SUSCEPTIBILITY = ("results", "0013_susceptibility")
RESULTS_LEAF = ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility")
REPORT_TABLES = ("reports", "0001_reports")
REPORT_RULES = ("reports", "0002_report_rules")
REPORT_NOTICES = ("reports", "0003_report_notices")
REPORT_AMEND = ("reports", "0004_amended_reports")
REPORT_FORMS = ("reports", "0012_official_forms")
CATALOG_FORMS = ("catalog", "0014_official_forms")
# Empty merge migrations join the catalog leaves (0009 and 0014 in 0015, then 0010 with 0015 in
# 0016, 0011 with 0016 in 0017, 0012 with 0017 in 0018 and 0013 with 0018 in 0019) and the reports
# leaves (0003 and 0012 in 0013, then 0004 with 0013 in 0014).
CATALOG_MERGE = ("catalog", "0015_merge_0009_titre_settings_0014_official_forms")
CALCULATIONS_MERGE = ("catalog", "0016_merge_0010_calculation_settings_0015_merge")
CRITICAL_MERGE = ("catalog", "0017_merge_0011_critical_limits_0016_merge")
CULTURE_MERGE = ("catalog", "0018_merge_0012_culture_lists_0017_merge")
NARRATIVE_SETTINGS = ("catalog", "0013_narrative")
CATALOG_LEAF = ("catalog", "0019_merge_0013_narrative_0018_merge")
CATALOG_SUSCEPTIBILITY = ("catalog", "0020_susceptibility")
METHODS = ("catalog", "0021_method_register")
METHOD_RULES = ("catalog", "0022_method_register_rules")
REPORTS_MERGE = ("reports", "0013_merge_0003_report_notices_0012_official_forms")
REPORTS_LEAF = ("reports", "0014_merge_0004_amended_reports_0013_merge")
SUBMISSIONS = ("submissions", "0001_initial")
# The add-on tests item adds reports 0005 after 0004; an empty merge (0015) joins it to 0014.
ADD_ONS = ("reports", "0005_add_on_tests")
ADD_ONS_MERGE = ("reports", "0015_merge_0005_add_on_tests_0014_merge")
# The calculations and cultures items add reports 0005 and 0006 after 0004; an empty merge (0016)
# joins them to the add-on tests merge.
INPUTS = ("reports", "0005_amendment_inputs")
REPORT_FINDINGS = ("reports", "0006_culture_findings")
FINDINGS_MERGE = ("reports", "0016_merge_0006_culture_findings_0015_merge")
# The narrative sign-out item adds reports 0007; an empty merge (0017) joins it to 0016.
REPORT_NARRATIVE = ("reports", "0007_narrative")
NARRATIVE_MERGE = ("reports", "0017_merge_0007_narrative_0016_merge")
# The order images item adds reports 0008; another empty merge (0018) joins it to 0017.
REPORT_IMAGES = ("reports", "0008_order_images")
IMAGES_MERGE = ("reports", "0018_merge_0008_order_images_0017_merge")
# The necropsy cases item adds reports 0009; another empty merge (0019) joins it to 0018.
REPORT_CASES = ("reports", "0009_necropsy_cases")
CASES_MERGE = ("reports", "0019_merge_0009_necropsy_cases_0018_merge")
REPORT_SUSCEPTIBILITY = ("reports", "0022_susceptibility")
# An empty merge joins it to the group count corrections (reports 0021).
REPORT_SUSCEPTIBILITY_MERGE = (
    "reports",
    "0023_merge_0021_group_count_corrections_0022_susceptibility",
)
# The report recipients item adds reports 0006 after the add-on tests; another empty merge (0020)
# joins it to 0019.
DELIVERIES = ("reports", "0006_report_recipients")
DELIVERIES_MERGE = ("reports", "0020_merge_0006_report_recipients_0019_merge")
# The group subjects item lets the database accept a count correction (reports 0021).
GROUP_COUNTS = ("reports", "0021_group_count_corrections")
# The price lists and invoices items build on the add-on tests rule (reports 0005).
BILLING = ("billing", "0001_price_lists_and_charges")
INVOICES = ("billing", "0002_invoices")
# The referrals item wraps the correction rule after the reports migrations up to 0008.
REFERRALS = ("referrals", "0001_referral_laboratories")
# The result holds item builds on the report recipients item (reports 0006).
HOLDS = ("holds", "0001_result_holds")
# The run holds item builds on the runs item.
HOLDS_RUNS = ("holds", "0002_run_holds")
NO_REPORTS = ("reports", None)
EXPORTS = ("exports", "0001_initial")
SEED_REFERENCE = "CAH-8904"


@pytest.fixture(autouse=True)
def laboratory():  # the real commands create a new demonstration laboratory
    return None


@pytest.fixture(autouse=True)
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture
def base_tree(tmp_path):
    repo = Path(__file__).resolve().parents[2]
    available = subprocess.run(
        ["git", "cat-file", "-e", f"{BASE}^{{commit}}"], cwd=repo, capture_output=True
    )
    if available.returncode:
        pytest.skip(f"needs baseline commit {BASE}, absent from a shallow clone")
    archive = subprocess.check_output(["git", "archive", BASE], cwd=repo)
    with tarfile.open(fileobj=BytesIO(archive)) as source:
        source.extractall(path=tmp_path, filter="data")
    return tmp_path


def _migrate(target):
    MigrationExecutor(connection).migrate([target])


def _applied():
    return set(MigrationExecutor(connection).loader.applied_migrations)


def _status_check():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'accessions_accession'::regclass "
            "AND conname = 'accession_status_value'"
        )
        return cursor.fetchone()[0]


def _seed():
    output = StringIO()
    call_command("seed_demo", verbosity=0, stdout=output)
    assert "Left out 1 example report" not in output.getvalue()


@pytest.mark.usefixtures("seed_before_portal", "seed_before_group_reports")  # Ruled (26): portal
def test_exact_predecessor_upgrades_then_releases_both_statuses(base_tree, client):
    targets = (
        BASE_RESULTS,
        BASE_ACCOUNTS,
        BASE_ACCESSIONS,
        BASE_JOBS,
        BASE_CATALOG,
        BASE_TURNAROUND,
        BASE_ANIMALS,
    )
    for target in (NO_INDICATORS, NO_REPORTS, *targets):
        _migrate(target)
    assert set(targets) <= _applied()
    assert {
        ACCESSIONS,
        DASHBOARD,
        AMEND,
        ACCESSIONS_FORMS,
        ACCESSIONS_LEAF,
        ORDERS,
        ORDERS_MERGE,
        GROUPS,
        GROUPS_MERGE,
        MANY,
        MANY_MERGE,
        POOLS,
        POOLS_MERGE,
        ANIMAL_GROUPS,
        ACCOUNTS,
        RESULTS,
        TITRE_RESULTS,
        CALCULATED_RESULTS,
        CRITICAL_RESULTS,
        CULTURE_FINDINGS,
        RESULTS_NARRATIVE,
        RESULTS_IMAGES,
        RESULTS_CASES,
        RESULTS_SUSCEPTIBILITY,
        RESULTS_ASSIGNMENTS,
        RESULTS_LEAF,
        CATALOG_FORMS,
        CATALOG,
        CALCULATIONS,
        CATALOG_MERGE,
        CRITICAL_LIMITS,
        CALCULATIONS_MERGE,
        CRITICAL_MERGE,
        CULTURE_LISTS,
        CULTURE_MERGE,
        NARRATIVE_SETTINGS,
        CATALOG_LEAF,
        CATALOG_SUSCEPTIBILITY,
        METHODS,
        METHOD_RULES,
        REPORT_TABLES,
        REPORT_RULES,
        REPORT_NOTICES,
        REPORT_AMEND,
        REPORT_FORMS,
        REPORTS_MERGE,
        REPORTS_LEAF,
        ADD_ONS,
        ADD_ONS_MERGE,
        INPUTS,
        REPORT_FINDINGS,
        FINDINGS_MERGE,
        REPORT_NARRATIVE,
        NARRATIVE_MERGE,
        REPORT_IMAGES,
        IMAGES_MERGE,
        REPORT_CASES,
        CASES_MERGE,
        REPORT_SUSCEPTIBILITY,
        DELIVERIES,
        DELIVERIES_MERGE,
        GROUP_COUNTS,
        HOLDS,
        REPORT_SUSCEPTIBILITY_MERGE,
        NOTICE_JOBS,
        TURNAROUND_LEAF,
        INDICATORS_LEAF,
        EXPORTS,
    }.isdisjoint(_applied())
    assert {RETENTION, RETENTION_LEAF}.isdisjoint(_applied())
    assert EMPTY_RETENTION.keys().isdisjoint(table_counts())
    assert not {"preliminary", "final", "amended"}.intersection(_status_check().split("'"))
    receipt_tables = {
        "accessions_bulkreceipt",
        "accessions_bulkrow",
        "accessions_pool",
        "accessions_poolmember",
        "accessions_poolrevision",
    }
    assert receipt_tables.isdisjoint(connection.introspection.table_names())
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(cursor, "accessions_subject")
        names = {c.name for c in columns}
        assert "amended_name" not in names and "group_id" not in names
        notices = connection.introspection.get_table_description(cursor, "jobs_notice")
        assert next(c for c in notices if c.name == "recipient_id").null_ok is False

    assert connection.settings_dict["NAME"].startswith("test_")
    run_main(base_tree, "migrate", "--check")
    run_main(base_tree, "seed_demo", "--verbosity=0")
    # Compare every field the predecessor had using its own models, then verify the
    # added titre, calculation, critical and amendment fields separately after the upgrade.
    historical = MigrationExecutor(connection).loader.project_state(list(_applied())).apps
    before = tuple(
        historical.get_model(m._meta.label)
        for m in (
            Lab,
            Accession,
            Subject,
            Specimen,
            OrderedTest,
            Completion,
            Component,
            ReferenceInterval,
            TestRevision,
            Result,
            ResultRevision,
            AuditEvent,
        )
    )
    saved = rows(*before)
    old_order = historical.get_model("accessions.OrderedTest")
    assert old_order.objects.filter(status=OrderStatus.COMPLETE).count() >= 2

    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    graph = MigrationExecutor(connection).loader.graph
    assert receipt_tables <= set(connection.introspection.table_names())
    assert {parent.key for parent in graph.node_map[POOLS_MERGE].parents} == {POOLS, MANY_MERGE}
    assert {parent.key for parent in graph.node_map[POOLS].parents} == {
        MANY,
        ("accounts", "0001_initial"),
    }
    assert {parent.key for parent in graph.node_map[MANY_MERGE].parents} == {MANY, GROUPS_MERGE}
    assert {parent.key for parent in graph.node_map[MANY].parents} == {GROUPS}
    assert {AMEND, ACCESSIONS_FORMS} == {
        node.key for node in graph.node_map[ACCESSIONS_LEAF].parents
    }
    for parent in (AMEND, ACCESSIONS_FORMS):
        # Ruled (26): the supervisor dashboard item's index (accessions 0051) follows 0050.
        assert DASHBOARD in {node.key for node in graph.node_map[parent].parents}
    # Each app's latest migrations, in the order the upgrade applies them.
    for steps in (
        [
            ACCESSIONS,
            DASHBOARD,
            ACCESSIONS_FORMS,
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
        ],
        [ANIMAL_GROUPS],
        [ACCOUNTS],
        [
            RESULTS,
            TITRE_RESULTS,
            CALCULATED_RESULTS,
            CRITICAL_RESULTS,
            CULTURE_FINDINGS,
            RESULTS_NARRATIVE,
            RESULTS_IMAGES,
            RESULTS_CASES,
            RESULTS_SUSCEPTIBILITY,
            RESULTS_ASSIGNMENTS,
            RESULTS_LEAF,
        ],
        [
            CATALOG_FORMS,
            CATALOG,
            CATALOG_MERGE,
            CALCULATIONS,
            CALCULATIONS_MERGE,
            CRITICAL_LIMITS,
            CRITICAL_MERGE,
            CULTURE_LISTS,
            CULTURE_MERGE,
            NARRATIVE_SETTINGS,
            CATALOG_LEAF,
            CATALOG_SUSCEPTIBILITY,
            METHODS,
            METHOD_RULES,
        ],
        [
            REPORT_RULES,
            REPORT_FORMS,
            REPORT_NOTICES,
            REPORTS_MERGE,
            REPORT_AMEND,
            REPORTS_LEAF,
            ADD_ONS,
            ADD_ONS_MERGE,
            INPUTS,
            REPORT_FINDINGS,
            FINDINGS_MERGE,
            REPORT_NARRATIVE,
            NARRATIVE_MERGE,
            REPORT_IMAGES,
            IMAGES_MERGE,
            REPORT_CASES,
            CASES_MERGE,
            REPORT_SUSCEPTIBILITY,
            DELIVERIES,
            DELIVERIES_MERGE,
            GROUP_COUNTS,
            REPORT_SUSCEPTIBILITY_MERGE,
        ],
        [NOTICE_JOBS],
        [REFERRALS],
        [HOLDS, HOLDS_RUNS],
        [RETENTION, RETENTION_LEAF],
        [TURNAROUND_LEAF],
        [INDICATORS_LEAF],
        [EXPORTS],
    ):
        app, leaf = steps[0][0], steps[-1]
        assert graph.leaf_nodes(app) == [leaf]
        plan = [node for node in graph.forwards_plan(leaf) if node[0] == app]
        assert plan[-len(steps) :] == steps
        assert set(steps) <= _applied()
    assert EMPTY_RETENTION.items() <= table_counts().items()
    assert not Subject.objects.filter(group_id__isnull=False).exists()
    assert {"preliminary", "final", "amended"} <= set(_status_check().split("'"))
    assert rows(*before) == saved
    assert not MonthlyRevision.objects.exists() and not Member.objects.exists()
    assert system_account_id() is None
    assert not Subject.objects.filter(amended_name__isnull=False).exists()
    assert not ReferenceInterval.objects.exclude(critical_low=None, critical_high=None).exists()
    assert not ResultCall.objects.exists()
    assert not Subject.objects.filter(amended_name__isnull=False).exists()
    for model in (Component, Result, ResultRevision):
        assert not model.objects.filter(calculation__isnull=False).exists()
    assert not Component.objects.filter(titre__isnull=False).exists()
    assert not Component.objects.exclude(amount_list=None, identification_list=None).exists()
    for model in (Result, ResultRevision):
        assert not model.objects.exclude(
            critical_low=None,
            critical_high=None,
            critical_flag="",
            findings__isnull=True,
            narrative__isnull=True,
        ).exists()
        assert not model.objects.exclude(
            titre_reciprocal=None, titre_interpretation="", titre_species="", titre_is_demo=False
        ).exists()
    assert not ReportVersion.objects.exists()
    assert not Target.objects.exists() and not Export.objects.exists()
    assert not Review.objects.exists()
    assert not Accession.objects.filter(client_reference=SEED_REFERENCE).exists()
    completed = list(OrderCompletion.objects.all())
    assert len(completed) == OrderedTest.objects.filter(status=OrderStatus.COMPLETE).count()
    for completion in completed:
        event = AuditEvent.objects.filter(
            action="orderedtest.completed", object_id=str(completion.order_id)
        ).latest("occurred_at", "pk")
        assert (completion.number, completion.completed_at, completion.completed_by_id) == (
            1,
            event.occurred_at,
            event.actor_id,
        )
    _seed()
    assert rows(*before) == saved and not ReportVersion.objects.exists()
    assert not MonthlyRevision.objects.exists() and not Member.objects.exists()
    assert system_account_id() is None

    accession = Accession.objects.get(client_reference="CAH-8821")
    assert not Authorization.objects.exists()
    reviewer = grant_review(User.objects.get(username="demo_pathologist"))
    manager = User.objects.get(username="demo_supervisor")
    for code in ("CLINPATH", "SEROLOGY"):
        authorize(manager, reviewer, Section.objects.get(code=code), action="review")
    authorize(
        manager,
        User.objects.get(username="demo_technologist"),
        Section.objects.get(code="CLINPATH"),
    )
    desk = User.objects.get(username="demo_client_services")
    review(reviewer, accession.orders.get(test__code="CHEM"))
    preliminary = release(reviewer, accession).version
    accession.refresh_from_db()
    assert (preliminary.kind, accession.status) == (Kind.PRELIMINARY, Status.PRELIMINARY)
    client.force_login(reviewer)
    listed = client.get(reverse("accessions:list"), {"status": "preliminary"})
    assert listed.status_code == 200
    assert [row.pk for row in listed.context["page_obj"]] == [accession.pk]
    with pytest.raises(ValidationError, match="report version"):
        cancel_accession(
            actor=desk,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Synthetic cancellation attempted after release.",
        )

    for order in accession.orders.filter(status=OrderStatus.COMPLETE):
        review(reviewer, order)
    entrant = User.objects.get(username="demo_technologist")
    for order in accession.orders.filter(status=OrderStatus.IN_PROGRESS).select_related(
        "test_revision"
    ):
        present = set(Result.objects.filter(order=order).values_list("component_id", flat=True))
        missing = {
            component.code: ("not done", "Synthetic example: no specimen material remains.")
            for component in revision_components(order.test_revision)
            if component.component_id not in present
        }
        if missing:
            enter(entrant, order, missing)
        complete(entrant, order)
        review(reviewer, order)
    for order in accession.orders.filter(status=OrderStatus.ORDERED):
        cancel(desk, order, reason="Synthetic example: the clinic withdrew the pending test.")
    final = release(reviewer, accession).version
    accession.refresh_from_db()
    assert (final.kind, accession.status) == (Kind.FINAL, Status.FINAL)
    assert json.loads(final.release)["replaces"] == [preliminary.code]
    listed = client.get(reverse("accessions:list"), {"status": "final"})
    assert listed.status_code == 200
    assert [row.pk for row in listed.context["page_obj"]] == [accession.pk]

    saved = rows(*before, ReportVersion, ReportedOrder)
    installed = _applied()
    assert SUBMISSIONS in installed
    assert CUSTODY in installed
    assert EXPORTS in installed
    # The empty retention app and an independent later report rule (reports 0012, with the merge
    # migrations after it, the add-on tests and culture findings merges among them) reverse
    # before a guard refuses. Before the accession guard, so do the empty submissions child and
    # empty custody (Ruled (34)); before the report guard, the amended reports, amendment inputs,
    # culture findings and add-on tests rules, with no amendment, finding or add-on recorded. A
    # different app's migration can have reversed before the refusal, and a reset requires the
    # full current schema, so restore it each time.
    later = {
        RETENTION,
        RETENTION_LEAF,
        REPORT_FORMS,
        REPORTS_MERGE,
        REPORTS_LEAF,
        ADD_ONS_MERGE,
        FINDINGS_MERGE,
        NARRATIVE_MERGE,
        IMAGES_MERGE,
        CASES_MERGE,
        REPORT_SUSCEPTIBILITY,
        DELIVERIES_MERGE,
        GROUP_COUNTS,
        REPORT_SUSCEPTIBILITY_MERGE,
    }
    reports_first = {
        REPORT_AMEND,
        ADD_ONS,
        INPUTS,
        REPORT_FINDINGS,
        REPORT_NARRATIVE,
        REPORT_IMAGES,
        REPORT_CASES,
        RESULTS_ASSIGNMENTS,  # the pathology assignments follow the necropsy cases rule
        RESULTS_LEAF,  # and the merge with susceptibility follows them
        REFERRALS,  # the referrals item extends the report rules, with no referral recorded
        BILLING,  # the price lists item, with no charge recorded
        INVOICES,  # and the invoices item, with no invoice issued
        DELIVERIES,  # the report recipients item, with no recipient recorded
        HOLDS,  # the result holds item, with no hold recorded
        HOLDS_RUNS,  # and the run holds item before it
    }
    for target, reversed_first in (
        (BASE_ACCESSIONS, later | {SUBMISSIONS, CUSTODY}),
        (REPORT_TABLES, later | reports_first),
        (NO_REPORTS, later | reports_first),
    ):
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            _migrate(target)
        assert {ACCESSIONS, REPORT_TABLES, REPORT_RULES} <= _applied()
        assert _applied() == installed - reversed_first
        call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
        assert _applied() == installed
        assert rows(*before, ReportVersion, ReportedOrder) == saved
        # The export outbox reverses after the report notices rule (reports 0003), whose guard
        # refuses first, so it stays installed and empty.
        assert not Target.objects.exists() and not Dispatch.objects.exists()
    assert EMPTY_RETENTION.items() <= table_counts().items()

    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    _release_examples(client)


def test_empty_reverse_and_history_only_guards(make_user):
    _migrate(BASE_ACCESSIONS)
    assert ACCESSIONS not in _applied()
    _migrate(NO_REPORTS)
    assert {REPORT_TABLES, REPORT_RULES}.isdisjoint(_applied())
    assert not {"reports_reportversion", "reports_reportedorder"} & set(
        connection.introspection.table_names()
    )
    _migrate(ACCESSIONS)
    _migrate(REPORT_TABLES)

    actor = make_user("migration-report-history", "pathologist")
    for object_type in ("accessions.accession", "reports.reportversion"):
        AuditEvent.objects.create(
            actor=actor,
            object_type=object_type,
            object_id="999999",
            action="synthetic.history",
            reason="Synthetic migration guard history.",
        )

    assert not Accession.objects.exists() and not ReportVersion.objects.exists()
    for target in (BASE_ACCESSIONS, NO_REPORTS):
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            _migrate(target)
        assert {ACCESSIONS, REPORT_TABLES} <= _applied()
    _migrate(REPORT_RULES)
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        _migrate(REPORT_TABLES)
    assert {ACCESSIONS, REPORT_TABLES, REPORT_RULES} <= _applied()


def _release_examples(client):
    assert Target.objects.get().enabled is False
    assert not Dispatch.objects.exists() and not Export.objects.exists()
    specimen_accession = Accession.objects.get(client_reference=SEED_REFERENCE)
    versions = list(ReportVersion.objects.all())
    assert [version.accession_id for version in versions] == [specimen_accession.pk] * 2
    first, final = versions
    assert [(version.number, version.kind) for version in versions] == [
        (1, Kind.PRELIMINARY),
        (2, Kind.FINAL),
    ]
    assert specimen_accession.status == Status.FINAL
    assert json.loads(final.release)["replaces"] == [first.code]
    assert set(first.reported_orders.values_list("state", flat=True)) == {
        ReportedState.PENDING,
        ReportedState.REVIEWED,
    }
    assert (
        list(final.reported_orders.values_list("state", flat=True)) == [ReportedState.REVIEWED] * 2
    )

    specimens = list(specimen_accession.specimens.all())
    assert len(specimens) == 2 and all(specimen.is_demonstration for specimen in specimens)
    marks = {specimen.display_code for specimen in specimens}
    assert all(code.endswith(" (demonstration)") for code in marks)
    client.force_login(User.objects.get(username="demo_pathologist"))
    for version in versions:
        content = json.loads(version.content)
        assert {specimen["code"] for specimen in content["specimens"]} == marks
        page = client.get(reverse("reports:version", args=[version.pk]))
        assert page.status_code == 200
        pdf = client.get(reverse("reports:version-pdf", args=[version.pk]))
        assert pdf.status_code == 200
        text = "".join("\n".join(pdf_text(pdf.content)).split())
        for code in marks:
            assert code in page.content.decode()
            assert "".join(code.split()) in text
        results = [
            line
            for specimen in content["specimens"]
            for test in specimen["tests"]
            for line in test.get("lines", [])
        ]
        assert results and all(line["demo"] for line in results)

    now = datetime.now(UTC)
    for model, field in (
        (Accession, "received_at"),
        (Specimen, "decided_at"),
        (OrderedTest, "ordered_at"),
        (ResultRevision, "changed_at"),
        (OrderCompletion, "completed_at"),
        (Review, "reviewed_at"),
        (ReportVersion, "released_at"),
        (AuditEvent, "occurred_at"),
    ):
        assert not model.objects.filter(**{f"{field}__gt": now}).exists(), field
    assert specimen_accession.received_at <= first.released_at <= final.released_at <= now


@pytest.mark.usefixtures("seed_before_portal", "seed_before_group_reports")  # Ruled (26): portal
def test_reseed_and_reset_keep_all_example_specimens_marked_and_dates_in_the_past(client, settings):
    # Pick a zone that is on a different calendar date from UTC for this run.
    settings.TIME_ZONE = "Pacific/Kiritimati" if timezone.now().hour >= 10 else "Pacific/Pago_Pago"
    with timezone.override(UTC):
        _seed()
        _release_examples(client)
        models = (
            Accession,
            Specimen,
            OrderedTest,
            Result,
            Review,
            ReportVersion,
            ReportedOrder,
            AuditEvent,
        )
        original = rows(*models)
        _seed()
        assert rows(*models) == original

        call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
        _release_examples(client)
        assert not AuditEvent.objects.filter(
            pk__in=[event["id"] for event in original["core.AuditEvent"]]
        ).exists()


def test_demo_before_assignment_keeps_all_work_until_a_fresh_reset():
    _migrate(RESULTS_CASES)
    # Susceptibility (results 0013) follows necropsy cases on its own branch: keep it applied.
    _migrate(RESULTS_SUSCEPTIBILITY)
    tables = {model._meta.db_table for model in (CaseAssignment, PreliminaryReportDeadline)}
    assert tables.isdisjoint(connection.introspection.table_names())
    assert RESULTS_CASES in _applied() and CASES_MERGE in _applied()
    with before_titre_results():
        _seed()
    narrative = OrderedTest.objects.get(test__code="DEMO-NARR")
    assert narrative.results.get().kind == "narrative"
    assert not OrderedTest.objects.filter(test__code="DEMO-CASE").exists()
    models = (OrderedTest, Result, ResultRevision, Review, ReportVersion, ReportedOrder, AuditEvent)
    before = rows(*models)
    assert all(before.values())

    _migrate(RESULTS_LEAF)
    _migrate(REPORT_SUSCEPTIBILITY_MERGE)
    assert tables <= set(connection.introspection.table_names())
    assert rows(*models) == before
    _seed()
    assert rows(*models) == before
    assert not CaseAssignment.objects.exists() and not PreliminaryReportDeadline.objects.exists()

    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    assignment = CaseAssignment.objects.get()
    assert assignment.order.test_code == "DEMO-CASE"
    assert assignment.pathologist.username == "demo_pathologist"
    assert assignment.recorded_by.username == "demo_supervisor"
    assert not OrderedTest.objects.get(test__code="DEMO-NARR").case_assignments.exists()
    assert not PreliminaryReportDeadline.objects.exists()


# Develop holds both the amended reports and the titre and calculation items. The amendment inputs,
# culture findings and narrative items follow them: take down only what they add, with the empty
# merges and the add-on tests rule after reports 0004, and upgrade again.
BEFORE_INPUTS = (
    (REPORT_AMEND, CRITICAL_RESULTS, CRITICAL_LIMITS),
    (
        # The price lists and invoices items follow the add-on tests rule, so they come first.
        ADD_ONS,
        BILLING,
        INVOICES,
        CRITICAL_MERGE,
        CULTURE_LISTS,
        CULTURE_MERGE,
        NARRATIVE_SETTINGS,
        CATALOG_LEAF,
        CATALOG_SUSCEPTIBILITY,
        METHODS,
        METHOD_RULES,
        # The result holds item sorts before the later results and needs the report
        # recipients item.
        DELIVERIES,
        HOLDS,
        HOLDS_RUNS,
        CULTURE_FINDINGS,
        RESULTS_NARRATIVE,
        RESULTS_IMAGES,
        INPUTS,
        REPORT_FINDINGS,
        REPORT_NARRATIVE,
        REPORT_IMAGES,
        REFERRALS,
        RESULTS_CASES,
        RESULTS_SUSCEPTIBILITY,
        REPORTS_LEAF,
        ADD_ONS_MERGE,
        FINDINGS_MERGE,
        NARRATIVE_MERGE,
        IMAGES_MERGE,
        REPORT_CASES,
        CASES_MERGE,
        REPORT_SUSCEPTIBILITY,
        DELIVERIES_MERGE,
        GROUP_COUNTS,
        REPORT_SUSCEPTIBILITY_MERGE,
        RESULTS_ASSIGNMENTS,
        RESULTS_LEAF,
    ),
)


@contextmanager
def predecessor_upgrade(previous, upgrade):
    """Populate the exact predecessor tables before comparing every original column."""
    for target in previous:
        _migrate(target)
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    assert [
        (step.app_label, step.name, backwards)
        for step, backwards in executor.migration_plan(latest)
    ] == [(*target, False) for target in upgrade]
    assert connection.settings_dict["NAME"].startswith("test_")
    old = executor.loader.project_state(list(executor.loader.applied_migrations)).apps
    yield old
    historical = [
        old.get_model(model._meta.label)
        for model in (
            Accession,
            Subject,
            Specimen,
            OrderedTest,
            Component,
            TestRevision,
            Result,
            ResultRevision,
            OrderCompletion,
            Review,
            ReportVersion,
            ReportedOrder,
            AuditEvent,
        )
    ]
    amended = (
        old.get_model("reports.ReportVersion").objects.filter(amendment__isnull=False).exists()
    )
    if amended:
        historical.extend(
            [old.get_model("reports.Amendment"), old.get_model("reports.AmendmentTarget")]
        )
        assert (
            old.get_model("reports.ReportVersion").objects.filter(amendment__isnull=False).count()
            == 1
        )
    else:
        assert old.get_model("results.Result").objects.filter(calculation__isnull=False).exists()
        assert old.get_model("results.Result").objects.filter(kind="titre").exists()
    assert all(rows(*historical).values())
    # A manually recorded amendment need not have used any reference interval.
    historical.append(old.get_model("catalog.ReferenceInterval"))
    before = rows(*historical)
    executor.migrate(latest)
    assert rows(*historical) == before
    assert set(upgrade) <= _applied()
    # The predecessor already holds critical limits, so the demonstration's limit and the values
    # judged against it are among the historical rows compared above.
    assert not ResultCall.objects.exists()
    assert not Component.objects.exclude(amount_list=None, identification_list=None).exists()
    for model in (Result, ResultRevision):
        assert not model.objects.exclude(findings__isnull=True, narrative__isnull=True).exists()
    if amended:
        with pytest.raises(IntegrityError, match="Amendment records"):
            _migrate(REPORT_AMEND)
        # The empty findings rule can reverse before the amendment-input guard blocks.
        assert INPUTS in _applied()
        MigrationExecutor(connection).migrate(latest)
        assert CASES_MERGE in _applied()
    else:
        # The demonstration's critical comparison keeps the critical results columns: their
        # guard refuses before the calculation guard is reached.
        with pytest.raises(OperationalError, match="0007_critical_results cannot be unapplied"):
            _migrate(TITRE_RESULTS)
        assert {CALCULATED_RESULTS, CRITICAL_RESULTS} <= _applied()
        MigrationExecutor(connection).migrate(latest)
        assert RESULTS_LEAF in _applied()
    assert rows(*historical) == before


def test_released_amendment_survives_adding_amendment_inputs_and_findings(
    request, releaser, sup, tech
):
    # The order predates both billing and the method register. A modern order would
    # carry protected charge and approval history and correctly prevent reversal.
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        accession, reviewed_order = predecessor_orders(request, "accession", "reviewed_order")
    Lab.objects.update_or_create(
        pk=1, defaults={"name": "Example Laboratory", "address_line1": "10 Example Street"}
    )
    with predecessor_upgrade(*BEFORE_INPUTS):
        # This release predates culture findings, the referral register, billing and result
        # holds. Restrict today's readers and writers to the columns and apps in place, without
        # changing the schema.
        with (
            modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing", "holds"]}),
            before_titre_settings(),
            before_titre_results(),
            before_recipients(),
        ):
            original = release(releaser, accession).version
            amend(sup, accession, line(reviewed_order))
            enter(tech, reviewed_order, {"ALB": "31.9"}, reason=REASON)
            complete(tech, reviewed_order)
            review(releaser, reviewed_order)
            amended = release(releaser, accession).version
            assert amended.amendment.base == original


@pytest.mark.usefixtures("seed_before_reports")
def test_saved_calculations_and_titres_survive_adding_amendment_inputs():
    with predecessor_upgrade(*BEFORE_INPUTS) as old:
        # Save the report with the historical models, before culture findings, referrals,
        # billing and result holds.
        with (
            modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing", "holds"]}),
            before_titre_settings(),
            before_titre_results(),
        ):
            _seed()
            accession = Accession.objects.get(client_reference="CAH-8821")
            reading = read_accession(accession.pk)
        assert reading.reviewed and reading.kind == Kind.PRELIMINARY
        actor = User.objects.get(username="demo_pathologist")
        now = timezone.now()
        metadata = {
            "code": f"{accession.number}-R1",
            "number": 1,
            "kind": reading.kind,
            "released_at": now.isoformat(),
            "released_by": person(actor),
            "replaces": [],
            "replaced_kinds": [],
        }
        content = canonical(reading.content)
        document = pdf.render(reading.content, metadata)
        with transaction.atomic():
            version = old.get_model("reports.ReportVersion").objects.create(
                accession_id=accession.pk,
                number=1,
                code=metadata["code"],
                kind=reading.kind,
                released_at=now,
                released_by_id=actor.pk,
                content=content,
                content_sha256=sha(content),
                release=canonical(metadata),
                pdf=document,
                pdf_sha256=sha(document),
                pdf_size=len(document),
                orders_count=len(reading.orders),
            )
            for order, state, review_id in reading.orders:
                old.get_model("reports.ReportedOrder").objects.create(
                    version=version, order_id=order, state=state, review_id=review_id
                )
            old.get_model("accessions.Accession").objects.filter(pk=accession.pk).update(
                status=Status.PRELIMINARY
            )
