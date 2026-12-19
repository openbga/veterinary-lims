"""Accession deployment, demonstration maintenance, and release configuration."""

from datetime import datetime, time
from hashlib import sha256
from pathlib import Path

import pytest
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import receive_accession, update_numbering
from accounts.grant_ends import later_today
from accounts.models import User
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from clients.models import Client, ClientContact, ClientSite, PortalAccess
from core import demo, security_settings, seeding
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab

from .test_check_derived_upgrade_from_main import EMPTY_RETENTION, table_counts

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")

ACCESSION_MODELS = (Accession, Subject, AccessionCounter, AccessionSettings)


def stored_rows(*models):
    """Each model's rows, read through the columns its table has at the schema the test stands
    at: a column a later migration adds (accessions 0020's collection premises) is not there on
    the way down, and is not this test's."""

    def present(model):
        with connection.cursor() as cursor:
            columns = connection.introspection.get_table_description(cursor, model._meta.db_table)
        names = {column.name for column in columns}
        return [field.attname for field in model._meta.concrete_fields if field.column in names]

    return {
        model._meta.label: list(model.objects.order_by("pk").values(*present(model)))
        for model in models
    }


@pytest.fixture
def demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture
def demo_clock(monkeypatch):
    def at(hour):
        day = later_today()
        moment = timezone.make_aware(datetime.combine(day, time(hour)))
        monkeypatch.setattr(timezone, "now", lambda: moment)
        return moment

    return at


def reset_demo():
    call_command("reset_demo", interactive=False, verbosity=0)


