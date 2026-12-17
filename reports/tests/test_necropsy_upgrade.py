"""A pre-case release keeps its exact files. No rollback can discard later case records."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.tests.test_order_upgrade import migrate
from core.models import AuditEvent
from reports.models import Amendment, ReportedOrder, ReportVersion
from reports.tests import test_necropsy_cases as fixtures
from reports.tests.conftest import release
from reports.tests.test_order_images_upgrade import downloads
from reports.tests.test_upgrade import rows
from results.case_models import CaseSummary, NecropsyCase
from results.models import ResultRevision, Review
from results.tests.conftest import FULL_PANEL, complete, enter, review
from results.tests.test_order_images import add_image
from results.tests.titre_migrations import before_titre_results

body_type, body = fixtures.body_type, fixtures.body
body_order, case = fixtures.body_order, fixtures.case
pytestmark = pytest.mark.django_db(transaction=True)
BEFORE = ("results", "0010_order_images")


def test_pre_case_image_report_preserves_all_downloads(
    order, tech, reviewer, value, accession, sup
):
    try:
        migrate([BEFORE])
        executor = MigrationExecutor(connection)
        assert [
            (step.app_label, step.name, backwards)
            for step, backwards in executor.migration_plan(executor.loader.graph.leaf_nodes())
        ] == [
            ("results", "0011_necropsy_cases", False),
            ("results", "0013_susceptibility", False),
            ("reports", "0009_necropsy_cases", False),
            ("reports", "0019_merge_0009_necropsy_cases_0018_merge", False),
            ("reports", "0022_susceptibility", False),
            ("reports", "0020_merge_0006_report_recipients_0019_merge", False),
            ("reports", "0021_group_count_corrections", False),
            ("reports", "0023_merge_0021_group_count_corrections_0022_susceptibility", False),
            ("results", "0012_pathology_assignments", False),
            ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility", False),
        ]
        old = executor.loader.project_state(list(executor.loader.applied_migrations)).apps
        historical = [
            old.get_model(model._meta.label)
            for model in (ResultRevision, Review, ReportVersion, ReportedOrder, AuditEvent)
        ]
        with before_titre_results():
            enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
            add_image(tech, order)
            complete(tech, order)
            review(reviewer, order)
            version = release(reviewer, accession).version
            original = downloads(version)
            assert b"vl.report-data/5" in original[1]
        saved = rows(*historical)
        assert all(saved.values())
    finally:
        migrate()
    assert rows(*historical) == saved
    assert ReportedOrder.objects.get().case_approval_id is None
    assert not NecropsyCase.objects.exists()
    assert downloads(ReportVersion.objects.get(pk=version.pk)) == original

    # During a rolling deployment the earlier application can still open an amendment.
    old_amendment = old.get_model("reports.Amendment")
    assert "case_summaries" not in {field.name for field in old_amendment._meta.fields}
    with transaction.atomic():
        previous = old_amendment.objects.create(
            base_id=version.pk,
            opened_by_id=sup.pk,
            reason="Correct example wording",
            target_count=1,
        )
        old.get_model("reports.AmendmentTarget").objects.create(
            amendment_id=previous.pk,
            reported_id=ReportedOrder.objects.get().pk,
            original_id=ResultRevision.objects.filter(result__order=order).first().pk,
        )
        previous_order = old.get_model("accessions.OrderedTest").objects.get(pk=order.pk)
        previous_order.status = "in_progress"
        previous_order.revision += 1
        previous_order.save(update_fields=["status", "revision"])
    assert Amendment.objects.get(pk=previous.pk).case_summaries == []


def test_case_history_blocks_destructive_rollback(case, tech):
    fixtures.draft(tech, case)
    history = [NecropsyCase, CaseSummary, ResultRevision, AuditEvent]
    saved = rows(*history)
    try:
        with pytest.raises(IntegrityError, match="Cases or their history"):
            migrate([BEFORE])
    finally:
        migrate()
    assert rows(*history) == saved
