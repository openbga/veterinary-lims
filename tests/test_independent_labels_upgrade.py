"""Independent tests of the label deployment and demonstration commands."""

from decimal import Decimal
from hashlib import sha256
from io import StringIO
from pathlib import Path

import pytest
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.db.migrations.recorder import MigrationRecorder
from django.test import modify_settings  # Ruled (26): the old seed runs without billing.

from accessions.models import Accession, Status
from accessions.specimen_models import Decision, Specimen
from accounts.models import User
from core import demo, security_settings, seeding
from core.audit import record_event
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen
from labels.services import label_settings, print_claim, print_labels, update_label_size
from labels.tests.conftest import label_size_row  # noqa: F401  Ruled (revision 0): the row labels.0001 makes

FIRST = "0001_label_size_and_prints"
SECOND = "0002_label_database_rules"
LABEL_MODELS = (LabelSettings, LabelPrint, PrintedSpecimen)
LABEL_TABLES = {model._meta.db_table for model in LABEL_MODELS}
LABEL_TRIGGER_NAMES = {
    "labels_labelprint_rules",
    "labels_printedspecimen_rules",
    "labels_labelsettings_is_kept",
}
REFUSED = "Label records or their history exist.*manage.py migrate"


@pytest.fixture
def demo_env(monkeypatch, settings, tmp_path):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    settings.MEDIA_ROOT = str(tmp_path)


def migrate(*args):
    call_command("migrate", *args, interactive=False, verbosity=0)


def reset_demo():
    call_command("reset_demo", interactive=False, verbosity=0)


def seed_demo():
    out = StringIO()
    call_command("seed_demo", verbosity=1, stdout=out)
    return out.getvalue()


def snapshots(*models):
    return tuple(list(model.objects.order_by("pk").values()) for model in models)


def migrations():
    return set(MigrationRecorder(connection).applied_migrations())


def tables():
    return set(connection.introspection.table_names())


def label_triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = ANY(%s)",
            [sorted(LABEL_TABLES)],
        )
        return {row[0] for row in cursor.fetchall()}


def print_for_existing_specimen():
    specimen = (
        Specimen.objects.exclude(decision=Decision.REJECTED)
        .exclude(accession__status=Status.CANCELLED)
        .select_related("accession")
        .order_by("pk")
        .first()
    )
    assert specimen is not None
    actor = User.objects.get(username="demo_client_services")
    row, document = print_labels(
        actor=actor,
        accession_id=specimen.accession_id,
        specimens=[specimen.pk],
        copies=2,
        shown=print_claim(specimen.accession, [specimen], label_settings()),
    )
    assert document.startswith(b"%PDF-")
    item = row.items.get()
    assert (item.specimen_id, item.code) == (specimen.pk, specimen.code)
    event = AuditEvent.objects.get(action="labels.printed", object_id=str(row.pk))
    assert (event.actor_id, event.after["specimens"], event.after["labels"]) == (
        actor.pk,
        [specimen.code],
        2,
    )


