"""The reverse guards of catalog.0004_test_catalog_rules and catalog.0003_test_catalog against a
test catalog record being added at the same moment, on PostgreSQL with real concurrent
transactions.

Each guard locks the test catalog's tables before it counts, so it waits for a transaction that is
adding a record and then counts what that transaction committed: a committed record refuses the
reverse and nothing is dropped (no trigger, no table); a rolled-back one leaves the catalog empty
and the reverse goes ahead."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from catalog.choice_lists import create_choice_list
from catalog.models import ChoiceList
from core.models import AuditEvent

from .test_unapply_race import in_thread, migrate, waiting_on_a_lock

WAIT = 15
# Allow for Django rendering the historical project state on a loaded runner.
REACH = 120
RULES = "0004_test_catalog_rules"
TABLES = "0003_test_catalog"
TEST_CATALOG_TABLES = (
    "catalog_test",
    "catalog_testrevision",
    "catalog_component",
    "catalog_choicelist",
    "catalog_choicevalue",
)


class RolledBack(Exception):
    pass


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'catalog' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


# Later migrations' triggers on these tables, which a reverse drops first, as it may on an
# empty database: not one of 0004's rules. Reference intervals' trigger on catalog_component
# (0006), the titre settings' triggers (0009: catalog_titre_settings, catalog_revision_titre),
# the calculation settings' triggers (0010: catalog_calculation_graph,
# catalog_revision_calculation) and the official form policy on catalog_testrevision (0014:
# catalog_official_policy).
LATER_TRIGGERS = (
    "catalog_component_interval_unit",
    "catalog_titre_settings",
    "catalog_revision_titre",
    "catalog_calculation_graph",
    "catalog_revision_calculation",
    "catalog_official_policy",
    # The culture and narrative revision rules, which the susceptibility item's migration now
    # takes down ahead of 0004's guard.
    "catalog_culture_lists_fixed",
    "catalog_culture_revision",
    "catalog_narrative_revision",
    "catalog_testrevision_names_own_method",  # the method register (0022)
)


def rules():
    """The triggers on the test catalog's tables (0004's rules)."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = ANY(%s) AND NOT tgname = ANY(%s)",
            [list(TEST_CATALOG_TABLES), list(LATER_TRIGGERS)],
        )
        return cursor.fetchone()[0]


def race(write, target, *, commit):
    """`write` run in a transaction kept open; the reverse to `target` started while it is open
    and seen waiting on it; then the writer commits or rolls back. Returns the reverse's outcome:
    None when it went ahead, or the error that refused it."""
    if target == TABLES:
        # Later migrations can wait on the keeper's account before 0004 runs. Reverse
        # them on the actual database first, then race only the choice list guard.
        migrate(
            [
                ("results", None),
                ("accessions", "0004_specimen_database_rules"),
                ("catalog", RULES),
            ]
        )
        plan = MigrationExecutor(connection).migration_plan([("catalog", TABLES)])
        assert [(m.app_label, m.name, backwards) for m, backwards in plan] == [
            ("catalog", RULES, True)
        ]
    written, release = threading.Event(), threading.Event()
    pids = {}

    def writer():
        try:
            with transaction.atomic():
                write()
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pids["writer"] = cursor.fetchone()[0]
                written.set()
                assert release.wait(REACH + WAIT)
                if not commit:
                    raise RolledBack
        except RolledBack:
            pass

    def unapply():
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '120s'")
            cursor.execute("SELECT pg_backend_pid()")
            pids["migrate"] = cursor.fetchone()[0]
        try:
            migrate([("catalog", target)])
        except DatabaseError as error:
            return error
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = in_thread(pool, writer)
        assert written.wait(WAIT)
        reverse = in_thread(pool, unapply)
        deadline = time.monotonic() + WAIT
        while "migrate" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["migrate"], REACH), (
                "the guard did not wait for the writer"
            )
            assert not reverse.done()
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT 1 FROM pg_locks WHERE pid = %s AND NOT granted "
                    "AND relation = 'catalog_choicelist'::regclass "
                    "AND %s = ANY(pg_blocking_pids(pid))",
                    [pids["migrate"], pids["writer"]],
                )
                assert cursor.fetchone(), "the writer did not block the choice list guard"
        finally:
            release.set()
        writing.result(WAIT)
        return reverse.result(WAIT)


@pytest.mark.django_db(transaction=True)
def test_a_list_committed_while_0004s_guard_waits_refuses_the_reverse_and_keeps_the_rules(
    make_user,
):
    keeper = make_user("keeper", "supervisor")
    rules_before = rules()
    try:
        outcome = race(
            lambda: create_choice_list(actor=keeper, code="RACE", name="Race list"),
            TABLES,
            commit=True,
        )
        assert outcome is not None and f"catalog.{RULES} cannot be unapplied" in str(outcome)
        assert RULES in applied()  # later migrations (reference intervals) may have gone first
        assert rules() == rules_before  # no trigger dropped
        race_list = ChoiceList.objects.get(code="RACE")
        events = AuditEvent.objects.filter(
            object_type="catalog.choicelist", object_id=str(race_list.pk)
        )
        assert list(events.values_list("action", flat=True)) == ["choicelist.created"]
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_a_list_rolled_back_while_0004s_guard_waits_lets_the_reverse_go_ahead(make_user):
    keeper = make_user("keeper", "supervisor")
    try:
        outcome = race(
            lambda: create_choice_list(actor=keeper, code="RACE", name="Race list"),
            TABLES,
            commit=False,
        )
        assert outcome is None
        assert applied()[-1] == TABLES
        assert rules() == 0
        assert not ChoiceList.objects.exists()
    finally:
        migrate()
    assert RULES in applied() and rules() > 0


@pytest.mark.django_db(transaction=True)
def test_a_row_committed_while_0003s_guard_waits_refuses_the_reverse_and_keeps_the_tables():
    """0003's own guard: with only 0003 applied (no rules), a row written in a transaction still
    open when the reverse starts is waited for and refuses it; no table is dropped."""

    def insert():
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO catalog_choicelist (code, name, is_active, revision)"
                " VALUES ('RACE', 'Race list', true, 1)"
            )

    try:
        migrate([("catalog", TABLES)])
        outcome = race(insert, "0002_database_rules", commit=True)
        assert outcome is not None and f"catalog.{TABLES} cannot be unapplied" in str(outcome)
        assert applied()[-1] == TABLES
        assert set(TEST_CATALOG_TABLES) <= set(connection.introspection.table_names())
        with connection.cursor() as cursor:
            cursor.execute("SELECT code FROM catalog_choicelist")
            assert cursor.fetchall() == [("RACE",)]
            cursor.execute("DELETE FROM catalog_choicelist")  # 0004's rules are not applied
    finally:
        migrate()
