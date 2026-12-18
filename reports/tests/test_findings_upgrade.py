"""Install the findings extension on the immediate predecessor, including a released result."""

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.order_models import OrderedTest
from accessions.tests.test_order_upgrade import migrate
from catalog.models import Component, TestRevision
from catalog.tests.migration_helpers import predecessor_orders
from catalog.tests.titre_migrations import before_titre_settings
from core.models import AuditEvent
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import release
from reports.tests.test_upgrade import rows
from results.findings import Reference
from results.models import Result, ResultRevision, Review
from results.tests.conftest import FULL_PANEL, complete, enter, review
from results.tests.test_derived_specimens import derive  # noqa: F401
from results.tests.test_findings import example, save  # noqa: F401
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE = ("catalog", "0011_critical_limits")
# Taking catalog down to 0011 also takes down develop's critical limits merge and the empty merges
# that join the later items to develop's catalog and reports migrations.
AFTER = [
    ("catalog", "0017_merge_0011_critical_limits_0016_merge"),
    ("catalog", "0012_culture_lists"),
    ("catalog", "0018_merge_0012_culture_lists_0017_merge"),
    ("catalog", "0013_narrative"),
    ("catalog", "0019_merge_0013_narrative_0018_merge"),
    ("catalog", "0020_susceptibility"),
    ("catalog", "0021_method_register"),
    ("catalog", "0022_method_register_rules"),
    ("results", "0008_culture_findings"),
    ("results", "0009_narrative"),
    ("results", "0010_order_images"),
    ("reports", "0006_culture_findings"),
    ("reports", "0007_narrative"),
    ("reports", "0008_order_images"),
    ("referrals", "0001_referral_laboratories"),
    ("results", "0011_necropsy_cases"),
    ("results", "0013_susceptibility"),
    ("reports", "0016_merge_0006_culture_findings_0015_merge"),
    ("reports", "0017_merge_0007_narrative_0016_merge"),
    ("reports", "0018_merge_0008_order_images_0017_merge"),
    ("reports", "0009_necropsy_cases"),
    ("reports", "0019_merge_0009_necropsy_cases_0018_merge"),
    ("reports", "0022_susceptibility"),
    ("reports", "0020_merge_0006_report_recipients_0019_merge"),
    ("reports", "0021_group_count_corrections"),
    ("reports", "0023_merge_0021_group_count_corrections_0022_susceptibility"),
    ("results", "0012_pathology_assignments"),
    ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility"),
]


def test_exact_prior_columns_and_released_bytes_survive(request, tech, releaser, value, accession):
    (order,) = predecessor_orders(request, "order")
    try:
        migrate([BEFORE])
        executor = MigrationExecutor(connection)
        leaves = executor.loader.graph.leaf_nodes()
        assert [
            (step.app_label, step.name, backwards)
            for step, backwards in executor.migration_plan(leaves)
        ] == [(*step, False) for step in AFTER]
        old = executor.loader.project_state(list(executor.loader.applied_migrations)).apps
        historical = [
            old.get_model(model._meta.label)
            for model in (
                Component,
                TestRevision,
                OrderedTest,
                Result,
                ResultRevision,
                Review,
                ReportVersion,
                ReportedOrder,
                AuditEvent,
            )
        ]
        # The predecessor has no referral register: enter results there without its evidence.
        with (
            modify_settings(INSTALLED_APPS={"remove": ["referrals"]}),
            before_titre_settings(),
            before_titre_results(),
        ):
            enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
            complete(tech, order)
            review(releaser, order)
            release(releaser, accession)
        original = rows(*historical)
        assert all(original.values())
    finally:
        migrate()
    assert rows(*historical) == original
    assert not Component.objects.exclude(amount_list=None, identification_list=None).exists()
    for model in (Result, ResultRevision):
        assert not model.objects.filter(findings__isnull=False).exists()
    assert ReportVersion.objects.get().is_final


@pytest.mark.parametrize("has_entry", [False, True])
def test_downgrading_cannot_remove_references_or_catalog_history(
    request,
    tech,
    has_entry,
):
    (x,) = predecessor_orders(request, "example")
    if has_entry:
        save(tech, x, Reference(x.first.pk, x.amount.pk))
    original = rows(Component, TestRevision, Result, ResultRevision, AuditEvent)
    try:
        expected = "reports.0006_culture_findings" if has_entry else "catalog.0012_culture_lists"
        with pytest.raises(IntegrityError, match=expected):
            migrate([BEFORE])
    finally:
        migrate()
    assert rows(Component, TestRevision, Result, ResultRevision, AuditEvent) == original
