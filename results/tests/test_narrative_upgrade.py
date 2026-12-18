"""Upgrade a released order from the preceding schema and refuse a destructive rollback."""

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.tests.test_order_upgrade import migrate
from catalog.models import Component, TestRevision
from catalog.tests.migration_helpers import predecessor_orders
from core.models import AuditEvent, SignOff
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import laboratory, release  # noqa: F401
from reports.tests.test_upgrade import rows
from results.models import Result, ResultRevision, Review
from results.narrative_snippets import save_snippet
from results.tests.conftest import FULL_PANEL, complete, enter, review
from results.tests.test_narrative import DRAFT, pathology  # noqa: F401
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)
BEFORE = ("catalog", "0012_culture_lists")


def test_ordinary_releases_retain_every_original_column_without_a_backfilled_signature(
    request, tech, reviewer, value, accession
):
    (order,) = predecessor_orders(request, "order")
    try:
        migrate([BEFORE])
        executor = MigrationExecutor(connection)
        assert [
            (step.app_label, step.name, backwards)
            for step, backwards in executor.migration_plan(executor.loader.graph.leaf_nodes())
        ] == [
            # The empty merges join the later items to the earlier ones.
            ("catalog", "0018_merge_0012_culture_lists_0017_merge", False),
            ("catalog", "0013_narrative", False),
            ("catalog", "0019_merge_0013_narrative_0018_merge", False),
            ("catalog", "0020_susceptibility", False),
            ("catalog", "0021_method_register", False),
            ("catalog", "0022_method_register_rules", False),
            ("results", "0009_narrative", False),
            ("results", "0010_order_images", False),
            ("reports", "0007_narrative", False),
            ("reports", "0008_order_images", False),
            ("referrals", "0001_referral_laboratories", False),
            ("results", "0011_necropsy_cases", False),
            ("results", "0013_susceptibility", False),
            ("reports", "0017_merge_0007_narrative_0016_merge", False),
            ("reports", "0018_merge_0008_order_images_0017_merge", False),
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
            for model in (
                Component,
                TestRevision,
                Result,
                ResultRevision,
                Review,
                ReportVersion,
                ReportedOrder,
                AuditEvent,
            )
        ]
        # The predecessor has no referral register: enter results there without its evidence.
        with modify_settings(INSTALLED_APPS={"remove": ["referrals"]}), before_titre_results():
            enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
            complete(tech, order)
            review(reviewer, order)
            release(reviewer, accession)
        saved = rows(*historical)
        assert all(saved.values())
    finally:
        migrate()
    assert rows(*historical) == saved
    assert not SignOff.objects.exists() and not Review.objects.exclude(sign_off=None).exists()
    for model in (Result, ResultRevision):
        assert not model.objects.exclude(narrative__isnull=True).exists()


@pytest.mark.parametrize(
    ("stage", "message"),
    [("catalog", "catalog.0013"), ("snippet", "results.0009"), ("entry", "reports.0007")],
)
def test_downgrade_refuses_to_drop_narrative_history(
    stage,
    message,
    request,
    tech,
    pathologist,
):
    (pathology,) = predecessor_orders(request, "pathology")  # noqa: F811
    if stage == "snippet":
        save_snippet(actor=pathologist, title="Original", text="Reusable wording.")
    if stage == "entry":
        enter(tech, pathology, {"NAR": DRAFT})
    historical = [Component, TestRevision, Result, ResultRevision, AuditEvent]
    saved = rows(*historical)
    try:
        with pytest.raises(IntegrityError, match=message):
            migrate([BEFORE])
    finally:
        migrate()
    assert rows(*historical) == saved
