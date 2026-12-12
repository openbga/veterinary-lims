"""Exercise the exact train predecessor's seed, upgrade guards and newly released examples."""

import json
import subprocess
import tarfile
from contextlib import contextmanager
from datetime import UTC, datetime
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, Status, Subject
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accessions.tests.migration_helpers import current_subject_columns
from accessions.tests.order_fixtures import cancel
from accessions.tests.test_check_derived_upgrade_from_main import DEMO_PASSWORD, run_main
from accounts.models import User
from catalog.interval_models import ReferenceInterval
from catalog.models import Component, TestRevision
from catalog.revisions import revision_components
from catalog.tests.titre_migrations import before_titre_settings
from core.models import AuditEvent, Lab
from reports import pdf
from reports.content import canonical, person, read_accession
from reports.models import Kind, ReportedOrder, ReportedState, ReportVersion
from reports.tests.conftest import pdf_text, release
from reports.tests.test_amendments import REASON, amend, line
from reports.tests.test_database import sha
from reports.tests.test_upgrade import rows
from results.models import OrderCompletion, Result, ResultCall, ResultRevision, Review
from results.pathology_models import CaseAssignment, PreliminaryReportDeadline
from results.tests.conftest import complete, enter, grant_review, review
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)

BASE = "5b08fdb"
BASE_ACCESSIONS = ("accessions", "0032_order_panel_rules")
BASE_ACCOUNTS = ("accounts", "0004_single_sign_on")
BASE_RESULTS = ("results", "0002_result_database_rules")
BASE_CATALOG = ("catalog", "0008_panel_rules")
BASE_JOBS = ("jobs", "0001_initial")
CATALOG = ("catalog", "0009_titre_settings")
CALCULATION_SETTINGS = ("catalog", "0010_calculation_settings")
CRITICAL_LIMITS = ("catalog", "0011_critical_limits")
CULTURE_LISTS = ("catalog", "0012_culture_lists")
CATALOG_LEAF = ("catalog", "0013_narrative")
ACCESSIONS = ("accessions", "0050_report_statuses")
DASHBOARD = ("accessions", "0051_specimen_decided_at_index")
ACCESSIONS_LEAF = ("accessions", "0052_amended_reports")
ACCOUNTS = ("accounts", "0005_review_results_capability")
RESULTS = ("results", "0004_review_database_rules")
TITRE_RESULTS = ("results", "0005_titre_results")
CALCULATED_RESULTS = ("results", "0006_calculated_results")
CRITICAL_RESULTS = ("results", "0007_critical_results")
CULTURE_FINDINGS = ("results", "0008_culture_findings")
RESULTS_NARRATIVE = ("results", "0009_narrative")
RESULTS_IMAGES = ("results", "0010_order_images")
RESULTS_CASES = ("results", "0011_necropsy_cases")
RESULTS_LEAF = ("results", "0012_pathology_assignments")
JOBS_LEAF = ("jobs", "0002_report_notices")
REPORT_TABLES = ("reports", "0001_reports")
REPORT_RULES = ("reports", "0002_report_rules")
NOTICES = ("reports", "0003_report_notices")
AMENDMENTS = ("reports", "0004_amended_reports")
INPUTS = ("reports", "0005_amendment_inputs")
REPORTED_FINDINGS = ("reports", "0006_culture_findings")
REPORTS_NARRATIVE = ("reports", "0007_narrative")
REPORTS_IMAGES = ("reports", "0008_order_images")
REPORTS_LEAF = ("reports", "0009_necropsy_cases")
NO_REPORTS = ("reports", None)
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


