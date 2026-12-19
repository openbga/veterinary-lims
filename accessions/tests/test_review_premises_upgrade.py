"""Independent review of premises upgrades, reverse guards and demo commands."""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from accessions.models import Accession, AccessionCounter
from accessions.selectors import collection_premises
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import create_rejection_reason
from accounts.models import User
from catalog.models import SpecimenType
from clients.models import Client, ClientSite
from clients.services import create_site, update_site
from core import demo
from core.audit import record_event
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab

from .migration_helpers import current_subject_columns, specimen_at_specimen_schema
from .specimens import test_specimen_upgrade
from .test_check_derived_upgrade_from_main import RETENTION, RETENTION_LEAF

CLIENTS_BEFORE = ("clients", "0002_database_rules")
CLIENTS_PREMISES = ("clients", "0003_site_premises_numbers")
ACCESSIONS_BEFORE = ("accessions", "0006_ordered_test_database_rules")
ACCESSIONS_FIELD = ("accessions", "0020_accession_collection_premises")
ACCESSIONS_RULE = ("accessions", "0021_collection_premises_rules")
ACCESSIONS_DERIVED = ("accessions", "0030_derived_specimens")  # the derived specimens item
ACCESSIONS_PANEL = ("accessions", "0031_order_panel")  # the panels item
ACCESSIONS_PANEL_RULES = ("accessions", "0032_order_panel_rules")
ACCESSIONS_GROUPS = ("accessions", "0052_group_subjects")
ACCESSIONS_MANY = ("accessions", "0053_many_animals")
ACCESSIONS_POOLS = ("accessions", "0054_pool_records")
ANIMAL_GROUPS = ("animals", "0006_animal_groups")
ACCESSIONS_STATUSES = ("accessions", "0050_report_statuses")  # the release reports item
ACCESSIONS_FORMS = ("accessions", "0057_official_forms")
ACCESSIONS_DECIDED_INDEX = (
    "accessions",
    "0051_specimen_decided_at_index",
)  # Ruled (26): the supervisor dashboard item
ACCESSIONS_ADD_ON = ("accessions", "0053_add_on_tests")
REPORTS_ADD_ON = ("reports", "0005_add_on_tests")
BILLING = ("billing", "0001_price_lists_and_charges")
INVOICES = ("billing", "0002_invoices")
DELIVERIES = ("reports", "0006_report_recipients")
REFERRALS = ("referrals", "0001_referral_laboratories")
HOLDS = ("holds", "0001_result_holds")
RUN_HOLDS = ("holds", "0002_run_holds")
ACCESSIONS_AMEND = ("accessions", "0052_amended_reports")
REPORTS_INPUTS = ("reports", "0005_amendment_inputs")
REPORTS_FINDINGS = ("reports", "0006_culture_findings")
RESULTS_FINDINGS = ("results", "0008_culture_findings")
# An empty merge migration joins the culture findings item (reports 0006) to the add-ons.
REPORTS_FINDINGS_MERGE = ("reports", "0016_merge_0006_culture_findings_0015_merge")
REPORTS_NARRATIVE = ("reports", "0007_narrative")
RESULTS_NARRATIVE = ("results", "0009_narrative")
# Another joins the narrative sign-out item (reports 0007) to it.
REPORTS_NARRATIVE_MERGE = ("reports", "0017_merge_0007_narrative_0016_merge")
REPORTS_IMAGES = ("reports", "0008_order_images")
RESULTS_IMAGES = ("results", "0010_order_images")
# And another joins the order images item (reports 0008) to that.
REPORTS_IMAGES_MERGE = ("reports", "0018_merge_0008_order_images_0017_merge")
REPORTS_CASES = ("reports", "0009_necropsy_cases")
RESULTS_CASES = ("results", "0011_necropsy_cases")
# And one joins the necropsy cases item (reports 0009) to that.
REPORTS_CASES_MERGE = ("reports", "0019_merge_0009_necropsy_cases_0018_merge")
# The pathology assignments item (results 0012) builds on the necropsy cases.
PATHOLOGY_ASSIGNMENTS = ("results", "0012_pathology_assignments")
# The susceptibility item's results and reports migrations depend on the accession rules.
SUSCEPTIBILITY = {
    ("results", "0013_susceptibility"),
    ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility"),
    ("reports", "0022_susceptibility"),
    ("reports", "0023_merge_0021_group_count_corrections_0022_susceptibility"),
}
# Another joins the report recipients item (reports 0006) to the necropsy cases merge.
DELIVERIES_MERGE = ("reports", "0020_merge_0006_report_recipients_0019_merge")
# An empty merge migration with the accession guard joins 0052 and 0057.
ACCESSIONS_LEAF = ("accessions", "0058_merge_0052_amended_reports_0057_official_forms")
REPORTS_AMEND = ("reports", "0004_amended_reports")
SUBMISSIONS = ("submissions", "0001_initial")
REPORTS_NOTICES = ("reports", "0003_report_notices")
# An empty merge migration joins the two reports leaves (0003 and 0012).
REPORTS_MERGE = ("reports", "0013_merge_0003_report_notices_0012_official_forms")
# Another joins the amended reports item's 0004 to them.
REPORTS_LEAF = ("reports", "0014_merge_0004_amended_reports_0013_merge")
# Empty-but-guarded and empty merges join the add-on tests item (accessions 0053, reports 0005).
ACCESSIONS_ADD_ON_MERGE = ("accessions", "0059_merge_0053_add_on_tests_0058_merge")
# The group subjects item (accessions 0052) joins them in 0060.
ACCESSIONS_GROUPS_MERGE = ("accessions", "0060_merge_0052_group_subjects_0059_merge")
# The many animals item (accessions 0053) joins them in 0061.
ACCESSIONS_MANY_MERGE = ("accessions", "0061_merge_0053_many_animals_0060_merge")
# The pooled specimens item (accessions 0054) joins them in 0062.
ACCESSIONS_POOLS_MERGE = ("accessions", "0062_merge_0054_pool_records_0061_merge")
# The group subjects item lets the database accept a count correction (reports 0021).
REPORTS_GROUP_COUNTS = ("reports", "0021_group_count_corrections")
REPORTS_ADD_ON_MERGE = ("reports", "0015_merge_0005_add_on_tests_0014_merge")
CUSTODY = ("custody", "0001_legal_cases")  # Ruled (34): depends on accessions 0051.
# The monthly indicators' dated demonstration trigger depends on accessions 0030.
TURNAROUND_DATED = ("turnaround", "0002_dated_demonstration")
TEST_PASSWORD = "a-long-unique-passphrase-93"


