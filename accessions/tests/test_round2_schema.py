"""Round-two checks for the accession migration guards and demonstration seed."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from queue import Queue
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings

from accessions import seed
from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from animals.models import Animal, AnimalIdentifier
from core import demo, seeding
from core.models import AuditEvent, Lab

from .test_check_derived_upgrade_from_main import (
    EMPTY_RETENTION,
    RETENTION,
    RETENTION_LEAF,
    table_counts,
)
from .test_database import other_thread
from .test_review_upgrade import stored_rows

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")

INITIAL = ("accessions", "0001_accessions_and_subjects")
RULES = ("accessions", "0002_accession_database_rules")
PREVIOUS = ("accessions", None)
MODELS = (Accession, Subject, AccessionSettings, AccessionCounter)
TABLES = {model._meta.db_table for model in MODELS}
GUARD_MESSAGE = "Accession records or their history exist"


@pytest.fixture
def migration_state(transactional_db):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        yield
    finally:
        MigrationExecutor(connection).migrate(latest)


def migrate(target):
    MigrationExecutor(connection).migrate([target])


def applied_migrations():
    return set(MigrationExecutor(connection).loader.applied_migrations)


def accession_tables():
    return TABLES.intersection(connection.introspection.table_names())


def accession_triggers():
    with connection.cursor() as cursor:
        cursor.execute("SELECT tgname FROM pg_trigger WHERE tgname LIKE 'accessions_%'")
        return {name for (name,) in cursor.fetchall()}


def trail(actor):
    return AuditEvent.objects.create(
        actor=actor, action="fixture.receipt", object_type="accessions.subject", object_id="42"
    )


@pytest.mark.parametrize("record", ["numbering", "history"])
@pytest.mark.parametrize(
    ("start", "target"),
    [
        pytest.param(RULES, INITIAL, id="drop-rules"),
        pytest.param(RULES, PREVIOUS, id="drop-app-from-rules"),
        pytest.param(INITIAL, PREVIOUS, id="drop-app-from-initial"),
        pytest.param(RULES, ("clients", "0001_initial"), id="client-dependency-from-rules"),
        pytest.param(INITIAL, ("clients", "0001_initial"), id="client-dependency-from-initial"),
        pytest.param(
            RULES, ("animals", "0003_animals_and_identifiers"), id="animal-dependency-from-rules"
        ),
        pytest.param(
            INITIAL,
            ("animals", "0003_animals_and_identifiers"),
            id="animal-dependency-from-initial",
        ),
    ],
)
def test_downward_paths_keep_records_and_the_applied_schema(
    migration_state, cs, start, target, record
):
    migrate(start)
    if record == "numbering":
        AccessionSettings.objects.create(pk=1, number_prefix="LAB")
    else:
        trail(cs)
    before = stored_rows(*MODELS, AuditEvent)
    triggers = accession_triggers()
    applied = applied_migrations()

    with pytest.raises(IntegrityError, match=GUARD_MESSAGE) as refused:
        migrate(target)

    # Ruling R2-02: each migration is its own transaction and a guard sees only its own app's
    # records, so a refusal on a path down across two apps can already have unapplied a
    # migration of the other app. What holds: nothing of this app changed, the refusal tells the
    # operator to run migrate, and migrate restores the rest.
    assert accession_tables() == TABLES
    assert stored_rows(*MODELS, AuditEvent) == before
    assert accession_triggers() == triggers
    ours = {name for name in applied if name[0] == "accessions"}
    assert {name for name in applied_migrations() if name[0] == "accessions"} == ours
    assert "manage.py migrate" in str(refused.value)
    call_command("migrate", interactive=False, verbosity=0)
    assert applied <= applied_migrations()


@pytest.mark.parametrize(("start", "target"), [(RULES, INITIAL), (INITIAL, PREVIOUS)])
def test_a_counter_without_an_accession_or_audit_event_blocks_reversal(
    migration_state, start, target
):
    migrate(start)
    counter = AccessionCounter.objects.create(key="2026", last=7)
    assert not AuditEvent.objects.exists()
    with pytest.raises(IntegrityError, match=GUARD_MESSAGE):
        migrate(target)
    counter.refresh_from_db()
    assert counter.last == 7


def start_reverse(pool, target, wrapper=None):
    backend = Queue()

    def work():
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = '15s'")
            cursor.execute("SELECT pg_backend_pid()")
            backend.put(cursor.fetchone()[0])
        if wrapper is None:
            migrate(target)
        else:
            with connection.execute_wrapper(wrapper):
                migrate(target)

    future = other_thread(pool, work)
    return future, backend.get(timeout=10)


def wait_for_lock_or_completion(future, backend):
    until = monotonic() + 10
    while not future.done() and monotonic() < until:
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [backend])
            if cursor.fetchone()[0]:
                return True
        sleep(0.02)
    return False


@pytest.mark.parametrize(("start", "target"), [(RULES, INITIAL), (INITIAL, PREVIOUS)])
@pytest.mark.parametrize("record", ["counter", "history"])
def test_reversal_waits_for_an_open_writer_and_checks_again_after_commit(
    migration_state, cs, start, target, record
):
    migrate(start)
    with ThreadPoolExecutor(1) as pool:
        with transaction.atomic():
            if record == "counter":
                row = AccessionCounter.objects.create(key="2026", last=3)
            else:
                # Ruling R2-03: no writer of an audit event alone exists in the application;
                # every service writes its row and its event in one transaction, and the guard
                # waits for the row. The control: an open writer of a row and its event.
                AccessionCounter.objects.create(key="2026", last=3)
                row = trail(cs)
            reverse, backend = start_reverse(pool, target)
            blocked_by_writer = wait_for_lock_or_completion(reverse, backend)

        if not blocked_by_writer:
            reverse.result(timeout=15)  # Surface unrelated database errors before the assertion.
            row.refresh_from_db()
            assert start in applied_migrations(), (
                "Reverse completed despite an open writer whose row committed"
            )
        assert blocked_by_writer, "The reverse migration did not wait for the open writer"
        with pytest.raises(IntegrityError, match=GUARD_MESSAGE):
            reverse.result(timeout=15)
    row.refresh_from_db()
    assert accession_tables() == TABLES
    assert start in applied_migrations()


@pytest.mark.parametrize(("start", "target"), [(RULES, INITIAL), (INITIAL, PREVIOUS)])
def test_empty_reverse_holds_every_accession_table_exclusively_before_ddl(
    migration_state, start, target
):
    migrate(start)
    checked, release = Event(), Event()

    def pause_after_guard(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        if GUARD_MESSAGE in sql:
            checked.set()
            assert release.wait(10)
        return result

    with ThreadPoolExecutor(1) as pool:
        reverse, backend = start_reverse(pool, target, pause_after_guard)
        try:
            assert checked.wait(10), "The migration did not run its reverse guard"
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT relation::regclass::text FROM pg_locks
                    WHERE pid = %s AND mode = 'AccessExclusiveLock' AND granted
                        AND relation IS NOT NULL
                    """,
                    [backend],
                )
                assert TABLES <= {name for (name,) in cursor.fetchall()}
        finally:
            release.set()
        reverse.result(timeout=15)

    assert accession_tables() == (TABLES if target == INITIAL else set())
    assert not accession_triggers()
    assert start not in applied_migrations()
    migrate(RULES)
    assert accession_tables() == TABLES
    assert accession_triggers()
    assert all(not model.objects.exists() for model in MODELS)