@pytest.mark.django_db(transaction=True)
def test_populated_demo_upgrade_preserves_old_records_until_its_next_reset(
    demo_environment, demo_clock, monkeypatch
):
    demo_clock(12)
    # Exercise the seed in the receipt release, before turnaround configuration and results
    # existed (rule 26).
    monkeypatch.setattr(
        seeding,
        "SEED_APPS",
        # Ruled (26): nor released reports, which came after results, and their later export
        # outbox.
        tuple(
            app
            for app in seeding.SEED_APPS
            if app not in ("turnaround", "results", "reports", "submissions", "exports")
        ),
    )
    original_models = (
        Lab,
        User,
        Client,
        ClientSite,
        ClientContact,
        PortalAccess,
        Animal,
        AnimalIdentifier,
        AnimalNumberCounter,
        AuditEvent,
    )
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate([("accessions", None)])
        tables_before = set(connection.introspection.table_names())
        accession_tables = {model._meta.db_table for model in ACCESSION_MODELS}
        accession_tables |= {"accessions_bulkreceipt", "accessions_bulkrow"}
        accession_tables |= {"accessions_pool", "accessions_poolmember", "accessions_poolrevision"}
        assert accession_tables.isdisjoint(tables_before)

        with monkeypatch.context() as previous_release:
            # The release before accessions (catalog reached main first).
            # External identifiers and labels both came after accessions.
            previous_release.setattr(
                seeding,
                "SEED_APPS",
                tuple(
                    app
                    for app in seeding.SEED_APPS
                    if app not in ("accessions", "external_ids", "labels")
                ),
            )
            call_command("seed_demo", verbosity=0)
        before = stored_rows(*original_models)
        assert all(before.values())
        assert demo.is_sealed(Lab.objects.get())

        with pytest.raises(CommandError, match="migrations the database lacks"):
            reset_demo()
        assert stored_rows(*original_models) == before

        call_command("migrate", interactive=False, verbosity=0)
        specimen_tables = {"accessions_specimen", "accessions_rejectionreason"}  # specimens item
        specimen_tables |= {"accessions_officialdeclaration", "accessions_officialorder"}
        specimen_tables.add("accessions_orderedtest")  # the order tests item
        external_tables = {  # external identifiers item
            "external_ids_externalsystem",
            "external_ids_externalidentifier",
        }
        label_tables = {  # the specimen labels item, built on accessions
            "labels_labelsettings",
            "labels_labelprint",
            "labels_printedspecimen",
        }
        specimen_tables |= {"results_result", "results_resultrevision", "results_ordercomment"}
        # The independent review item's results tables.
        specimen_tables |= {"results_review", "results_ordercompletion"}
        specimen_tables |= {"results_resultcall", "results_callline"}
        specimen_tables.add("results_narrativesnippet")  # the narrative sign-out item
        specimen_tables |= {"results_orderfile", "results_orderfilerevision"}  # order images
        specimen_tables |= {  # necropsy cases
            "results_necropsycase",
            "results_casesummary",
            "results_casedisposition",
            "results_caseapproval",
        }
        # The pathology assignments item.
        specimen_tables |= {"results_caseassignment", "results_preliminaryreportdeadline"}
        # Keep the exact inventory, including later records built on orders and reports.
        accession_tables.add("accessions_addonrequest")
        report_tables = {
            "reports_reportversion",
            "reports_reportedorder",
            "reports_reportnoticepreference",
            "reports_reportnoticeroute",
            "reports_amendment",
            "reports_amendmenttarget",
            "reports_amendmentwithdrawal",
            "reports_recipientrevocation",
            "reports_reportdelivery",
            "reports_reportdispatch",
            "reports_reportrecipient",
        }
        referral_tables = {
            "referrals_laboratory",
            "referrals_referral",
            "referrals_resultsource",
            "referrals_reviewsource",
        }
        # The notification records item depends on independent review.
        specimen_tables |= {
            "conditions_condition",
            "conditions_rule",
            "conditions_match",
            "conditions_notification",
        }
        # The submission requests item.
        specimen_tables |= {
            "submissions_submission",
            "submissions_receipt",
            "submissions_requestcounter",
        }
        # The specimen retention item, empty after the upgrade.
        specimen_tables |= EMPTY_RETENTION.keys()
        assert EMPTY_RETENTION.items() <= table_counts().items()
        # Ruled (34): legal cases and signed transfers depend on accessions.
        specimen_tables |= {"custody_legalcase", "custody_custodyevent"}
        billing_tables = {
            "billing_assignedprice",
            "billing_charge",
            "billing_chargeorder",
            "billing_invoice",
            "billing_invoiceline",
            "billing_payerchange",
            "billing_price",
            "billing_pricelist",
            "billing_readiness",
            "billing_reversal",
        }
        export_tables = {
            "exports_target",
            "exports_export",
            "exports_dispatch",
            "exports_handoff",
        }
        added = set(connection.introspection.table_names()) - tables_before
        turnaround_tables = {
            "turnaround_completion",
            "turnaround_holiday",
            "turnaround_target",
            "turnaround_workingweek",
        }
        assert added == (
            accession_tables
            | specimen_tables
            | external_tables
            | label_tables
            | turnaround_tables
            | report_tables
            | referral_tables
            | billing_tables
            | {"holds_hold", "holds_heldorder", "holds_lift"}
            | export_tables
            | {"runs_run", "runs_position", "runs_runcounter"}  # the runs item
            # The run controls and acceptance item.
            | {"runs_controlmaterial", "runs_controlrange", "runs_controlreading"}
            # The result file import item.
            | {
                "imports_mapping",
                "imports_mappingline",
                "imports_resultfile",
                "imports_resultfileblob",
                "imports_importedvalue",
            }
        )
        assert stored_rows(*original_models) == before
        assert all(not model.objects.exists() for model in ACCESSION_MODELS)

        call_command("seed_demo", verbosity=0)
        assert stored_rows(*original_models) == before
        assert not Accession.objects.exists()

        reset_demo()
        assert Accession.objects.count() == 6
        assert demo.is_sealed(Lab.objects.get())
    finally:
        MigrationExecutor(connection).migrate(latest)


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db
def test_fresh_seed_and_repeat_and_reset_of_a_used_demo(demo_environment, demo_clock):
    now = demo_clock(12)
    assert demo.nonempty_tables() == []
    call_command("seed_demo", verbosity=0)
    assert demo.is_sealed(Lab.objects.get())

    expected_numbers = list(Accession.objects.order_by("number").values_list("number", flat=True))
    assert len(expected_numbers) == 6
    assert Subject.objects.count() == 7
    expected_counters = list(AccessionCounter.objects.order_by("key").values_list("key", "last"))
    state = stored_rows(*ACCESSION_MODELS, AuditEvent)
    call_command("seed_demo", verbosity=0)
    assert stored_rows(*ACCESSION_MODELS, AuditEvent) == state

    admin = User.objects.get(username="demo_admin")
    update_numbering(actor=admin, expected_revision=1, number_prefix="TMP", reason="Visitor test")
    animal = Animal.objects.get(name="Biscuit")
    extra = receive_accession(
        actor=admin,
        submitter_id=animal.client_id,
        animals=[animal],
        client_reference="VISITOR",
        collected_on=now.date(),
        route="courier",
    )
    assert extra.number.startswith("TMP")

    reset_demo()
    assert list(Accession.objects.order_by("number").values_list("number", flat=True)) == (
        expected_numbers
    )
    assert Subject.objects.count() == 7
    # L01: the settings row always exists once anything is numbered; the visitor's prefix is gone.
    assert list(AccessionSettings.objects.values_list("number_prefix", flat=True)) == [""]
    assert not AuditEvent.objects.filter(reason="Visitor test").exists()
    assert list(AccessionCounter.objects.order_by("key").values_list("key", "last")) == (
        expected_counters
    )


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db
@pytest.mark.parametrize("command", ["seed_demo", "reset_demo"])
def test_demo_can_seed_accessions_in_the_early_morning(command, demo_environment, demo_clock):
    now = demo_clock(4)
    if command == "reset_demo":
        reset_demo()
    else:
        call_command("seed_demo", verbosity=0)
    assert Accession.objects.count() == 6
    assert not Accession.objects.filter(received_at__gt=now).exists()
    assert demo.is_sealed(Lab.objects.get())