def migrate(*targets):
    executor = MigrationExecutor(connection)
    return executor.migrate(targets or executor.loader.graph.leaf_nodes())


@pytest.fixture
def restore_schema():
    yield
    migrate()


@pytest.fixture
def demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", TEST_PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def run_command(command, **kwargs):
    return call_command(command, stdout=StringIO(), stderr=StringIO(), verbosity=0, **kwargs)


def rows(*models):
    return {model._meta.label: list(model.objects.order_by("pk").values()) for model in models}


def applied_migrations():
    return set(MigrationRecorder(connection).applied_migrations())


def accession_schema():
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(cursor, "accessions_accession")
        cursor.execute(
            "SELECT 1 FROM pg_trigger WHERE tgrelid = 'accessions_accession'::regclass "
            "AND tgname = 'accessions_collection_premises_rules' AND tgenabled = 'O'"
        )
        return any(column.name == "collection_premises_id" for column in columns), bool(
            cursor.fetchone()
        )


@pytest.mark.django_db(transaction=True)
def test_populated_upgrade_keeps_previous_site_receipt_specimen_and_audit_rows(
    restore_schema, demo_environment, cs, clinic, rex
):
    old = migrate(CLIENTS_BEFORE, ACCESSIONS_BEFORE).apps
    old_site = old.get_model("clients", "ClientSite")
    old_accession = old.get_model("accessions", "Accession")
    old_subject = old.get_model("accessions", "Subject")
    old_specimen = old.get_model("accessions", "Specimen")
    old_counter = old.get_model("accessions", "AccessionCounter")
    old_settings = old.get_model("accessions", "AccessionSettings")
    models = (Client, old_site, old_accession, old_subject, old_specimen, old_counter, old_settings)
    specimen_type = SpecimenType.objects.create(code="SERUM", name="Serum", coolant="cold_packs")
    now = timezone.now()
    day = timezone.localdate(now)
    number = f"QA{day.year % 100:02d}-000001"
    with transaction.atomic():
        site = old_site.objects.create(client_id=clinic.pk, name="Former barn", kind="premises")
        old_counter.objects.create(key=str(day.year), last=1)
        old_settings.objects.create(pk=1, number_prefix="QA")
        receipt = old_accession.objects.create(
            number=number,
            year=day.year,
            sequence=1,
            submitter_id=clinic.pk,
            submitter_site_id=site.pk,
            bill_to_id=clinic.pk,
            collected_on=day,
            received_at=now,
            received_by_id=cs.pk,
            created_by_id=cs.pk,
            route="courier",
            client_reference="OLD-CASE",
        )
        subject = old_subject.objects.create(
            accession=receipt,
            sequence=1,
            animal_id=rex.pk,
            species_id=rex.species_id,
            breed_id=rex.breed_id,
            sex=rex.sex,
            birth_date=rex.birth_date,
        )
        specimen = old_specimen.objects.create(
            accession=receipt,
            subject=subject,
            code=f"{number}-1",
            sequence=1,
            specimen_type_id=specimen_type.pk,
            containers=2,
            coolant_state="cold",
            created_by_id=cs.pk,
        )
        record_event(actor=cs, action="site.created", obj=site, after={"name": site.name})
        record_event(actor=cs, action="accession.received", obj=receipt, after={"number": number})
        record_event(actor=cs, action="specimen.added", obj=specimen, after={"code": specimen.code})
    before = rows(*models, AuditEvent)
    with pytest.raises(CommandError, match="migrations the database lacks"):
        run_command("reset_demo", interactive=False)
    assert rows(*models, AuditEvent) == before

    migrate()
    assert {CLIENTS_PREMISES, ACCESSIONS_FIELD, ACCESSIONS_RULE} <= applied_migrations()
    assert accession_schema() == (True, True)
    assert rows(*models, AuditEvent) == before
    assert ClientSite.objects.values_list(
        "premises_number", "location_identifier", "premises_demo"
    ).get(pk=site.pk) == ("", "", False)
    current = Accession.objects.get(pk=receipt.pk)
    assert current.submitter_site_id == site.pk
    assert current.collection_premises_id is None
    assert collection_premises(current) is None
    assert Specimen.objects.get(pk=specimen.pk).subject_id == subject.pk


