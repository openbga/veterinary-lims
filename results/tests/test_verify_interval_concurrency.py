"""An entry and a catalog change serialize on the component, in either commit order."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection

from accessions.tests.test_order_concurrency import backend_pid, race
from catalog import intervals
from catalog.models import Component
from results.models import Flag, Judgement, Result
from results.tests.test_concurrency import entering

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("change", ["add", "end", "correct_source"])
@pytest.mark.parametrize("catalog_first", [True, False], ids=["catalog-first", "entry-first"])
def test_interval_change_serializes_with_entry(
    tech, sup, dog, order, grams, specimen, change, catalog_first, monkeypatch
):
    collected = specimen.collection_date
    # Keep the service's 'today' on the day the fixture was collected even across midnight.
    monkeypatch.setattr(intervals, "today", lambda: collected)
    component = Component.objects.get(test__code="BIOPANEL", code="ALB")

    def create():
        return intervals.create_interval(
            actor=sup,
            species=dog.pk,
            component=component.pk,
            unit_shown=intervals.UnitShown(grams.pk, grams.revision),
            valid_from=collected - timedelta(days=1),
            low="22.0",
            high="40.0",
            source="Synthetic interval study, first edition.",
            is_demo=True,
        )

    original = None if change == "add" else create()

    def change_catalog():
        if change == "add":
            return create()
        fields = (
            {"valid_to": collected}
            if change == "end"
            else {"source": "Synthetic interval study, corrected edition."}
        )
        return intervals.update_interval(
            actor=sup,
            interval_id=original.pk,
            expected_revision=original.revision,
            reason="Synthetic study amendment.",
            **fields,
        )

    save_entry = entering(tech, order, {"ALB": "47.1"})
    first, second = (change_catalog, save_entry) if catalog_first else (save_entry, change_catalog)
    backend = {}

    def hold_first():
        backend["holder"] = backend_pid()
        return first()

    def start_second():
        backend["waiter"] = backend_pid()
        return second()

    def check_wait():
        # Only inspect these two test connections. Check the waiter reached step 3 and has
        # not acquired row locks on step 4 (intervals) or step 5 (units) before that wait.
        with connection.cursor() as cur:
            cur.execute("SELECT pg_blocking_pids(%s)", [backend["waiter"]])
            assert backend["holder"] in cur.fetchone()[0]
            cur.execute(
                "SELECT relation::regclass::text FROM pg_locks "
                "WHERE pid = %s AND granted AND mode IN ('RowShareLock', 'RowExclusiveLock') "
                "AND relation IN ('catalog_component'::regclass, "
                "'catalog_referenceinterval'::regclass, 'catalog_unit'::regclass)",
                [backend["waiter"]],
            )
            assert {row[0] for row in cur} == {"catalog_component"}

    outcomes = race(hold_first, start_second, during=check_wait)
    for action in outcomes:
        assert not isinstance(action, BaseException), action
    amended = outcomes[0 if catalog_first else 1]
    result = Result.objects.get(order=order, component=component)
    applicable = (change != "end") if catalog_first else (change != "add")
    expected = (
        (
            Judgement.JUDGED,
            Flag.HIGH,
            amended.pk,
            amended.revision if catalog_first else original.revision,
            Decimal("22.0"),
            Decimal("40.0"),
            "g/L",
            True,
        )
        if applicable
        else (Judgement.NO_INTERVAL, Flag.NONE, None, None, None, None, "", False)
    )
    for row in (result, result.revisions.get(number=1)):
        assert (
            row.judgement,
            row.flag,
            row.interval_id,
            row.interval_revision,
            row.interval_low,
            row.interval_high,
            row.interval_unit_symbol,
            row.interval_is_demo,
        ) == expected
