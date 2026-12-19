"""Independent check (2026-12-10): a demonstration database seeded by origin/main's own code
(dca456e, `seed_demo` on its schema, every app's records present) upgrades to this release
unchanged, its pages open, `seed_demo` adds nothing, migration 0030's reverse is refused while the
rows exist, and `reset_demo` then gives the release's demonstration with every specimen marked.
The reverse without rows restores 0021 and upgrades again. Synthetic data only.

origin/main's code is taken with `git archive` into a temporary directory and run in a separate
process against this test's database, after the accessions app is migrated back to main's leaf
(0021): the database is then exactly main's schema (0030 is the only migration this branch adds).
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.specimen_models import DerivedKind, Specimen
from accessions.tests.test_order_upgrade import applied, migrate

MAIN = "dca456e"
ROOT = Path(__file__).resolve().parents[2]
EMPTY_DELIVERY_TABLES = {
    "reports_reportrecipient": 0,
    "reports_recipientrevocation": 0,
    "reports_reportdelivery": 0,
    "reports_reportdispatch": 0,
}
MAIN_LEAF = ("accessions", "0021_collection_premises_rules")
DERIVED = "0030_derived_specimens"
# Rule 26: the panels item adds accessions 0031 and 0032 after 0030, and the release reports item
# 0050 after them; the upgrade ends there.
# The amended reports item (0052) and the official forms item (0057) follow 0051; 0058 merges them
# and carries the same accession guard.
# The add-on tests item (0053) follows 0052; 0059 merges it with 0058 and carries the guard too.
# The group subjects item (0052) follows 0051; 0060 merges it with 0059 and carries the guard.
# The many animals item (0053) follows the group subjects item; 0061 merges it with 0060, carries
# the guard and adds the two empty receipt tables. The pooled specimens item (0054) follows 0053;
# 0062 merges it with 0061, carries the guard and adds the three empty pool tables.
MANY = "0053_many_animals"
POOLS = "0054_pool_records"
EMPTY_RECEIPT_TABLES = {
    "accessions_bulkreceipt": 0,
    "accessions_bulkrow": 0,
    "accessions_pool": 0,
    "accessions_poolmember": 0,
    "accessions_poolrevision": 0,
}
GROUPS = "0052_group_subjects"
LEAF = "0062_merge_0054_pool_records_0061_merge"
# Ruled (34): custody depends on the index. Upgrading adds two empty tables.
CUSTODY = ("custody", "0001_legal_cases")
EMPTY_CUSTODY = {"custody_legalcase": 0, "custody_custodyevent": 0}
EMPTY_METHODS = {
    "catalog_method": 0,
    "catalog_methodevidence": 0,
    "catalog_methodcorrection": 0,
}
EMPTY_BREAKPOINTS = {
    "catalog_breakpoint": 0,
    "catalog_organismgroup": 0,
    "catalog_organismgroup_members": 0,
}
RETENTION = ("retention", "0001_records")
RETENTION_LEAF = ("retention", "0002_cancelled_records")
EMPTY_RETENTION = {
    "retention_retentionclass": 0,
    "retention_schedule": 0,
    "retention_appliedclass": 0,
    "retention_event": 0,
}
NEW_COLUMNS = {"parent_id", "kind", "made_on", "is_demonstration"}
# The submissions app is installed after 0051. Upgrading an old demo creates no requests.
EMPTY_SUBMISSION_TABLES = {
    "submissions_requestcounter": 0,
    "submissions_submission": 0,
    "submissions_receipt": 0,
}
DEMO_PASSWORD = "synthetic-demo-check-0000"


@pytest.fixture(scope="module")
def main_tree(tmp_path_factory):
    # Ruled (CI: shallow clone): this evidence needs the repository's history. A shallow clone,
    # as continuous integration checks out, lacks the commit, so the test is skipped there and
    # runs as before wherever the commit is present.
    present = subprocess.run(
        ["git", "-C", str(ROOT), "cat-file", "-e", f"{MAIN}^{{commit}}"], capture_output=True
    )
    if present.returncode != 0:
        pytest.skip(f"needs commit {MAIN} of the repository's history, absent from a shallow clone")
    target = tmp_path_factory.mktemp("main-dca456e")
    archive = subprocess.run(
        ["git", "-C", str(ROOT), "archive", MAIN], check=True, capture_output=True
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive, check=True)
    return target


def run_main(main_tree, *args):
    db = connection.settings_dict
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("TEST_DATABASE_NAME", "PYTEST_XDIST_WORKER", "PYTHONPATH")
    }
    env.update(
        DATABASE_URL=(
            f"postgresql://{db['USER']}:{db['PASSWORD']}@{db['HOST']}:{db['PORT']}/{db['NAME']}"
        ),
        DEMO_PASSWORD=DEMO_PASSWORD,
        DEBUG="true",
    )
    env.pop("SECRET_KEY", None)
    done = subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=main_tree,
        env=env,
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    return done.stdout


def table_counts():
    with connection.cursor() as cursor:
        names = [
            name
            for name in connection.introspection.table_names(cursor)
            # What signing in to look at pages writes is not the demonstration's records.
            if name
            not in (
                "django_migrations",
                "django_session",
                "accounts_accountsession",
                "accounts_signinevent",
                "core_userpreference",
            )
        ]
        counts = {}
        for name in names:
            cursor.execute(f'SELECT count(*) FROM "{name}"')  # noqa: S608  table names from the catalog
            counts[name] = cursor.fetchone()[0]
        return counts


def historical_reports_schema(accessions, catalog):
    """Restore the actual pre-review, pre-reports app leaves before an archived seed."""
    migrate([("indicators", None)])
    targets = (
        ("reports", None),
        ("turnaround", "0001_initial"),
        ("results", "0002_result_database_rules"),
        ("accounts", "0004_single_sign_on"),
        ("jobs", "0001_initial"),
        accessions,
        ("catalog", catalog),
    )
    for target in targets:
        migrate([target])
    loader = MigrationExecutor(connection).loader
    earlier = set(loader.applied_migrations)
    assert set(targets[1:]) <= earlier
    assert not any(app in ("reports", "indicators") for app, _ in earlier)
    assert ("turnaround", "0002_dated_demonstration") not in earlier
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regprocedure('turnaround_date_fresh_example()')")
        assert cursor.fetchone() == (None,)
        columns = connection.introspection.get_table_description(cursor, "accessions_subject")
        assert "amended_name" not in {c.name for c in columns}
        notices = connection.introspection.get_table_description(cursor, "jobs_notice")
        assert next(c for c in notices if c.name == "recipient_id").null_ok is False
    return loader.project_state(list(earlier)).apps


def counts_after_reviews(before, historical):
    """Keep every old count. Only the new completion history is backfilled."""
    orders = historical.get_model("accessions.OrderedTest")
    added = {
        **EMPTY_METHODS,
        "results_ordercompletion": orders.objects.filter(status="complete").count(),
        "results_review": 0,
        "indicators_monthlyrevision": 0,
        "indicators_member": 0,
        "reports_reportversion": 0,
        "reports_reportedorder": 0,
        "reports_reportnoticeroute": 0,
        "reports_reportnoticepreference": 0,
        "reports_amendment": 0,
        "reports_amendmenttarget": 0,
        **EMPTY_DELIVERY_TABLES,
        "exports_target": 0,
        "exports_export": 0,
        "exports_dispatch": 0,
        "exports_handoff": 0,
        "accessions_addonrequest": 0,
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
        "reports_amendmentwithdrawal": 0,
        "referrals_laboratory": 0,
        "referrals_referral": 0,
        "referrals_resultsource": 0,
        "referrals_reviewsource": 0,
        "holds_hold": 0,
        "holds_heldorder": 0,
        "holds_lift": 0,
        "authorizations_authorization": 0,
        "authorizations_withdrawal": 0,
        "authorizations_notice": 0,
    }
    assert before.keys().isdisjoint(added)
    return {**before, **added}


def specimen_rows(columns=None):
    with connection.cursor() as cursor:
        cursor.execute("SELECT * FROM accessions_specimen ORDER BY id")
        names = [column.name for column in cursor.description]
        rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    if columns is not None:
        rows = [{key: row[key] for key in columns} for row in rows]
    return rows


@pytest.mark.django_db(transaction=True)
def test_a_demonstration_seeded_by_main_upgrades_reseeds_refuses_reverse_and_resets(
    main_tree, client, monkeypatch
):
    historical = historical_reports_schema(MAIN_LEAF, "0006_reference_interval_rules")
    assert applied()[-1] == MAIN_LEAF[1]
    seeded = run_main(main_tree, "seed_demo")
    assert "Refusing" not in seeded

    main_columns = set(specimen_rows()[0])
    assert main_columns.isdisjoint(NEW_COLUMNS)
    before_rows = specimen_rows()
    before_counts = {
        **table_counts(),
        "accessions_officialdeclaration": 0,
        "accessions_officialorder": 0,
    }
    assert before_counts.keys().isdisjoint(EMPTY_SUBMISSION_TABLES)
    assert EMPTY_RETENTION.keys().isdisjoint(before_counts)
    assert EMPTY_CUSTODY.keys().isdisjoint(before_counts)
    assert EMPTY_RECEIPT_TABLES.keys().isdisjoint(before_counts)
    assert before_counts["accessions_specimen"] >= 5
    assert before_counts["accessions_orderedtest"] > 0
    for table in ("labels_labelprint", "results_result", "external_ids_externalidentifier"):
        if table in before_counts:
            assert before_counts[table] > 0, table

    expected_counts = counts_after_reviews(before_counts, historical) | EMPTY_RECEIPT_TABLES
    for table in (
        "catalog_panel",
        "catalog_panel_species",
        "catalog_panel_tests",
        "catalog_panelrevision",
        # The call log of the critical results item and the notification records item come after
        # the reversed results migrations and are created empty too.
        "results_resultcall",
        "results_callline",
        "results_narrativesnippet",  # the pathologist's snippets, with sign-out
        "results_orderfile",  # order images
        "results_orderfilerevision",
        "results_necropsycase",  # necropsy cases
        "results_casesummary",
        "results_casedisposition",
        "results_caseapproval",
        "results_caseassignment",  # pathology assignments
        "results_preliminaryreportdeadline",
        "conditions_condition",
        "conditions_rule",
        "conditions_match",
        "conditions_notification",
    ):
        assert table not in before_counts
        expected_counts[table] = 0
    # What a refused reverse to main keeps: the later results and referrals items' empty tables
    # come down with their migrations before the accession guard refuses.
    reversed_first = {
        "results_narrativesnippet",
        "results_orderfile",
        "results_orderfilerevision",
        "results_necropsycase",
        "results_casesummary",
        "results_casedisposition",
        "results_caseapproval",
        "results_caseassignment",
        "results_preliminaryreportdeadline",
        "referrals_laboratory",
        "referrals_referral",
        "referrals_resultsource",
        "referrals_reviewsource",
    }
    refused_counts = {name: n for name, n in expected_counts.items() if name not in reversed_first}
    expected_counts |= EMPTY_SUBMISSION_TABLES | EMPTY_RETENTION | EMPTY_CUSTODY
    expected_counts |= EMPTY_BREAKPOINTS  # the catalog's breakpoints stay through the refusal
    refused_counts |= EMPTY_BREAKPOINTS

    # The upgrade: every row as it was, the new columns at their defaults.
    migrate()
    assert applied()[-11:] == [
        "0052_amended_reports",
        GROUPS,
        "0053_add_on_tests",
        MANY,
        POOLS,
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        LEAF,
    ]
    assert table_counts() == expected_counts
    after = specimen_rows()
    assert [{k: row[k] for k in main_columns} for row in after] == before_rows
    assert all(
        (row["parent_id"], row["kind"], row["made_on"], row["is_demonstration"])
        == (None, "", None, False)
        for row in after
    )

    # seed_demo on the upgraded demonstration adds nothing (its accessions exist).
    monkeypatch.setenv("DEMO_PASSWORD", DEMO_PASSWORD)
    call_command("seed_demo")
    assert table_counts() == expected_counts

    # Pages over every pre-upgrade record open.
    User = get_user_model()
    problems = {}
    for username in ("demo_technologist", "demo_client_services", "demo_supervisor"):
        user = User.objects.filter(username=username).first()
        if user is None:
            continue
        client.force_login(user)
        urls = [reverse("accessions:detail", args=[a.pk]) for a in Accession.objects.all()]
        urls += [reverse("labels:accession", args=[a.pk]) for a in Accession.objects.all()]
        urls += [reverse("accessions:specimen-detail", args=[s.pk]) for s in Specimen.objects.all()]
        urls += [reverse("results:order", args=[o.pk]) for o in OrderedTest.objects.all()]
        for url in urls:
            status = client.get(url).status_code
            if status != 200:
                problems[(username, url)] = status
    assert not problems

    # A preparation from a pre-upgrade received specimen: allowed, and unmarked like its parent
    # (ruled: the existing demonstration gets its marks at the next reset).
    serum = (
        Specimen.objects.filter(
            parent__isnull=True,
            decision__in=["accepted", "deviation"],
            accession__status="received",
        )
        .select_related("specimen_type")
        .first()
    )
    technologist = User.objects.get(username="demo_technologist")
    with transaction.atomic():
        made = add_derived_specimen(
            actor=technologist,
            parent_id=serum.pk,
            expected_revision=serum.revision,
            kind=DerivedKind.ALIQUOT,
            specimen_type=serum.specimen_type_id,
            type_shown=serum.specimen_type.name,
            made_on=laboratory_today(),
        )
        assert made.is_demonstration is False
        transaction.set_rollback(True)
    with pytest.raises(IntegrityError, match="demonstration mark"), transaction.atomic():
        Specimen.objects.filter(pk=serum.pk).update(is_demonstration=True)

    # The reverse is refused while the demonstration's rows exist. Ruled (34): empty custody
    # reverses before the accession guard refuses. All rows stay.
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate([MAIN_LEAF])
    # Ruled (F-01): the app's last migration refuses first with the app's own guard (Ruled (26):
    # the release reports item's 0050, after the panels item's 0032), so the app stays whole at
    # its leaf.
    assert applied()[-11:] == [
        "0052_amended_reports",
        GROUPS,
        "0053_add_on_tests",
        MANY,
        POOLS,
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        LEAF,
    ]
    # Only the empty submissions, retention and custody apps, the later results items' empty
    # tables and a dependent report rule (reports 0012, after the reports merge migrations) came
    # down before the accession guard refused. The amendment, receipt and pool tables follow
    # accessions 0052, 0053 and 0054, below the refusing merge, so they stay. Restore the rest
    # before reset_demo checks for pending migrations, preserving every pre-upgrade count through
    # both steps.
    assert table_counts() == refused_counts
    migrate()
    assert table_counts() == expected_counts

    # reset_demo: the release's demonstration, every specimen marked, aliquots and portion.
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    call_command("reset_demo", interactive=False)
    assert Specimen.objects.exists()
    assert not Specimen.objects.filter(is_demonstration=False).exists()
    # The release's aliquots and portion; the susceptibility example's isolate is its own.
    derived = Specimen.objects.filter(parent__isnull=False).exclude(kind="isolate")
    assert derived.count() == 3
    reset_counts = table_counts()
    call_command("seed_demo")
    assert table_counts() == reset_counts


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_0030_to_main_and_upgrades_again():
    def columns():
        with connection.cursor() as cursor:
            return {
                column.name
                for column in connection.introspection.get_table_description(
                    cursor, "accessions_specimen"
                )
            }

    try:
        migrate([MAIN_LEAF])
        assert applied()[-1] == MAIN_LEAF[1]
        assert columns().isdisjoint(NEW_COLUMNS)
    finally:
        migrate()
    assert applied()[-11:] == [
        "0052_amended_reports",
        GROUPS,
        "0053_add_on_tests",
        MANY,
        POOLS,
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        LEAF,
    ]
    assert NEW_COLUMNS <= columns()
