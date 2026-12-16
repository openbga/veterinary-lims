"""Migrations results 0001 and 0002 on the way up and down: a database with orders from before
them upgrades and takes results; at every state of the app a judged number names its interval;
reversing either is refused while any record of the results app or an audit event of one exists,
including one being written while the reverse starts, and the refusal leaves every migration
applied; an empty database reverses cleanly and upgrades again."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, transaction
from django.test import modify_settings

from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_upgrade import RolledBack, _in_thread, _waiting, migrate
from core.models import AuditEvent
from results.models import OrderComment, Result
from results.tests.conftest import enter
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)

WAIT = 15
BEFORE_RESULTS = ("results", None)
WITHOUT_RULES = ("results", "0001_results")
ALL = ["0001_results", "0002_result_database_rules"]
RULES = (
    "results_result_rules",
    "results_result_is_kept",
    "results_result_has_its_revision",
    "results_revision_is_its_results",
    "results_resultrevision_rules",
    "results_resultrevision_is_kept",
    "results_ordercomment_rules",
)
TABLES = {"results_result", "results_resultrevision", "results_ordercomment"}


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'results' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def tables():
    return set(connection.introspection.table_names()) & TABLES


def triggers():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'results_%'"
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.fixture(autouse=True)
def _review_down_first():
    """Ruled (26): these tests are of 0001 and 0002. The independent review item's later
    migrations are taken down first, on a database without reviews or completions; `restore` (or
    the root conftest, after a test without it) applies them again."""
    migrate([("results", "0002_result_database_rules")])
    # This predecessor has no referral source tables or registered result reader.
    with modify_settings(INSTALLED_APPS={"remove": "referrals"}):
        yield


def columns():
    return {
        c.name
        for c in connection.introspection.get_table_description(
            connection.cursor(), "results_result"
        )
    }


def test_an_empty_database_reverses_every_migration_cleanly_and_upgrades_again(restore):
    assert applied() == ALL
    assert set(RULES) <= triggers() and tables() == TABLES and "interval_id" in columns()
    migrate([WITHOUT_RULES])
    assert applied() == ["0001_results"] and not triggers() and tables() == TABLES
    assert "interval_id" in columns()  # the interval is the tables' own, from 0001
    migrate([BEFORE_RESULTS])
    assert applied() == [] and tables() == set()
    assert "accessions_orderedtest" in connection.introspection.table_names()
    migrate([("results", ALL[-1])])  # Ruled (26): up to this test's own migrations
    assert applied() == ALL
    assert set(RULES) <= triggers()


def test_a_judged_number_names_its_interval_at_every_state_of_the_app(restore, tech, order):
    """The interval is in the first migration with its CHECK: at 0001 (no rules yet) as at the
    latest, a number judged without the interval it was judged against cannot be written."""
    alb = order.test.components.get(code="ALB").pk
    insert = (
        "INSERT INTO results_result (order_id, component_id, kind, value_text, qualifier, "
        "value_decimal, not_done_reason, unit_id, unit_symbol, collected_on, judgement, "
        "interval_revision, interval_low, interval_unit_symbol, interval_is_demo, flag, revision, "
        "entered_at, entered_by_id, changed_at, changed_by_id, is_demo) "
        "SELECT %s, %s, 'numeric', '4.0', '', 4.0, '', unit_id, 'g/L', CURRENT_DATE, 'judged', "
        "1, 3.0, 'g/L', false, '', 1, now(), %s, now(), %s, false FROM catalog_component "
        "WHERE id = %s"
    )
    for state in (WITHOUT_RULES, ("results", ALL[-1])):
        migrate([state])
        with pytest.raises(DatabaseError, match="interval_with_its_copy"), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(insert, [order.pk, alb, tech.pk, tech.pk, alb])
    assert not Result.objects.exists()


def test_orders_from_before_upgrade_and_take_results(restore, tech, specimen, panel):
    migrate([BEFORE_RESULTS])
    order = place(tech, specimen, panel)[0]
    before = list(OrderedTest.objects.values())
    migrate()
    assert list(OrderedTest.objects.values()) == before
    enter(tech, order, {"NOTE": "Seen."})
    assert Result.objects.count() == 1


@pytest.mark.parametrize("kept", ["result", "comment", "event"])
def test_reversing_is_refused_while_anything_is_kept(restore, tech, order, sup, kept):
    if kept == "result":
        with before_titre_results():
            enter(tech, order, {"NOTE": "Seen."})
    elif kept == "comment":
        enter(tech, order, {}, comment="Lipaemic.")
    else:
        AuditEvent.objects.create(
            actor=sup, action="result.entered", object_type="results.result", object_id="1"
        )
    before = applied()
    with pytest.raises(DatabaseError, match="Results or their history exist"):
        migrate([WITHOUT_RULES])
    assert applied() == before
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_RESULTS])
    assert applied() == before and set(RULES) <= triggers() and tables() == TABLES


def test_the_guard_of_0001_refuses_too_when_0002_is_already_down(restore, tech, order):
    migrate([WITHOUT_RULES])
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO results_ordercomment (order_id, text, revision, written_at, "
            "written_by_id) VALUES (%s, 'Written without the rules.', 7, now(), %s)",
            [order.pk, tech.pk],
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_RESULTS])
    assert applied() == ["0001_results"] and OrderComment.objects.count() == 1


def _race(add, *, commit):
    """`add` in a transaction kept open; the reverse of 0002 started meanwhile and seen waiting;
    then the writer commits or rolls back. Returns the reverse's error, or None."""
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
        finally:
            release.set()
        writer.result(WAIT)
        return reverse.result(WAIT)


def test_a_result_committed_while_the_guard_waits_refuses_the_reverse(restore, tech, order):
    with before_titre_results():
        outcome = _race(lambda: enter(tech, order, {"NOTE": "Seen."}), commit=True)
    assert outcome is not None and "manage.py migrate" in str(outcome)
    assert Result.objects.count() == 1 and set(RULES) <= triggers()


def test_a_result_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(restore, tech, order):
    with before_titre_results():
        assert _race(lambda: enter(tech, order, {"NOTE": "Seen."}), commit=False) is None
    assert applied() == ["0001_results"] and not triggers()
