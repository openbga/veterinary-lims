"""Keep issued copies on the immediate predecessor and guard the first withdrawn file."""

import json

import pytest
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.tests.test_order_upgrade import migrate
from attachments.models import Attachment, AttachmentBlob
from core.models import AuditEvent
from reports import report_data
from reports.models import ReportedOrder, ReportVersion
from reports.tests.conftest import release
from reports.tests.test_amendments import amend, line
from reports.tests.test_upgrade import rows
from results.models import OrderFile, OrderFileRevision, ResultRevision, Review
from results.tests.conftest import FULL_PANEL, complete, enter, review
from results.tests.test_order_images import add_image, withdraw
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)
BEFORE = ("results", "0009_narrative")


def downloads(version):
    projected = report_data.project(json.loads(version.content), json.loads(version.release))
    return bytes(version.pdf), report_data.json_bytes(projected), report_data.csv_bytes(projected)


def test_previous_release_has_no_backfilled_images_and_keeps_every_download(
    order, tech, reviewer, sup, value, accession
):
    try:
        migrate([BEFORE])
        executor = MigrationExecutor(connection)
        assert {
            (step.app_label, step.name, backwards)
            for step, backwards in executor.migration_plan(executor.loader.graph.leaf_nodes())
        } == {
            ("results", "0010_order_images", False),
            ("reports", "0008_order_images", False),
            ("referrals", "0001_referral_laboratories", False),
            ("results", "0011_necropsy_cases", False),
            ("results", "0013_susceptibility", False),
            ("reports", "0018_merge_0008_order_images_0017_merge", False),
            ("reports", "0009_necropsy_cases", False),
            ("reports", "0019_merge_0009_necropsy_cases_0018_merge", False),
            ("reports", "0022_susceptibility", False),
            ("reports", "0020_merge_0006_report_recipients_0019_merge", False),
            ("reports", "0021_group_count_corrections", False),
            ("reports", "0023_merge_0021_group_count_corrections_0022_susceptibility", False),
            ("results", "0012_pathology_assignments", False),
            ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility", False),
        }
        old = executor.loader.project_state(list(executor.loader.applied_migrations)).apps
        historical = [
            old.get_model(model._meta.label)
            for model in (ResultRevision, Review, ReportVersion, ReportedOrder, AuditEvent)
        ]
        # The predecessor has no referral register: enter results there without its evidence.
        with modify_settings(INSTALLED_APPS={"remove": ["referrals"]}), before_titre_results():
            enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
            complete(tech, order)
            review(reviewer, order)
            version = release(reviewer, accession).version
            original = downloads(version)
        saved = rows(*historical)
        assert all(saved.values())
    finally:
        migrate()
    assert rows(*historical) == saved
    assert Review.objects.get().image_manifest is None
    assert not OrderFile.objects.exists()
    amend(sup, accession, line(order), reason="Include the diagram")
    added = add_image(tech, order, reason="Print diagram with the corrected copy")
    complete(tech, order)
    review(reviewer, order)
    revised = release(reviewer, accession).version
    assert added.caption.encode() in downloads(revised)[1]
    assert added.caption.encode() not in original[1]
    assert downloads(ReportVersion.objects.get(pk=version.pk)) == original


def test_even_a_withdrawn_staff_file_blocks_destructive_rollback(order, tech, sup):
    file = add_image(tech, order, selected=False)
    withdraw(sup, order, file)
    history = [OrderFile, OrderFileRevision, Attachment, AttachmentBlob, AuditEvent]
    saved = rows(*history)
    try:
        with pytest.raises(IntegrityError, match="reports.0008_order_images"):
            migrate([BEFORE])
    finally:
        migrate()
    assert rows(*history) == saved
