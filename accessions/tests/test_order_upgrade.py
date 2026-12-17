"""Migrations 0005 and 0006 on the way up and down: an accession database from before them upgrades
and takes orders; reversing either is refused while any record of the accessions app (an
accession, a specimen, a rejection reason, an order) or an audit event of one exists, including one
being written while the reverse starts, and the refusal leaves every migration of the app applied;
an empty database reverses cleanly and upgrades again."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import modify_settings
from django.utils import timezone

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.specimen_models import RejectionReason, Specimen
from core.models import AuditEvent

from .migration_helpers import BEFORE_FIELDS, subject_at_specimen_schema
from .order_fixtures import place

pytest_plugins = ["accessions.tests.order_fixtures"]

WAIT = 15
BULK_TABLES = {"accessions_bulkreceipt", "accessions_bulkrow"}
POOL_TABLES = {"accessions_pool", "accessions_poolmember", "accessions_poolrevision"}
BEFORE_ORDERS = ("accessions", "0004_specimen_database_rules")
WITHOUT_RULES = ("accessions", "0005_ordered_tests")
ORDER_RELEASE = ("accessions", "0006_ordered_test_database_rules")
RULES = ("accessions_orderedtest_rules", "accessions_orderedtest_is_kept")
SPECIMEN_RULE = "accessions_specimen_keeps_orders"


class RolledBack(Exception):
    pass


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'accessions' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def leaf():
    """The accessions app's latest migration: a refused reverse stops there, whichever item's
    guard (the first run on the way down) refused it."""
    graph = MigrationLoader(None, ignore_no_migrations=True).graph
    return next(name for app, name in graph.leaf_nodes() if app == "accessions")


def tables():
    return set(connection.introspection.table_names())


def functions():
    with connection.cursor() as cursor:
        cursor.execute("SELECT proname FROM pg_proc WHERE proname LIKE 'accessions_%'")
        return {row[0] for row in cursor.fetchall()}


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'accessions_%'"
        )
        return {row[0] for row in cursor.fetchall()}


def indexes():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT indexname FROM pg_indexes WHERE tablename = 'accessions_orderedtest'"
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def historical_specimen(rex, cs, serum):
    """One accepted serum as the specimen release stored it, using that release's columns."""
    models = MigrationLoader(connection).project_state(BEFORE_ORDERS).apps
    specimen_model = models.get_model("accessions", "Specimen")

    def record():
        subject = subject_at_specimen_schema(cs, rex)
        return specimen_model.objects.create(
            accession_id=subject.accession_id,
            subject_id=subject.pk,
            specimen_type_id=serum.pk,
            created_by_id=cs.pk,
            sequence=1,
            code=f"{subject.accession.number}-1",
            coolant_state="cold",
            decision="accepted",
            decided_at=timezone.now(),
            decided_by_id=cs.pk,
        )

    return record


def order_at_release(specimen, test, actor):
    """An order row as the ordered-tests release stored it, using that release's columns (rule 26:
    today's model also writes the panels item's column, which 0005 and 0006 lack)."""
    model = (
        MigrationLoader(connection)
        .project_state(ORDER_RELEASE)
        .apps.get_model("accessions", "OrderedTest")
    )
    return model.objects.create(
        accession_id=specimen.accession_id,
        specimen_id=specimen.pk,
        test_id=test.pk,
        test_revision_id=test.current_revision_id,
        ordered_by_id=actor.pk,
    )


@pytest.fixture
def record_an_order(historical_specimen, cs, chem):
    """The same, and an order of a test on the specimen, written with that release's columns
    in the caller's transaction (today's services read the columns of later releases)."""

    def record():
        specimen = historical_specimen()
        order_at_release(specimen, chem, cs)
        return specimen

    return record


@pytest.fixture
def restore():
    yield
    migrate()


# --- Up and down ----------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_both_migrations_cleanly_and_upgrades_again(restore):
    assert applied()[-12:] == [
        "0051_specimen_decided_at_index",
        "0052_amended_reports",
        "0052_group_subjects",
        "0053_add_on_tests",
        "0053_many_animals",
        "0054_pool_records",
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        "0062_merge_0054_pool_records_0061_merge",
    ]
    assert applied()[-1] == leaf() == "0062_merge_0054_pool_records_0061_merge"
    assert BULK_TABLES | POOL_TABLES <= tables()
    assert "accessions_orderedtest" in tables()
    assert {*RULES, SPECIMEN_RULE} <= triggers()
    assert "orderedtest_one_open_per_specimen" in indexes()

    migrate([WITHOUT_RULES])  # through 0006: the order table stays, its rules go
    assert applied()[-1] == WITHOUT_RULES[1]
    assert (BULK_TABLES | POOL_TABLES).isdisjoint(tables())
    assert "accessions_orderedtest" in tables()
    assert not ({*RULES, SPECIMEN_RULE} & triggers())
    assert not ({*RULES, SPECIMEN_RULE} & functions())

    migrate([BEFORE_ORDERS])  # and 0005: the table goes too
    assert applied()[-1] == BEFORE_ORDERS[1]
    assert "accessions_orderedtest" not in tables()
    assert "accessions_specimen" in tables()  # nothing of the earlier items went
    assert not triggers() & {*RULES, SPECIMEN_RULE}

    migrate()
    assert applied()[-1] == leaf()
    assert BULK_TABLES | POOL_TABLES <= tables()
    assert "accessions_orderedtest" in tables()
    assert {*RULES, SPECIMEN_RULE} <= triggers()
    assert {*RULES, SPECIMEN_RULE} <= functions()
    assert "orderedtest_one_open_per_specimen" in indexes()


