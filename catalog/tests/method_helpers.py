"""Shared setting and helpers of the method register's database, migration, seed, concurrency and
boundary tests (test_method_*.py). Synthetic data only. Not a test module: pytest collects only
test_*.py, so the fixture is imported by name where it is used."""

import threading
import time
from dataclasses import dataclass
from datetime import timedelta

import pytest
from django.db import connection, connections, transaction

from catalog import methods
from catalog.intervals import today
from catalog.lab_tests import create_test
from catalog.models import Test, TestRevision

# The columns a method row names when inserted past the services.
METHOD_DEFAULTS = {
    "version": 1,
    "name": "Raw method",
    "procedure_ref": "SOP-RAW-001 rev 1",
    "summary": "",
    "status": "development",
    "is_demo": False,
    "approved_on": None,
    "approved_at": None,
    "approved_by_id": None,
    "retired_on": None,
    "retired_at": None,
    "retired_by_id": None,
    "retired_reason": "",
    "revision": 1,
}


@dataclass
class Register:
    """A laboratory with two tests and the accounts that work on methods."""

    keeper: object  # supervisor: records, edits, retires
    keeper2: object  # another supervisor
    approver: object  # pathologist
    approver2: object  # another pathologist
    test: Test
    test2: Test


@pytest.fixture
def reg(make_user, serology, serum):
    keeper = make_user("reg-keeper", "supervisor", first_name="Zebulon", last_name="Quillfeather")
    keeper2 = make_user("reg-keeper-two", "supervisor", first_name="Orsolya", last_name="Mintbank")
    approver = make_user("reg-approver", "pathologist", first_name="Tamsin", last_name="Voss")
    approver2 = make_user("reg-approver-two", "pathologist", first_name="Ignatz", last_name="Ferro")
    tests = [
        create_test(actor=keeper, code=code, name=name, section=serology, specimen_types=[serum])
        for code, name in (("TSTA", "Synthetic test A"), ("TSTB", "Synthetic test B"))
    ]
    return Register(keeper, keeper2, approver, approver2, *tests)


# Through the services -------------------------------------------------------------------------


def record(actor, test, **extra):
    values = {"name": "Synthetic method A", "procedure_ref": "SOP-SER-001 rev 2", **extra}
    return methods.record_method(actor=actor, test_id=test.pk, **values)


def add_evidence(actor, method, **extra):
    method.refresh_from_db()
    values = {
        "kind": "verification",
        "title": "Synthetic verification report",
        "report_ref": "VR-2026-04 rev 1",
        "completed_on": today() - timedelta(days=3),
        "statement": "The synthetic record met the stated criteria.",
        **extra,
    }
    return methods.record_evidence(
        actor=actor, method_id=method.pk, expected_revision=method.revision, **values
    )


def approve(actor, method, replaces=None):
    method.refresh_from_db()
    return methods.approve_method(
        actor=actor, method_id=method.pk, expected_revision=method.revision, replaces_shown=replaces
    )


def retire(actor, method, reason="Synthetic retirement"):
    method.refresh_from_db()
    return methods.retire_method(
        actor=actor, method_id=method.pk, expected_revision=method.revision, reason=reason
    )


def developing(reg, test=None, **extra):
    """A method in development with one evidence record, by the keeper."""
    method = record(reg.keeper, test or reg.test, **extra)
    add_evidence(reg.keeper, method)
    method.refresh_from_db()
    return method


def approved(reg, test=None, **extra):
    """An approved method (recorded and given evidence by the keeper, approved by the approver)."""
    test = test or reg.test
    previous = test.methods.filter(status="approved").first()
    method = developing(reg, test, **extra)
    approve(reg.approver, method, replaces=previous.pk if previous else None)
    method.refresh_from_db()
    return method


def retired(reg, test=None, **extra):
    method = approved(reg, test, **extra)
    retire(reg.keeper, method)
    method.refresh_from_db()
    return method


def approve_for_orders(keeper, test):
    """Prepare a synthetic test for ordering through the real evidence and approval services.
    Use a distinct pathologist, never a role added to the orderer's or keeper's account."""
    from django.contrib.auth.models import Group

    from accounts.models import User

    # Only migration rehearsals project the genuine predecessor's columns.
    if not any(field.name == "method" for field in TestRevision._meta.concrete_fields):
        test.refresh_from_db()
        return test
    approver, created = User.objects.get_or_create(username="synthetic-method-approver")
    if created:
        approver.groups.add(Group.objects.get_or_create(name="pathologist")[0])
    method = record(keeper, test, name="Synthetic method", procedure_ref="EXAMPLE-1")
    add_evidence(
        keeper,
        method,
        title="Synthetic evidence",
        statement="Synthetic evidence for the ordering fixture.",
    )
    approve(approver, method)
    test.refresh_from_db()
    return test


