"""Migrations results 0001 to 0003 on the way up and down: a database with orders from before
them upgrades and takes results, and one with results from before 0003 takes it; reversing any of
them is refused while any record of the results app or an audit event of one exists, including one
being written while the reverse starts, and the refusal leaves every migration applied; an empty
database reverses cleanly and upgrades again."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, connection, transaction

from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_upgrade import RolledBack, _in_thread, _waiting, migrate
from core.models import AuditEvent
from results.models import OrderComment, Result
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db(transaction=True)

WAIT = 15
BEFORE_RESULTS = ("results", None)
WITHOUT_RULES = ("results", "0001_results")
WITHOUT_INTERVAL = ("results", "0002_result_database_rules")
ALL = ["0001_results", "0002_result_database_rules", "0003_result_interval"]
RULES = (
    "results_result_interval_rules",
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
    migrate([WITHOUT_INTERVAL])
    assert applied() == ALL[:2] and "interval_id" not in columns()
    assert set(RULES) - triggers() == {"results_result_interval_rules"}
    migrate([WITHOUT_RULES])
    assert applied() == ["0001_results"] and not triggers() and tables() == TABLES
    migrate([BEFORE_RESULTS])
    assert applied() == [] and tables() == set()
    assert "accessions_orderedtest" in connection.introspection.table_names()
    migrate()
    assert applied() == ALL
    assert set(RULES) <= triggers()


def test_results_from_before_0003_take_it_and_keep_their_history(restore, tech, order):
    """A text line and its revision written before 0003 (raw SQL: the model now has the column)
    are kept as they were, name no interval, and take a change afterwards."""
    migrate([WITHOUT_INTERVAL])
    note = order.test.components.get(code="NOTE").pk
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO results_result (order_id, component_id, kind, value_text, qualifier, "
            "not_done_reason, unit_symbol, judgement, interval_unit_symbol, interval_is_demo, "
            "flag, revision, entered_at, entered_by_id, changed_at, changed_by_id, is_demo) "
            "VALUES (%s, %s, 'text', 'Clear', '', '', '', 'not_judged', '', false, '', 1, now(), "
            "%s, now(), %s, false) RETURNING id",
            [order.pk, note, tech.pk, tech.pk],
        )
        [result_id] = cursor.fetchone()
        cursor.execute(
            "INSERT INTO results_resultrevision (result_id, number, kind, reason, changed_at, "
            "changed_by_id, value_text, qualifier, not_done_reason, unit_symbol, judgement, "
            "interval_unit_symbol, interval_is_demo, flag, is_demo) SELECT id, 1, kind, '', "
            "changed_at, changed_by_id, value_text, qualifier, not_done_reason, unit_symbol, "
            "judgement, interval_unit_symbol, interval_is_demo, flag, is_demo FROM results_result "
            "WHERE id = %s",
            [result_id],
        )
    migrate()
    result = Result.objects.get(pk=result_id)
    assert (result.value_text, result.interval_id, result.revisions.get().interval_id) == (
        "Clear",
        None,
        None,
    )
    enter(tech, order, {"NOTE": "Cloudy"}, reason="Read again.")
    assert list(result.revisions.order_by("number").values_list("value_text", flat=True)) == [
        "Clear",
        "Cloudy",
    ]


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
        enter(tech, order, {"NOTE": "Seen."})
    elif kept == "comment":
        enter(tech, order, {}, comment="Lipaemic.")
    else:
        AuditEvent.objects.create(
            actor=sup, action="result.entered", object_type="results.result", object_id="1"
        )
    before = applied()
    with pytest.raises(DatabaseError, match="Results or their history exist"):
        migrate([WITHOUT_INTERVAL])
    assert applied() == before and "interval_id" in columns()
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
    outcome = _race(lambda: enter(tech, order, {"NOTE": "Seen."}), commit=True)
    assert outcome is not None and "manage.py migrate" in str(outcome)
    assert Result.objects.count() == 1 and set(RULES) <= triggers()


def test_a_result_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(restore, tech, order):
    assert _race(lambda: enter(tech, order, {"NOTE": "Seen."}), commit=False) is None
    assert applied() == ["0001_results"] and not triggers()
