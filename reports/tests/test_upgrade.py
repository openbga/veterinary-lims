"""The upgrade path: a demonstration seeded before reports keeps every earlier row when the reports
migrations are applied, and its reviewed accession can then be released; and the reverse of each
migration refuses while a version, its rows or its history exist, and reverses an empty app
cleanly."""

import io

import pytest
from django.core.management import call_command
from django.db import DatabaseError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import modify_settings

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.specimen_models import Specimen
from accessions.tests.conftest import PASSWORD
from accounts.models import User
from core import seeding
from core.models import AuditEvent, Lab
from reports.content import content_sha256, read_accession
from reports.models import ReportVersion
from reports.selectors import unreleased_figures
from reports.services import ReleaseClaim, release_report
from results.models import Result, ResultRevision, Review

pytestmark = pytest.mark.django_db(transaction=True)

ZERO = ("reports", None)
RULES = ("reports", "0002_report_rules")
TABLES = ("reports", "0001_reports")


def rows(*models):
    return {m._meta.label: list(m.objects.order_by("pk").values()) for m in models}


def migrate(target):
    MigrationExecutor(connection).migrate([target])


def applied():
    return MigrationExecutor(connection).loader.applied_migrations


@pytest.fixture(autouse=True)
def laboratory():  # the seed sets up its own laboratory profile
    return None


def test_a_demonstration_seeded_before_reports_upgrades_and_releases(monkeypatch):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    try:
        migrate(ZERO)
        assert ("results", "0012_pathology_assignments") not in applied()
        with (
            monkeypatch.context() as before_reports,
            modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing", "holds"]}),
        ):
            before_reports.setattr(
                seeding,
                "SEED_APPS",
                # The two dated indicator examples also require released reports.
                tuple(
                    app
                    for app in seeding.SEED_APPS
                    if app not in ("reports", "indicators", "referrals")
                ),
            )
            # Assignments depend on report history and had no example on this predecessor.
            before_reports.setattr("results.pathology_seed.seed_pathology", lambda *a, **kw: None)
            call_command("seed_demo", verbosity=0, stdout=io.StringIO())
        earlier = (Lab, Accession, Specimen, OrderedTest, Result, ResultRevision, Review)
        earlier += (AuditEvent,)
        before = rows(*earlier)

        MigrationExecutor(connection).migrate(latest)

        assert rows(*earlier) == before
        assert not ReportVersion.objects.exists()
        assert unreleased_figures().count == 1
        # The upgraded demonstration's reviewed accession is released as it stands.
        first = Accession.objects.get(client_reference="CAH-8821")
        reading = read_accession(first.pk)
        done = release_report(
            actor=User.objects.get(username="demo_pathologist"),
            accession_id=first.pk,
            shown=ReleaseClaim(content_sha256(reading.content), 0),
        )
        assert done.version.kind == "preliminary"
        assert unreleased_figures().count == 0
        # Seeding again adds nothing to an upgraded demonstration.
        call_command("seed_demo", verbosity=0, stdout=io.StringIO())
        assert ReportVersion.objects.count() == 1
        # Kept: the reverse is refused while the version and its history exist.
        for target in (TABLES, ZERO):
            with pytest.raises(DatabaseError, match="manage.py migrate"):
                migrate(target)
            assert RULES in applied()
    finally:
        MigrationExecutor(connection).migrate(latest)


def test_an_empty_app_reverses_cleanly():
    try:
        migrate(ZERO)
        assert not any(
            name.startswith("reports_") for name in connection.introspection.table_names()
        )
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regprocedure('reports_version_rules()')")
            assert cursor.fetchone() == (None,)
    finally:
        migrate(RULES)


@pytest.mark.parametrize("target", [TABLES, ZERO])
def test_the_history_of_a_version_alone_refuses_the_reverse(target, make_user):
    AuditEvent.objects.create(
        actor=make_user("guard-check", "supervisor"),
        object_type="reports.reportversion",
        object_id="4",
        action="reportversion.released",
        reason="Synthetic record",
    )
    try:
        with pytest.raises(DatabaseError, match="manage.py migrate"):
            migrate(target)
        assert RULES in applied()
    finally:
        migrate(RULES)


def test_the_tables_refuse_dropping_with_a_row_once_the_rules_are_gone(make_user):
    """reports.0001 guards its tables too: with the rules reversed, history written then refuses
    dropping the tables."""
    account = make_user("guard-tables", "supervisor")
    try:
        migrate(TABLES)
        AuditEvent.objects.create(
            actor=account,
            object_type="reports.reportedorder",
            object_id="1",
            action="report.synthetic",
            reason="Synthetic record",
        )
        with pytest.raises(DatabaseError, match="manage.py migrate"):
            migrate(ZERO)
        assert TABLES in applied()
    finally:
        migrate(RULES)  # the test's rows go with the test database's flush (TRUNCATE)