@pytest.mark.usefixtures("seed_before_portal")  # Ruled (26): portal
def test_exact_predecessor_upgrades_then_releases_both_statuses(base_tree, client):
    predecessor = (BASE_RESULTS, BASE_ACCOUNTS, BASE_ACCESSIONS, BASE_CATALOG, BASE_JOBS)
    for target in (NO_REPORTS, *predecessor):
        _migrate(target)
    applied = _applied()
    assert set(predecessor) <= applied
    assert {
        ACCESSIONS,
        DASHBOARD,
        ACCESSIONS_LEAF,
        ACCOUNTS,
        RESULTS,
        TITRE_RESULTS,
        CALCULATED_RESULTS,
        CRITICAL_RESULTS,
        CULTURE_FINDINGS,
        RESULTS_NARRATIVE,
        RESULTS_IMAGES,
        RESULTS_CASES,
        RESULTS_LEAF,
        CATALOG,
        CALCULATION_SETTINGS,
        CRITICAL_LIMITS,
        CULTURE_LISTS,
        CATALOG_LEAF,
        JOBS_LEAF,
        REPORT_TABLES,
        REPORT_RULES,
        NOTICES,
        AMENDMENTS,
        INPUTS,
        REPORTED_FINDINGS,
        REPORTS_NARRATIVE,
        REPORTS_IMAGES,
        REPORTS_LEAF,
    }.isdisjoint(applied)
    assert not {"preliminary", "final", "amended"}.intersection(_status_check().split("'"))
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(cursor, "accessions_subject")
        assert "amended_name" not in {c.name for c in columns}
        notices = connection.introspection.get_table_description(cursor, "jobs_notice")
        assert next(c for c in notices if c.name == "recipient_id").null_ok is False

    assert connection.settings_dict["NAME"].startswith("test_")
    run_main(base_tree, "migrate", "--check")
    run_main(base_tree, "seed_demo", "--verbosity=0")
    # Compare all original columns at their historical definitions, then check
    # the new subject, titre, calculation and critical fields separately.
    historical = MigrationExecutor(connection).loader.project_state(list(_applied())).apps
    before = tuple(
        historical.get_model(m._meta.label)
        for m in (
            Lab,
            Accession,
            Subject,
            Specimen,
            OrderedTest,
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
    applied = _applied()
    for steps in (
        [ACCESSIONS, DASHBOARD, ACCESSIONS_LEAF],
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
            RESULTS_LEAF,
        ],
        [CATALOG, CALCULATION_SETTINGS, CRITICAL_LIMITS, CULTURE_LISTS, CATALOG_LEAF],
        [BASE_JOBS, JOBS_LEAF],
        [
            REPORT_TABLES,
            REPORT_RULES,
            NOTICES,
            AMENDMENTS,
            INPUTS,
            REPORTED_FINDINGS,
            REPORTS_NARRATIVE,
            REPORTS_IMAGES,
            REPORTS_LEAF,
        ],
    ):
        app, leaf = steps[0][0], steps[-1]
        assert graph.leaf_nodes(app) == [leaf]
        plan = [node for node in graph.forwards_plan(leaf) if node[0] == app]
        assert plan[-len(steps) :] == steps
        assert set(steps) <= applied
    assert {"preliminary", "final", "amended"} <= set(_status_check().split("'"))
    assert rows(*before) == saved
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

    accession = Accession.objects.get(client_reference="CAH-8821")
    reviewer = grant_review(User.objects.get(username="demo_pathologist"))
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
    for target in (BASE_ACCESSIONS, REPORT_TABLES, NO_REPORTS):
        with pytest.raises(IntegrityError, match="manage.py migrate"):
            _migrate(target)
        assert {ACCESSIONS, REPORT_TABLES, REPORT_RULES} <= _applied()
        # A different app's migration can have reversed before the refusal.
        call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
        assert rows(*before, ReportVersion, ReportedOrder) == saved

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


@pytest.mark.usefixtures("seed_before_portal")  # Ruled (26): portal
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
    tables = {model._meta.db_table for model in (CaseAssignment, PreliminaryReportDeadline)}
    assert tables.isdisjoint(connection.introspection.table_names())
    assert RESULTS_CASES in _applied() and REPORTS_LEAF in _applied()
    with before_titre_results():
        _seed()
    narrative = OrderedTest.objects.get(test__code="DEMO-NARR")
    assert narrative.results.get().kind == "narrative"
    assert not OrderedTest.objects.filter(test__code="DEMO-CASE").exists()
    models = (OrderedTest, Result, ResultRevision, Review, ReportVersion, ReportedOrder, AuditEvent)
    before = rows(*models)
    assert all(before.values())

    _migrate(RESULTS_LEAF)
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


FROM_AMENDMENTS = (
    (BASE_CATALOG,),
    (
        CATALOG,
        CALCULATION_SETTINGS,
        CRITICAL_LIMITS,
        CULTURE_LISTS,
        CATALOG_LEAF,
        TITRE_RESULTS,
        CALCULATED_RESULTS,
        CRITICAL_RESULTS,
        CULTURE_FINDINGS,
        RESULTS_NARRATIVE,
        RESULTS_IMAGES,
        RESULTS_CASES,
        INPUTS,
        REPORTED_FINDINGS,
        REPORTS_NARRATIVE,
        REPORTS_IMAGES,
        REPORTS_LEAF,
        RESULTS_LEAF,
    ),
)
FROM_CALCULATIONS = (
    (DASHBOARD, REPORT_RULES, BASE_JOBS, CALCULATED_RESULTS, CALCULATION_SETTINGS),
    (
        ACCESSIONS_LEAF,
        CRITICAL_LIMITS,
        CULTURE_LISTS,
        CATALOG_LEAF,
        JOBS_LEAF,
        CRITICAL_RESULTS,
        CULTURE_FINDINGS,
        RESULTS_NARRATIVE,
        RESULTS_IMAGES,
        RESULTS_CASES,
        NOTICES,
        AMENDMENTS,
        INPUTS,
        REPORTED_FINDINGS,
        REPORTS_NARRATIVE,
        REPORTS_IMAGES,
        REPORTS_LEAF,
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
    if AMENDMENTS not in upgrade:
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
    assert not ReferenceInterval.objects.exclude(critical_low=None, critical_high=None).exists()
    assert not ResultCall.objects.exists()
    assert not Component.objects.exclude(amount_list=None, identification_list=None).exists()
    for model in (Result, ResultRevision):
        assert not model.objects.exclude(
            critical_low=None,
            critical_high=None,
            critical_flag="",
            findings__isnull=True,
            narrative__isnull=True,
        ).exists()
    if AMENDMENTS not in upgrade:
        with pytest.raises(IntegrityError, match="Amendment records"):
            _migrate(AMENDMENTS)
        # The empty findings rule can reverse before the amendment-input guard blocks.
        assert INPUTS in _applied()
        MigrationExecutor(connection).migrate(latest)
        assert REPORTS_LEAF in _applied()
    else:
        with pytest.raises(IntegrityError, match="0006_calculated_results cannot be unapplied"):
            _migrate(TITRE_RESULTS)
        # The empty critical columns may reverse before the calculation guard blocks.
        assert CALCULATED_RESULTS in _applied()
        MigrationExecutor(connection).migrate(latest)
        assert RESULTS_LEAF in _applied()
    assert rows(*historical) == before


def test_released_amendment_survives_adding_titres_and_calculations(
    accession, reviewed_order, releaser, sup, tech
):
    Lab.objects.update_or_create(
        pk=1, defaults={"name": "Example Laboratory", "address_line1": "10 Example Street"}
    )
    with predecessor_upgrade(*FROM_AMENDMENTS):
        # This release did not yet have a titre note to display. Restrict today's
        # readers and writers to the original columns, without changing the schema.
        with (
            before_titre_settings(),
            before_titre_results(),
            patch.object(Result, "titre_interpretation", ""),
            patch.object(ResultRevision, "titre_interpretation", ""),
        ):
            original = release(releaser, accession).version
            amend(sup, accession, line(reviewed_order))
            enter(tech, reviewed_order, {"ALB": "31.9"}, reason=REASON)
            complete(tech, reviewed_order)
            review(releaser, reviewed_order)
            amended = release(releaser, accession).version
            assert amended.amendment.base == original


@pytest.mark.usefixtures("seed_before_reports")
def test_saved_calculations_and_titres_survive_adding_amendments():
    with predecessor_upgrade(*FROM_CALCULATIONS) as old:
        # The current demonstration writers need the nullable subject column.
        # Remove it before saving the report with the historical models.
        with current_subject_columns(), before_titre_settings(), before_titre_results():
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