@pytest.mark.django_db(transaction=True)
def test_previous_release_can_still_create_a_site_during_overlapping_deploy(restore_schema, clinic):
    old = migrate(CLIENTS_BEFORE, ACCESSIONS_BEFORE).apps
    old_site = old.get_model("clients", "ClientSite")
    migrate()

    site = old_site.objects.create(client_id=clinic.pk, name="New office", kind="office")

    current = ClientSite.objects.get(pk=site.pk)
    assert current.name == "New office"
    assert (current.premises_number, current.location_identifier, current.premises_demo) == (
        "",
        "",
        False,
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("phase", "target", "kept"),
    [
        (ACCESSIONS_FIELD, ACCESSIONS_BEFORE, "catalog row"),
        (ACCESSIONS_FIELD, ACCESSIONS_BEFORE, "event only"),
        (ACCESSIONS_RULE, ACCESSIONS_FIELD, "catalog row"),
        (ACCESSIONS_RULE, ACCESSIONS_FIELD, "event only"),
    ],
)
def test_each_accession_guard_protects_records_and_history_in_its_own_phase(
    restore_schema, cs, phase, target, kept
):
    migrate(phase)
    if kept == "catalog row":
        RejectionReason.objects.create(code="SYNTH", label="Synthetic rejection reason")
    else:
        with transaction.atomic():
            record_event(
                actor=cs,
                action="specimen.added",
                obj=Specimen(pk=101),
                after={"code": "QA26-000001-1"},
            )
    assert not Accession.objects.exists() and not AccessionCounter.objects.exists()
    before = applied_migrations(), rows(RejectionReason, AuditEvent), accession_schema()
    with pytest.raises(
        DatabaseError, match=r"Accession records or their history.*manage\.py migrate"
    ):
        migrate(target)
    assert (applied_migrations(), rows(RejectionReason, AuditEvent), accession_schema()) == before


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept_in", ["site", "history"])
def test_site_guard_keeps_site_numbers_and_history_after_the_accession_fields_are_gone(
    restore_schema, cs, clinic, kept_in
):
    # Exercise the site guard after the site-dependent notices, accession fields and group
    # tables are gone. Its refusal must preserve every migration and every recorded row.
    migrate(
        ACCESSIONS_BEFORE,
        ("reports", "0002_report_rules"),
        ("animals", "0005_species_and_breed_keep_their_ids"),
    )
    if kept_in == "site":
        ClientSite.objects.create(
            client=clinic, name="Synthetic barn", kind="premises", location_identifier="ZZ1001"
        )
        assert not AuditEvent.objects.exists()
    else:
        site = create_site(
            actor=cs,
            client_id=clinic.pk,
            name="Synthetic barn",
            kind="premises",
            location_identifier="ZZ1001",
        )
        update_site(
            actor=cs,
            site_id=site.pk,
            expected_revision=site.revision,
            location_identifier="",
            reason="Identifier retired",
        )
        assert ClientSite.objects.get(pk=site.pk).location_identifier == ""
    before = applied_migrations(), rows(ClientSite, AuditEvent)
    with pytest.raises(DatabaseError, match=r"Premises numbers.*manage\.py migrate"):
        migrate(CLIENTS_BEFORE)
    assert (applied_migrations(), rows(ClientSite, AuditEvent)) == before