@pytest.mark.django_db(transaction=True)
def test_accessions_and_specimens_from_before_upgrade_and_take_orders(
    restore, historical_specimen, cs, chem
):
    migrate([BEFORE_ORDERS])
    specimen = historical_specimen()
    accession = specimen.accession
    old_fields = [field.attname for field in specimen._meta.concrete_fields]
    before = (
        list(Accession.objects.values(*BEFORE_FIELDS)),
        list(type(specimen).objects.values(*old_fields)),
    )
    migrate()
    assert (
        list(Accession.objects.values(*BEFORE_FIELDS)),
        list(Specimen.objects.values(*old_fields)),
    ) == before
    (order,) = place(cs, specimen, chem)
    assert OrderedTest.objects.get().pk == order.pk
    assert Accession.objects.get(pk=accession.pk).status == "received"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept", ["accession", "specimen", "reason", "order", "event"])
def test_reversing_is_refused_while_anything_is_kept(
    restore, receive, rex, cs, add, chem, sup, kept
):
    if kept == "accession":
        receive(animals=[rex])
    elif kept == "specimen":
        add()
    elif kept == "reason":
        RejectionReason.objects.create(code="LEAKED", label="Leaked")
    elif kept == "order":
        # The order alone must reach the accession guard, with no dependent charges.
        with modify_settings(INSTALLED_APPS={"remove": "billing"}):
            place(cs, add(decision="accepted"), chem)
    else:
        AuditEvent.objects.create(
            actor=sup,
            action="orderedtest.ordered",
            object_type="accessions.orderedtest",
            object_id="1",
        )
    before = applied()
    with pytest.raises(DatabaseError, match="Accession records or their history exist"):
        migrate([WITHOUT_RULES])
    assert applied() == before
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_ORDERS])
    assert applied() == before
    # Nothing was left part-way down: the table, its rules and its index are all there.
    assert "accessions_orderedtest" in tables()
    assert {
        *RULES,
        SPECIMEN_RULE,
    } <= triggers() and "orderedtest_one_open_per_specimen" in indexes()


@pytest.mark.django_db(transaction=True)
def test_the_guard_of_0005_refuses_too_when_0006_is_already_down(
    restore, historical_specimen, cs, chem
):
    migrate([WITHOUT_RULES])
    specimen = historical_specimen()
    order_at_release(specimen, chem, cs)
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_ORDERS])
    assert applied()[-1] == WITHOUT_RULES[1]
    assert (BULK_TABLES | POOL_TABLES).isdisjoint(tables())
    assert "accessions_orderedtest" in tables() and OrderedTest.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_guard_of_0005_refuses_an_order_row_written_without_the_rules(
    restore, historical_specimen, cs, chem
):
    migrate([WITHOUT_RULES])  # the triggers are gone: a row goes in as written
    specimen = historical_specimen()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO accessions_orderedtest (accession_id, specimen_id, test_id, "
            "test_revision_id, priority, requested_by, outside_rule, outside_reason, status, "
            "cancel_reason, revision, ordered_at, ordered_by_id) VALUES (%s, %s, %s, %s, "
            "'routine', 'submitter', false, '', 'ordered', '', 1, now(), %s)",
            [specimen.accession_id, specimen.pk, chem.pk, chem.current_revision_id, cs.pk],
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_ORDERS])
    assert "accessions_orderedtest" in tables()


# --- A write while the guard waits -----------------------------------------------------------


def _in_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def _waiting(pid):
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.05)
    return False


def race(add, *, commit):
    """Records written in a transaction kept open (`add`: an accession with its specimen and an
    order, all in that one transaction, so that a rolled-back run leaves the database empty); the
    reverse of 0006 started meanwhile and seen waiting; then the writer commits or rolls back.
    Returns the reverse's error, or None."""
    added, release = threading.Event(), threading.Event()
    pids, errors = {}, []

    def write():
        try:
            with transaction.atomic():
                add()
                added.set()
                assert release.wait(WAIT)
                if not commit:
                    raise RolledBack
        except RolledBack:
            pass
        except BaseException as error:
            errors.append(error)
            raise
        finally:
            added.set()

    def unapply():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pids["migrate"] = cursor.fetchone()[0]
        try:
            migrate([WITHOUT_RULES])
        except DatabaseError as error:
            return error
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = _in_thread(pool, write)
        assert added.wait(WAIT)
        assert not errors, errors
        reverse = _in_thread(pool, unapply)
        deadline = time.monotonic() + WAIT
        while "migrate" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert _waiting(pids["migrate"]), "the guard did not wait for the writer"
            assert not reverse.done()
        finally:
            release.set()
        writer.result(WAIT)
        return reverse.result(WAIT)


@pytest.mark.django_db(transaction=True)
def test_an_order_committed_while_the_guard_waits_refuses_the_reverse(restore, record_an_order):
    migrate([("accessions", "0006_ordered_test_database_rules")])
    outcome = race(record_an_order, commit=True)
    assert outcome is not None and "manage.py migrate" in str(outcome)
    assert OrderedTest.objects.count() == 1
    assert applied()[-1] == "0006_ordered_test_database_rules"
    assert {*RULES, SPECIMEN_RULE} <= triggers()


@pytest.mark.django_db(transaction=True)
def test_an_order_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(
    restore, record_an_order
):
    migrate([("accessions", "0006_ordered_test_database_rules")])
    assert race(record_an_order, commit=False) is None
    assert applied()[-1] == WITHOUT_RULES[1]
    assert not ({*RULES, SPECIMEN_RULE} & triggers())
    assert not OrderedTest.objects.exists()
