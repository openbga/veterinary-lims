"""Exercise the precise pre-paperwork schema, seeded releases and individual rollback guards."""

import subprocess
import tarfile
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor

from accessions.models import Accession, OfficialDeclaration, OfficialOrder
from accessions.order_models import OrderedTest
from catalog.lab_tests import create_test
from catalog.models import TestRevision
from core.models import AuditEvent
from reports.models import ReportVersion
from reports.tests.test_upgrade import rows

from .migration_helpers import before_official_forms
from .test_check_derived_upgrade_from_main import DEMO_PASSWORD, run_main, table_counts

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db(transaction=True)

BASE = "37d9f457"
OLD_ACCESSIONS = ("accessions", "0051_specimen_decided_at_index")
OLD_CATALOG = ("catalog", "0008_panel_rules")
ACCESSIONS = ("accessions", "0057_official_forms")
CATALOG = ("catalog", "0014_official_forms")
REPORTS = ("reports", "0012_official_forms")


@pytest.fixture
def restore_tip():
    try:
        yield
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def seed_prior_state(monkeypatch):
    """Shallow checkouts use the actual old tables and all normal demo services."""
    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    with before_official_forms():
        call_command("seed_demo", verbosity=0, stdout=StringIO())


def test_populated_predecessor_keeps_every_revision_order_and_released_byte(
    tmp_path, restore_tip, monkeypatch
):
    assert connection.settings_dict["NAME"].startswith("test_")
    migrate(OLD_ACCESSIONS, OLD_CATALOG)
    repo = Path(__file__).resolve().parents[2]
    found = subprocess.run(
        ["git", "cat-file", "-e", f"{BASE}^{{commit}}"], cwd=repo, capture_output=True
    )
    if found.returncode:
        seed_prior_state(monkeypatch)
    else:
        archive = subprocess.check_output(["git", "archive", BASE], cwd=repo)
        with tarfile.open(fileobj=BytesIO(archive)) as source:
            source.extractall(path=tmp_path, filter="data")
        run_main(tmp_path, "migrate", "--check")
        run_main(tmp_path, "seed_demo", "--verbosity=0")
    models = (Accession, OrderedTest, TestRevision, ReportVersion, AuditEvent)
    before = rows(*models)
    assert len(before["reports.ReportVersion"]) == 3
    assert all(v["content"] and bytes(v["pdf"]) for v in before["reports.ReportVersion"])
    assert all(
        "official_form" not in item["content"]["test"] for item in before["catalog.TestRevision"]
    )
    counts = table_counts()
    assert "accessions_officialdeclaration" not in counts
    executor = MigrationExecutor(connection)
    assert [
        (m.app_label, m.name, backwards) for m, backwards in executor.migration_plan([REPORTS])
    ] == [(*CATALOG, False), (*ACCESSIONS, False), (*REPORTS, False)]
    migrate(REPORTS)
    assert rows(*models) == before
    assert table_counts() == {
        **counts,
        "accessions_officialdeclaration": 0,
        "accessions_officialorder": 0,
    }
    assert not OfficialDeclaration.objects.exists() and not OfficialOrder.objects.exists()
    with pytest.raises(IntegrityError, match="Accession records or their history exist"):
        migrate(OLD_ACCESSIONS)
    assert ACCESSIONS in MigrationExecutor(connection).loader.applied_migrations
    assert rows(*models) == before


def test_empty_reverse_and_catalog_guard_in_isolation(restore_tip, sup, serum, clinpath):
    migrate(OLD_ACCESSIONS, OLD_CATALOG)
    assert "accessions_officialorder" not in connection.introspection.table_names()
    migrate(CATALOG)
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
        migrate(OLD_CATALOG)
    assert CATALOG in MigrationExecutor(connection).loader.applied_migrations
    test.refresh_from_db()
    assert test.current_revision.content == original


def test_shallow_checkout_fixture_seeds_real_predecessor_releases(restore_tip, monkeypatch):
    migrate(OLD_ACCESSIONS, OLD_CATALOG)
    seed_prior_state(monkeypatch)
    before = rows(ReportVersion, TestRevision, OrderedTest)
    assert len(before["reports.ReportVersion"]) == 3
    migrate(REPORTS)
    assert rows(ReportVersion, TestRevision, OrderedTest) == before