@pytest.mark.django_db(transaction=True)
def test_client_guard_refusal_from_tip_can_restore_the_already_unapplied_accession_migrations(
    restore_schema, cs, clinic
):
    create_site(
        actor=cs,
        client_id=clinic.pk,
        name="Synthetic barn",
        kind="premises",
        location_identifier="ZZ1001",
    )
    before = applied_migrations()
    stored_sites = rows(ClientSite, AuditEvent)
    with pytest.raises(DatabaseError, match=r"Premises numbers.*manage\.py migrate"):
        migrate(CLIENTS_BEFORE)
    assert applied_migrations() == before - SUSCEPTIBILITY - {
        ACCESSIONS_POOLS,
        ACCESSIONS_POOLS_MERGE,
        ACCESSIONS_MANY,
        ACCESSIONS_MANY_MERGE,
        DELIVERIES_MERGE,
        REPORTS_CASES_MERGE,
        REPORTS_CASES,
        RESULTS_CASES,
        PATHOLOGY_ASSIGNMENTS,
        REPORTS_IMAGES_MERGE,
        REPORTS_IMAGES,
        RESULTS_IMAGES,
        REPORTS_NARRATIVE_MERGE,
        REPORTS_NARRATIVE,
        RESULTS_NARRATIVE,
        REPORTS_FINDINGS_MERGE,
        REPORTS_FINDINGS,
        RESULTS_FINDINGS,
        REPORTS_INPUTS,
        ACCESSIONS_ADD_ON_MERGE,
        REPORTS_ADD_ON_MERGE,
        BILLING,
        INVOICES,
        REFERRALS,
        REPORTS_GROUP_COUNTS,
        HOLDS,
        RUN_HOLDS,
        DELIVERIES,
        REPORTS_ADD_ON,
        ACCESSIONS_ADD_ON,
        REPORTS_LEAF,
        REPORTS_AMEND,
        REPORTS_MERGE,
        ("reports", "0012_official_forms"),
        ACCESSIONS_LEAF,
        ACCESSIONS_AMEND,
        ACCESSIONS_FORMS,
        SUBMISSIONS,
        REPORTS_NOTICES,
        RETENTION_LEAF,
        RETENTION,
        CUSTODY,
        TURNAROUND_DATED,
        ACCESSIONS_GROUPS_MERGE,
        ACCESSIONS_GROUPS,
        ANIMAL_GROUPS,
        ACCESSIONS_DECIDED_INDEX,
        ACCESSIONS_STATUSES,
        ACCESSIONS_PANEL_RULES,
        ACCESSIONS_PANEL,
        ACCESSIONS_DERIVED,
        ACCESSIONS_RULE,
        ACCESSIONS_FIELD,
    }
    assert CLIENTS_PREMISES in applied_migrations()
    assert accession_schema() == (False, False)
    assert rows(ClientSite, AuditEvent) == stored_sites

    migrate()
    assert applied_migrations() == before
    assert accession_schema() == (True, True)
    assert rows(ClientSite, AuditEvent) == stored_sites


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("committed", ["specimen", "rejection reason"])
def test_predecessor_threaded_refusal_still_reaches_the_specimen_guard(
    restore_schema, monkeypatch, cs, rex, make_user, committed
):
    """Run the changed predecessor test and identify the migration that actually refuses."""
    refusals = []
    unapply = MigrationExecutor.unapply_migration

    def trace_refusal(executor, state, migration, *args, **kwargs):
        try:
            return unapply(executor, state, migration, *args, **kwargs)
        except DatabaseError:
            refusals.append((migration.app_label, migration.name))
            raise

    monkeypatch.setattr(MigrationExecutor, "unapply_migration", trace_refusal)
    if committed == "specimen":
        # Ruled (V07): create the accession after unapplying 0021 and 0020.
        def prepare_writer():
            subject = test_specimen_upgrade.subject_at_specimen_schema(cs, rex)
            serum = SpecimenType.objects.create(code="SERUM", name="Serum", coolant="cold_packs")

            def writer():
                # Written with 0004's columns: today's service writes the derived item's too.
                return specimen_at_specimen_schema(cs, subject, serum)

            return writer

        test_specimen_upgrade.test_a_specimen_committed_while_the_guard_waits_refuses_the_reverse(
            restore_schema, prepare_writer
        )
    else:
        supervisor = make_user("review_supervisor", "supervisor")

        def writer():
            return create_rejection_reason(
                actor=supervisor, code="SYNTH", label="Synthetic rejection reason"
            )

        test_specimen_upgrade.test_a_reason_committed_while_the_guard_waits_refuses_the_reverse(
            restore_schema, writer
        )

    assert refusals == [test_specimen_upgrade.SPECIMEN_RULE]