@pytest.mark.django_db(transaction=True)
def test_upgrade_preserves_populated_previous_release_through_both_label_migrations(
    demo_env, monkeypatch
):
    current_migrations = migrations()
    migrate("labels", "zero")
    before_tables = tables()
    before_migrations = migrations()
    assert current_migrations - before_migrations == {("labels", FIRST), ("labels", SECOND)}
    assert LABEL_TABLES.isdisjoint(before_tables)
    with monkeypatch.context() as previous:
        # The only change to the old seed sequence was registering labels at the end.
        previous.setattr(seeding, "SEED_APPS", tuple(a for a in seeding.SEED_APPS if a != "labels"))
        seed_demo()

    old_models = (Lab, User, Accession, Specimen, AuditEvent)
    old_rows = snapshots(*old_models)
    assert all(old_rows)
    assert demo.is_sealed(Lab.objects.get())
    with pytest.raises(CommandError, match="migrations the database lacks"):
        reset_demo()
    assert snapshots(*old_models) == old_rows

    migrate("labels", FIRST)
    assert tables() - before_tables == LABEL_TABLES
    assert migrations() - before_migrations == {("labels", FIRST)}
    assert label_triggers() == set()
    assert snapshots(*old_models) == old_rows

    migrate()
    assert migrations() == current_migrations
    assert label_triggers() == LABEL_TRIGGER_NAMES
    assert snapshots(*old_models) == old_rows
    # Ruled (revision 0): the label size row labels.0001 makes is no label record
    assert not any(snapshots(LabelPrint, PrintedSpecimen))
    assert LabelSettings.objects.get().revision == 1
    assert demo.is_sealed(Lab.objects.get())

    # seed_demo is additive. Merely running it on an existing demonstration does not
    # retroactively record that someone printed labels for its old specimens.
    seed_demo()
    seed_demo()
    assert snapshots(*old_models) == old_rows
    # Ruled (revision 0): the label size row labels.0001 makes is no label record
    assert not any(snapshots(LabelPrint, PrintedSpecimen))
    assert LabelSettings.objects.get().revision == 1
    print_for_existing_specimen()
    assert (LabelPrint.objects.count(), PrintedSpecimen.objects.count()) == (1, 1)


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db(transaction=True)
def test_parent_rollback_keeps_records_with_and_without_print_history(demo_env, monkeypatch):
    # Ruled (26): isolate the labels and accessions guards from other apps on this parent.
    migrate("submissions", "zero")
    migrate("custody", "zero")  # Ruled (34): custody also depends on accessions.
    migrate("runs", "zero")  # Ruled (26): the runs item also depends on accessions.
    migrate("results", "zero")
    migrate("turnaround", "zero")
    migrate("external_ids", "zero")
    with monkeypatch.context() as old_seed, modify_settings(INSTALLED_APPS={"remove": "billing"}):
        old_seed.setattr(
            seeding,
            "SEED_APPS",
            tuple(
                a
                for a in seeding.SEED_APPS
                if a not in ("external_ids", "turnaround", "results", "submissions")
            ),
        )
        old_seed.setattr("labels.seed.seed_records", lambda ctx: None)
        seed_demo()
    populated = (Accession, Specimen, AuditEvent)
    old_rows = snapshots(*populated)
    current_migrations = migrations()

    # Labels is empty, so its two migrations are reversed before accessions refuses.
    with pytest.raises(DatabaseError, match="Accession records or their history exist"):
        migrate("accessions", "0003")
    assert current_migrations - migrations() == {("labels", FIRST), ("labels", SECOND)}
    assert LABEL_TABLES.isdisjoint(tables())
    assert snapshots(*populated) == old_rows
    migrate("labels", SECOND)  # Ruled (26): restore the schema captured before the rollback.
    assert label_triggers() == LABEL_TRIGGER_NAMES

    print_for_existing_specimen()
    with connection.cursor() as cursor:
        for model in (LabelPrint, PrintedSpecimen):
            constraints = connection.introspection.get_constraints(cursor, model._meta.db_table)
            targets = {
                value["foreign_key"][0] for value in constraints.values() if value["foreign_key"]
            }
            assert targets.isdisjoint({Accession._meta.db_table, Specimen._meta.db_table})

    state = snapshots(*populated, *LABEL_MODELS)
    for app, target in (("labels", FIRST), ("labels", "zero"), ("accessions", "0003")):
        with pytest.raises(DatabaseError, match=REFUSED):
            migrate(app, target)
        assert migrations() == current_migrations
        assert label_triggers() == LABEL_TRIGGER_NAMES
        assert snapshots(*populated, *LABEL_MODELS) == state


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stop_after", [FIRST, SECOND])
def test_reverse_guard_keeps_migration_when_only_label_audit_history_exists(stop_after):
    migrate("labels", stop_after)
    old_migrations = migrations()
    old_triggers = label_triggers()
    actor = User.objects.create(username="fixture_history")
    with transaction.atomic():
        record_event(
            actor=actor,
            action="labels.size_set",
            obj=LabelSettings(pk=1),
            after={"width_mm": "57.0", "height_mm": "32.0"},
            reason="Synthetic retained history",
        )
    # Ruled (revision 0): the label size row labels.0001 makes is no label record
    assert not any(snapshots(LabelPrint, PrintedSpecimen))
    assert LabelSettings.objects.get().revision == 1
    before = snapshots(AuditEvent)
    with pytest.raises(DatabaseError, match=REFUSED):
        migrate("labels", "zero")
    assert migrations() == old_migrations
    assert label_triggers() == old_triggers
    assert LABEL_TABLES <= tables()
    assert snapshots(AuditEvent) == before
    migrate()