def ask(test, day=None):
    with transaction.atomic():
        return methods.orderable(test, day=day)


# Past the services ----------------------------------------------------------------------------


def db_today():
    """The UTC date as the database reads it, which its rules about dates read: no session's time
    zone moves it, and the computer's clock is never used."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT (now() AT TIME ZONE 'UTC')::date")
        return cursor.fetchone()[0]


def raw(sql, params=()):
    """Run SQL in its own transaction; returns the rows when it returns any."""
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall() if cursor.description else None


def raw_method(reg, test=None, **columns):
    """Insert a method with SQL, past every service check. Returns its id."""
    row = {
        "test_id": (test or reg.test).pk,
        "created_by_id": reg.keeper.pk,
        **METHOD_DEFAULTS,
        **columns,
    }
    names, marks = ", ".join(row), ", ".join(["%s"] * len(row))
    return raw(
        f"INSERT INTO catalog_method ({names}, created_at) VALUES ({marks}, now()) RETURNING id",
        list(row.values()),
    )[0][0]


def raw_evidence(reg, method_id, **columns):
    row = {
        "method_id": method_id,
        "kind": "verification",
        "title": "Raw evidence",
        "report_ref": "RAW-1",
        "completed_on": db_today() - timedelta(days=1),
        "statement": "Raw statement",
        "recorded_by_id": reg.keeper.pk,
        "withdrawn_at": None,
        "withdrawn_by_id": None,
        "withdrawal_reason": "",
        **columns,
    }
    names, marks = ", ".join(row), ", ".join(["%s"] * len(row))
    return raw(
        f"INSERT INTO catalog_methodevidence ({names}, recorded_at) VALUES ({marks}, now()) "
        "RETURNING id",
        list(row.values()),
    )[0][0]


def raw_correction(reg, method_id, revision, *, past_rules=False, **columns):
    """Insert a correction with SQL. `before` and `after` are JSON text; with `past_rules` the
    correction triggers are set aside (the constraints still apply), for a test that needs the
    row to exist or tests a constraint."""
    row = {
        "method_id": method_id,
        "revision": revision,
        "before": "{}",
        "after": "{}",
        "reason": "Raw correction",
        "corrected_by_id": reg.keeper.pk,
        **columns,
    }
    names, marks = ", ".join(row), ", ".join(["%s"] * len(row))
    sql = (
        f"INSERT INTO catalog_methodcorrection ({names}, corrected_at) VALUES ({marks}, now()) "
        "RETURNING id"
    )
    if not past_rules:
        return raw(sql, list(row.values()))[0][0]
    with transaction.atomic(), connection.cursor() as cursor:
        # The table owner can do this without elevated database permissions. Flush the
        # deferred foreign keys before each schema change. An error rolls everything back.
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("ALTER TABLE catalog_methodcorrection DISABLE TRIGGER USER")
        cursor.execute(sql, list(row.values()))
        pk = cursor.fetchone()[0]
        cursor.execute("ALTER TABLE catalog_methodcorrection ENABLE TRIGGER USER")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        return pk


def made_correction(reg, method, new_name="Corrected name"):
    """A correction made through the service, with its change: its id."""
    method.refresh_from_db()
    corrected = methods.correct_method(
        actor=reg.keeper2,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Correct the synthetic name.",
        name=new_name,
    )
    return corrected.corrections.get(revision=corrected.revision).pk


def column(table, name, pk):
    return raw(f"SELECT {name} FROM {table} WHERE id = %s", [pk])[0][0]


# Threads --------------------------------------------------------------------------------------


def other_thread(pool, function):
    """Run `function` on its own database connection, closed when it ends."""

    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def blocked(future, seconds=0.8):
    """Whether `future` is still waiting after a moment (it waits for a lock another holds)."""
    time.sleep(seconds)
    return not future.done()


class Holder:
    """A transaction that stays open on its own thread: `run(function)` executes `function` inside
    it, then holds every lock it took until `release()`."""

    def __init__(self):
        self.held = threading.Event()
        self.released = threading.Event()

    def __call__(self, function):
        def hold():
            with transaction.atomic():
                result = function()
                self.held.set()
                assert self.released.wait(30)
                return result

        return hold

    def release(self):
        self.released.set()