@pytest.mark.django_db(transaction=True)
def test_empty_database_reverses_both_apps_and_reinstates_the_schema(restore_schema):
    start = applied_migrations()
    migrate(ACCESSIONS_FIELD)
    assert accession_schema() == (True, False)
    assert start - applied_migrations() == SUSCEPTIBILITY | {
        ACCESSIONS_POOLS,
        ACCESSIONS_POOLS_MERGE,
        ACCESSIONS_MANY,
        ACCESSIONS_MANY_MERGE,
        BILLING,
        INVOICES,
        DELIVERIES_MERGE,
        REPORTS_CASES_MERGE,
        REPORTS_CASES,
        RESULTS_CASES,
        PATHOLOGY_ASSIGNMENTS,
        REPORTS_IMAGES_MERGE,
        REPORTS_IMAGES,
        RESULTS_IMAGES,
        REPORTS_NARRATIVE_MERGE,
        REPORTS_NARRATIVE,
        RESULTS_NARRATIVE,
        REPORTS_FINDINGS_MERGE,
        REPORTS_FINDINGS,
        RESULTS_FINDINGS,
        REPORTS_INPUTS,
        ACCESSIONS_ADD_ON_MERGE,
        REPORTS_ADD_ON_MERGE,
        REFERRALS,
        REPORTS_GROUP_COUNTS,
        HOLDS,
        RUN_HOLDS,
        DELIVERIES,
        REPORTS_ADD_ON,
        ACCESSIONS_ADD_ON,
        REPORTS_LEAF,
        REPORTS_AMEND,
        REPORTS_MERGE,
        ("reports", "0012_official_forms"),
        ACCESSIONS_LEAF,
        ACCESSIONS_AMEND,
        ACCESSIONS_FORMS,
        SUBMISSIONS,
        RETENTION_LEAF,
        RETENTION,
        CUSTODY,
        TURNAROUND_DATED,
        ACCESSIONS_GROUPS_MERGE,
        ACCESSIONS_GROUPS,
        ACCESSIONS_DECIDED_INDEX,
        ACCESSIONS_STATUSES,
        ACCESSIONS_PANEL_RULES,
        ACCESSIONS_PANEL,
        ACCESSIONS_DERIVED,
        ACCESSIONS_RULE,
    }
    migrate(ACCESSIONS_BEFORE, CLIENTS_BEFORE)
    assert accession_schema() == (False, False)
    assert start - applied_migrations() == SUSCEPTIBILITY | {
        ACCESSIONS_POOLS,
        ACCESSIONS_POOLS_MERGE,
        ACCESSIONS_MANY,
        ACCESSIONS_MANY_MERGE,
        BILLING,
        INVOICES,
        DELIVERIES_MERGE,
        REPORTS_CASES_MERGE,
        REPORTS_CASES,
        RESULTS_CASES,
        PATHOLOGY_ASSIGNMENTS,
        REPORTS_IMAGES_MERGE,
        REPORTS_IMAGES,
        RESULTS_IMAGES,
        REPORTS_NARRATIVE_MERGE,
        REPORTS_NARRATIVE,
        RESULTS_NARRATIVE,
        REPORTS_FINDINGS_MERGE,
        REPORTS_FINDINGS,
        RESULTS_FINDINGS,
        REPORTS_INPUTS,
        ACCESSIONS_ADD_ON_MERGE,
        REPORTS_ADD_ON_MERGE,
        REFERRALS,
        REPORTS_GROUP_COUNTS,
        HOLDS,
        RUN_HOLDS,
        DELIVERIES,
        REPORTS_ADD_ON,
        ACCESSIONS_ADD_ON,
        REPORTS_LEAF,
        REPORTS_AMEND,
        REPORTS_MERGE,
        ("reports", "0012_official_forms"),
        ACCESSIONS_LEAF,
        ACCESSIONS_AMEND,
        ACCESSIONS_FORMS,
        SUBMISSIONS,
        RETENTION_LEAF,
        RETENTION,
        CUSTODY,
        TURNAROUND_DATED,
        ACCESSIONS_GROUPS_MERGE,
        ACCESSIONS_GROUPS,
        ACCESSIONS_DECIDED_INDEX,
        ACCESSIONS_STATUSES,
        ACCESSIONS_PANEL_RULES,
        ACCESSIONS_PANEL,
        ACCESSIONS_DERIVED,
        ACCESSIONS_RULE,
        ACCESSIONS_FIELD,
        CLIENTS_PREMISES,
        REPORTS_NOTICES,
        ANIMAL_GROUPS,
    }
    migrate()
    assert accession_schema() == (True, True)
    assert applied_migrations() == start