@pytest.mark.django_db(transaction=True)
def test_empty_labels_schema_can_reverse_and_reapply_with_accessions():
    # Ruled (26): start with the two labels migrations on their original accessions parent.
    migrate("external_ids", "zero")
    migrate("accessions", "0004")
    full = migrations()
    migrate("accessions", "0003")
    assert full - migrations() == {
        ("labels", FIRST),
        ("labels", SECOND),
        ("accessions", "0004_specimen_database_rules"),
    }
    assert LABEL_TABLES.isdisjoint(tables())
    migrate("labels", SECOND)  # Ruled (26): restore this exact starting schema.
    assert migrations() == full
    assert LABEL_TABLES <= tables()
    assert label_triggers() == LABEL_TRIGGER_NAMES
    # Ruled (revision 0): the label size row labels.0001 makes is no label record
    assert not any(snapshots(LabelPrint, PrintedSpecimen))
    assert LabelSettings.objects.get().revision == 1


@pytest.mark.django_db(transaction=True)
def test_seed_twice_preserves_prints_and_settings_and_reset_recreates_only_examples(demo_env):
    seed_demo()
    assert demo.is_sealed(Lab.objects.get())
    assert list(LabelPrint.objects.order_by("pk").values_list("copies", flat=True)) == [1, 2, 1]
    assert AuditEvent.objects.filter(action="labels.printed").count() == 3
    # Ruled (revision 0): the default, as labels.0001 made it
    assert LabelSettings.objects.get().revision == 1

    actor = User.objects.get(username="demo_supervisor")
    update_label_size(
        actor=actor,
        expected_revision=1,  # Ruled (revision 0)
        width_mm=Decimal("57.0"),
        height_mm=Decimal("32.0"),
        reason="Demonstration visitor changed stock",
    )
    print_for_existing_specimen()
    state = snapshots(*LABEL_MODELS, AuditEvent)
    seed_demo()
    assert snapshots(*LABEL_MODELS, AuditEvent) == state

    reset_demo()
    assert demo.is_sealed(Lab.objects.get())
    # Ruled (revision 0): made again as labels.0001 made it
    assert LabelSettings.objects.get().revision == 1
    assert list(LabelPrint.objects.order_by("pk").values_list("pk", "copies")) == [
        (1, 1),
        (2, 2),
        (3, 1),
    ]
    assert set(LabelPrint.objects.values_list("width_mm", "height_mm")) == {
        (Decimal("50.8"), Decimal("25.4"))
    }
    assert not AuditEvent.objects.filter(action="labels.size_set").exists()
    assert AuditEvent.objects.filter(action="labels.printed").count() == 3
    assert all(
        item.label_print.accession_id == item.specimen.accession_id
        and item.code == item.specimen.code
        for item in PrintedSpecimen.objects.select_related("label_print", "specimen")
    )


@pytest.mark.django_db
def test_reset_refuses_a_database_with_only_a_saved_label_size(demo_env):
    # Ruled (revision 0): the row exists from labels.0001; a saved size is that row changed
    LabelSettings.objects.filter(pk=1).update(
        width_mm=Decimal("57.0"), height_mm=Decimal("32.0"), revision=2
    )
    before = snapshots(*LABEL_MODELS, AuditEvent)
    with pytest.raises(CommandError, match="not empty.*labels_labelsettings"):
        reset_demo()
    assert not Lab.objects.exists()
    assert snapshots(*LABEL_MODELS, AuditEvent) == before


@pytest.mark.django_db
def test_setup_lab_does_not_create_label_rows_or_authorize_demo_reset(demo_env, monkeypatch):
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
    # Ruled (revision 0): only the size row labels.0001 makes, the default at revision 1
    assert not any(snapshots(LabelPrint, PrintedSpecimen))
    assert (label_settings().width_mm, label_settings().height_mm, label_settings().revision) == (
        Decimal("50.8"),
        Decimal("25.4"),
        1,
    )
    actor = User.objects.get(username="fixture_admin")
    update_label_size(
        actor=actor,
        expected_revision=1,  # Ruled (revision 0)
        width_mm=Decimal("57.0"),
        height_mm=Decimal("32.0"),
        reason="Synthetic laboratory configuration",
    )
    state = snapshots(Lab, User, *LABEL_MODELS, AuditEvent)
    call_command("setup_lab", verbosity=0)
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        reset_demo()
    assert snapshots(Lab, User, *LABEL_MODELS, AuditEvent) == state


def test_labels_are_registered_in_the_pinned_release_settings():
    assert apps.is_installed("labels")
    source = (Path(settings.BASE_DIR) / "config/settings.py").read_bytes()
    pin = security_settings.RELEASE_SETTINGS_SHA256
    assert sha256(source).hexdigest() == pin
    assert security_settings.module_digest("config.settings") == pin
    assert security_settings.changed_settings(*security_settings.FILES) == []