@pytest.fixture
def demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_demo_installation_upgrades_from_a_schema_created_without_accessions(
    transactional_db, demo_environment, monkeypatch
):
    schema = connection.ops.quote_name(f"prior_accession_{uuid4().hex}")
    with connection.cursor() as cursor:
        cursor.execute("SHOW search_path")
        original_path = cursor.fetchone()[0]
        cursor.execute(f"CREATE SCHEMA {schema}")
        cursor.execute(f"SET search_path TO {schema}")
    try:
        ContentType.objects.clear_cache()
        # The release before accessions had none of the apps built on them.
        later = (
            "accessions",
            "external_ids",
            "labels",
            "turnaround",
            "results",
            "reports",
            "submissions",
            "conditions",
            "retention",
            "custody",
            "referrals",
            "billing",
            "runs",
            "imports",
            "exports",
            "holds",
        )
        downstream = {
            "runs_run",
            "referrals_referral",
            "billing_charge",
            "billing_invoice",
            "billing_invoiceline",
            "holds_hold",
            "holds_heldorder",
            "holds_lift",
            "reports_reportrecipient",
        }
        previous_apps = [app for app in settings.INSTALLED_APPS if app not in later]
        with override_settings(INSTALLED_APPS=previous_apps), monkeypatch.context() as prior:
            prior.setattr(
                seeding, "SEED_APPS", tuple(app for app in seeding.SEED_APPS if app not in later)
            )
            assert not applied_migrations()
            call_command("migrate", interactive=False, verbosity=0)
            call_command("seed_demo", verbosity=0)
            assert demo.is_sealed(Lab.objects.get())
            assert not ContentType.objects.filter(app_label="accessions").exists()
            assert EMPTY_RETENTION.keys().isdisjoint(table_counts())
            assert downstream.isdisjoint(connection.introspection.table_names())
            before = stored_rows(Lab, Animal, AnimalIdentifier, AuditEvent)

        call_command("migrate", interactive=False, verbosity=0)
        assert (INITIAL in applied_migrations()) and (RULES in applied_migrations())
        assert ContentType.objects.filter(app_label="accessions", model="accession").exists()
        assert {RETENTION, RETENTION_LEAF} <= applied_migrations()
        assert EMPTY_RETENTION.items() <= table_counts().items()
        assert downstream <= set(connection.introspection.table_names())
        assert stored_rows(Lab, Animal, AnimalIdentifier, AuditEvent) == before
        assert not Accession.objects.exists()

        call_command("reset_demo", interactive=False, verbosity=0)
        assert demo.is_sealed(Lab.objects.get())
        assert Accession.objects.count() == 6
        assert Subject.objects.count() == 7
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('search_path', %s, false)", [original_path])
            cursor.execute(f"DROP SCHEMA {schema} CASCADE")
        ContentType.objects.clear_cache()


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db
def test_missing_dog_and_tagged_calf_skip_only_the_examples_that_need_them(
    demo_environment, monkeypatch
):
    original_lookup = seed._animal

    def omit_examples(client, *, name=None, identifier=None):
        if name == "Biscuit" or identifier == "Calf 42":
            return None
        return original_lookup(client, name=name, identifier=identifier)

    monkeypatch.setattr(seed, "_animal", omit_examples)
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    assert "Left out 2 example accessions" in out.getvalue()
    references = list(Accession.objects.values_list("client_reference", flat=True))
    assert sorted(references) == ["AMB-2207", "CAH-8830", "EXP-MAPLE-1", "EXP-MAPLE-1"]
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()
    assert AuditEvent.objects.filter(action="accession.cancelled").count() == 1
    assert Subject.objects.count() == 5


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db
def test_refused_example_rolls_back_its_number_animals_and_history(demo_environment, monkeypatch):
    original_receive = seed.receive_accession

    def refuse_dairy_receipt(**details):
        accession = original_receive(**details)
        if details["client_reference"] == "AMB-2207":
            raise ValidationError("Synthetic refusal after writing the example")
        return accession

    monkeypatch.setattr(seed, "receive_accession", refuse_dairy_receipt)
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    assert "Left out 1 example accession" in out.getvalue()
    assert not Accession.objects.filter(client_reference="AMB-2207").exists()
    assert not AnimalIdentifier.objects.filter(value="Barn 131").exists()
    assert AuditEvent.objects.filter(action="accession.received").count() == 5
    assert Subject.objects.count() == 5
    for counter in AccessionCounter.objects.all():
        observed = Accession.objects.filter(year=int(counter.key)).order_by("sequence")
        assert list(observed.values_list("sequence", flat=True)) == list(range(1, counter.last + 1))