def seeded_premises():
    return list(
        Accession.objects.filter(collection_premises__isnull=False)
        .order_by("client_reference")
        .values_list(
            "client_reference",
            "owner__account_number",
            "collection_premises__client__account_number",
            "collection_premises__code",
            "collection_premises__premises_number",
            "collection_premises__location_identifier",
            "collection_premises__premises_demo",
        )
    )


@pytest.mark.django_db
def test_seed_is_idempotent_and_reset_restores_the_demonstration_premises(demo_environment):
    run_command("seed_demo")
    assert demo.is_sealed(Lab.objects.get())
    expected = [
        ("AMB-2207", "EXDAIRY", "EXDAIRY", "NORTH", "ZZ0001A", "ZZ1001", True),
        ("GR-DEMO-17", None, "EXDAIRY", "NORTH", "ZZ0001A", "ZZ1001", True),
        ("SURV-26-031", "EXDAIRY", "EXDAIRY", "SOUTH", "ZZ00028", "", True),
    ]
    assert seeded_premises() == expected
    admin = User.objects.get(username="demo_admin")
    north = ClientSite.objects.get(client__account_number="EXDAIRY", code="NORTH")
    update_site(
        actor=admin,
        site_id=north.pk,
        expected_revision=north.revision,
        location_identifier="ZZ123456",
        reason="Visitor updated the demonstration site",
    )
    # Ruled (P06): the PIN the seed wrote is still stored, so the site keeps its mark; the LID a
    # person changed loses its own.
    edited = ClientSite.objects.get(pk=north.pk)
    assert edited.premises_demo and edited.premises_number_demo
    assert not edited.location_identifier_demo
    before = rows(ClientSite, Accession, AuditEvent)

    run_command("seed_demo")
    assert rows(ClientSite, Accession, AuditEvent) == before
    run_command("reset_demo", interactive=False)
    assert demo.is_sealed(Lab.objects.get())
    assert seeded_premises() == expected
    assert not AuditEvent.objects.filter(reason="Visitor updated the demonstration site").exists()


