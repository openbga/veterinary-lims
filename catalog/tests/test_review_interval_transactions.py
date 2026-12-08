"""PostgreSQL review of reference interval locking and unit consistency."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction

from catalog import intervals
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import update_component, update_test
from catalog.models import Component, Unit
from catalog.models import Test as LabTest
from core.models import AuditEvent

from . import test_interval_database_rules as db_rules
from .test_interval_database_rules import interval, other_thread, raw_insert

setting = db_rules.setting

pytestmark = pytest.mark.django_db(transaction=True)


def race(*jobs):
    gate = Barrier(len(jobs))

    def run(job):
        gate.wait(15)
        return job()

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        tasks = [other_thread(pool, lambda job=job: run(job)) for job in jobs]
        return [task.result(45) for task in tasks]


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
@pytest.mark.parametrize("paths", [("service", "raw"), ("raw", "raw"), ("service", "service")])
def test_equal_pair_in_concurrent_transactions(setting, paths, isolation, make_user):
    second = {**setting, "keeper": make_user("other-reviewer", "supervisor")}
    snapshots = Barrier(2)
    refusals = []  # one per writer refused for its isolation, as (path, message)

    def save(path, catalog):
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                cursor.execute("SELECT COUNT(*) FROM catalog_referenceinterval")
                assert cursor.fetchone() == (0,)
                snapshots.wait(10)
                if path == "raw":
                    raw_insert(catalog)
                else:
                    interval(catalog)
        except ValidationError as exc:
            if "READ COMMITTED" in str(exc):
                refusals.append((path, str(exc)))
            else:
                assert "Another interval" in str(exc)
        except IntegrityError as exc:
            assert "same specificity" in str(exc)
        except DatabaseError as exc:
            if "READ COMMITTED" in str(exc):
                refusals.append((path, str(exc)))
            elif exc.__cause__.sqlstate != "40001":
                raise
        else:
            return True
        return False

    outcomes = race(lambda: save(paths[0], setting), lambda: save(paths[1], second))
    if isolation == "REPEATABLE READ":
        # Ruled (RI-02, R2-10): the services and the database refuse an interval saved at an
        # isolation stricter than READ COMMITTED, saying why: each writer is refused for that
        # reason, and no row and no audit event is left.
        assert (sum(outcomes), ReferenceInterval.objects.count()) == (0, 0)
        assert sorted(path for path, _message in refusals) == sorted(paths)
        assert not AuditEvent.objects.filter(action="referenceinterval.created").exists()
        return
    assert (sum(outcomes), ReferenceInterval.objects.count()) == (1, 1)
    assert AuditEvent.objects.filter(action="referenceinterval.created").count() == sum(
        ok for ok, path in zip(outcomes, paths, strict=True) if path == "service"
    )


def change_unit(setting, unit):
    return update_component(
        actor=setting["keeper"],
        component_id=setting["wbc"].pk,
        unit=unit,
        expected_revision=1,
        reason="Synthetic unit change",
    )


@pytest.mark.parametrize("path", ["service", "database"])
@pytest.mark.parametrize(
    "start,end,blocked",
    # Changed for RI-03 (was (-3, 0, False)): an interval ended today has not been reached in
    # every zone by the database's date, so both paths refuse until tomorrow; one ended the day
    # before the database's yesterday may change.
    [
        (-3, None, True),
        (-3, 2, True),
        (-3, 0, True),
        (-3, -2, False),
        (1, None, True),
        (1, 2, True),
    ],
)
def test_unit_change_with_dated_intervals(setting, path, start, end, blocked):
    # R2-11: days counted from the database's UTC date, which its rule reads. The laboratory's
    # day is within one day of it, so each expectation holds on both paths at any hour: an end
    # two days ahead has not been reached anywhere, an end on the UTC date may not have been,
    # and one two days back has been everywhere.
    today = db_rules.db_today()
    intervals.create_interval(
        unit_shown=intervals.UNCLAIMED,
        actor=setting["keeper"],
        component=setting["wbc"],
        species=setting["dog"],
        source="Study",
        high="2",
        valid_from=today + timedelta(days=start),
        valid_to=None if end is None else today + timedelta(days=end),
    )
    unit = Unit.objects.create(code="OTHER", symbol="other/L")
    try:
        if path == "service":
            change_unit(setting, unit)
        else:
            Component.objects.filter(pk=setting["wbc"].pk).update(unit=unit)
    except (ValidationError, IntegrityError) as exc:
        assert "interval" in str(exc).lower()
        refused = True
    else:
        refused = False
    assert refused == blocked


@pytest.mark.parametrize("first", ["unit", "interval"])
def test_unit_change_and_interval_add_commit_in_order(setting, first, make_user):
    """A second writer starts while the first writer is still in its outer transaction."""
    other = Unit.objects.create(code="OTHER", symbol="other/L")
    second_actor = make_user("second-keeper", "supervisor")
    release = Barrier(2)

    def change():
        try:
            change_unit({**setting, "keeper": second_actor}, other)
        except ValidationError as exc:
            assert "interval" in str(exc)

    jobs = {"unit": change, "interval": lambda: interval(setting)}

    def leading():
        with transaction.atomic():
            jobs[first]()
            release.wait(15)

    def following():
        release.wait(15)
        jobs["interval" if first == "unit" else "unit"]()

    race(leading, following)
    component = Component.objects.get(pk=setting["wbc"].pk)
    assert component.unit == (other if first == "unit" else setting["unit"])
    assert ReferenceInterval.objects.get().unit == component.unit


def test_concurrent_interval_lifecycle_and_catalog_edits(setting, make_user):
    actors = [make_user(f"stress-{n}", "supervisor") for n in range(3)]
    component = setting["wbc"]

    def cycle():
        for i in range(12):
            start = intervals.today() + timedelta(days=i)
            row = intervals.create_interval(
                unit_shown=intervals.UNCLAIMED,
                actor=actors[0],
                species=setting["dog"],
                component=component,
                high=i,
                valid_from=start,
                source="Synthetic",
            )
            intervals.update_interval(
                actor=actors[0],
                interval_id=row.pk,
                expected_revision=1,
                reason="Withdraw",
                valid_to=start,
            )

    def edit_component():
        for i in range(12):
            current = Component.objects.get(pk=component.pk)
            update_component(
                actor=actors[1],
                component_id=current.pk,
                expected_revision=current.revision,
                reason="Catalog check",
                name=f"Component {i}",
            )

    def edit_test():
        for i in range(12):
            current = LabTest.objects.get(pk=component.test_id)
            update_test(
                actor=actors[2],
                test_id=current.pk,
                expected_revision=current.revision,
                reason="Catalog check",
                name=f"Test {i}",
            )

    race(cycle, edit_component, edit_test)
    assert ReferenceInterval.objects.count() == 12
    assert AuditEvent.objects.filter(action="referenceinterval.updated").count() == 12


def test_interval_mutations_roll_back_with_failed_audit(setting, monkeypatch):
    real = intervals.record_event

    def fail(**kwargs):
        real(**kwargs)
        raise RuntimeError("Synthetic audit failure")

    with monkeypatch.context() as patch:
        patch.setattr(intervals, "record_event", fail)
        with pytest.raises(RuntimeError, match="Synthetic audit failure"):
            interval(setting)
    assert not ReferenceInterval.objects.exists()
    assert not AuditEvent.objects.filter(action="referenceinterval.created").exists()
    row = interval(setting)
    monkeypatch.setattr(intervals, "record_event", fail)
    with pytest.raises(RuntimeError, match="Synthetic audit failure"):
        intervals.update_interval(
            actor=setting["keeper"],
            interval_id=row.pk,
            expected_revision=1,
            reason="Correction",
            source="Another study",
        )
    row.refresh_from_db()
    assert (row.revision, row.source) == (1, "Synthetic study")
    assert not AuditEvent.objects.filter(action="referenceinterval.updated").exists()