@pytest.mark.django_db
def test_setup_lab_starts_without_a_prefix_and_never_makes_a_lab_resettable(
    demo_environment, monkeypatch
):
    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", "a-long-unique-passphrase-93")
    call_command(
        "setup_lab",
        lab_name=DEMO_LAB_NAME,
        admin_username="fixture_admin",
        admin_email="keeper@example.invalid",
        verbosity=0,
    )
    lab = Lab.objects.get()
    assert not demo.is_sealed(lab)
    assert all(not model.objects.exists() for model in ACCESSION_MODELS)

    admin = User.objects.get(username="fixture_admin")
    update_numbering(actor=admin, expected_revision=1, number_prefix="LAB", reason="Lab policy")
    before = stored_rows(Lab, User, AccessionSettings, AuditEvent)
    call_command("setup_lab", verbosity=0)
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        reset_demo()
    assert stored_rows(Lab, User, AccessionSettings, AuditEvent) == before


@pytest.mark.django_db
def test_reset_refuses_a_database_with_only_accession_numbering(demo_environment):
    AccessionSettings.objects.create(pk=1, number_prefix="LAB")
    with pytest.raises(CommandError, match="not empty.*accessions_accessionsettings"):
        reset_demo()
    assert AccessionSettings.objects.get().number_prefix == "LAB"
    assert not Lab.objects.exists()


def test_accession_registration_is_in_the_pinned_release_settings():
    assert apps.is_installed("accessions")
    source = (Path(settings.BASE_DIR) / "config/settings.py").read_bytes()
    assert sha256(source).hexdigest() == security_settings.RELEASE_SETTINGS_SHA256
    assert security_settings.changed_settings(*security_settings.FILES) == []

    without_accessions = source.replace(b'    "accessions",\n', b"", 1)
    assert without_accessions != source
    with override_settings(SETTINGS_SHA256=sha256(without_accessions).hexdigest()):
        assert security_settings.changed_settings(*security_settings.FILES) == [
            "config/settings.py"
        ]