@pytest.mark.django_db
def test_setup_lab_creates_no_demonstration_data_and_cannot_be_reset(demo_environment, monkeypatch):
    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", TEST_PASSWORD)
    run_command(
        "setup_lab",
        lab_name=DEMO_LAB_NAME,
        admin_username="review_keeper",
        admin_email="keeper@example.invalid",
    )
    assert not demo.is_sealed(Lab.objects.get())
    assert not ClientSite.objects.exists() and not Accession.objects.exists()
    assert not Specimen.objects.exists()
    before = rows(Lab, User, Client, ClientSite, Accession, AuditEvent)

    run_command("setup_lab")
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        run_command("reset_demo", interactive=False)
    assert rows(Lab, User, Client, ClientSite, Accession, AuditEvent) == before


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("key", ["location_identifier", "premises_demo"])
def test_site_guard_accounts_for_each_new_history_key(restore_schema, cs, clinic, key):
    migrate(ACCESSIONS_BEFORE)
    site = ClientSite.objects.create(client=clinic, kind="premises", name="Synthetic old barn")
    old_value = "ZZ9876" if key == "location_identifier" else True
    with transaction.atomic():
        record_event(
            actor=cs,
            action="site.updated",
            obj=site,
            before={key: old_value},
            after={key: "" if key == "location_identifier" else False},
            reason="Retired identifier",
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate(CLIENTS_BEFORE)


@pytest.mark.django_db(transaction=True)
def test_rule_installation_accounts_for_rows_committed_after_0020(
    restore_schema, receive, rex, other
):
    migrate(ACCESSIONS_FIELD)
    with current_subject_columns():
        record = receive(animals=[rex])
    elsewhere = ClientSite.objects.create(
        client=other, name="Synthetic other yard", kind="premises"
    )
    # 0020 exposes a real FK. A writer at this schema can link an existing but unrelated site.
    Accession.objects.filter(pk=record.pk).update(collection_premises=elsewhere)
    try:
        migrate(ACCESSIONS_RULE)
    except DatabaseError as refusal:
        assert ACCESSIONS_RULE not in applied_migrations()
        # Ruled (P14): 0021 stops and names the accession; the test then corrects the link it
        # planted, so that its fixture can bring the schema to the tip again.
        assert record.number in str(refusal) and "manage.py migrate" in str(refusal)
        Accession.objects.filter(pk=record.pk).update(collection_premises=None)
        return
    record.refresh_from_db()
    assert record.collection_premises_id is None or record.collection_premises.client_id in {
        record.submitter_id,
        record.owner_id,
    }, "0021 reported success with an existing cross-organization premises link"
