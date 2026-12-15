"""Check what the edited regression tests still detect, using their actual assertions."""

from datetime import UTC, datetime, time

import pytest
from django.db import DatabaseError
from django.utils import timezone

from core.models import AuditEvent

from . import test_interval_database_rules as db_rules
from . import test_review_interval_transactions as races
from . import test_review_upgrade as previous_upgrade


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


demo_env = previous_upgrade.demo_env
setting = db_rules.setting
pytestmark = pytest.mark.django_db(transaction=True)


def test_previous_items_history_guard_test_reaches_previous_item_guards(
    demo_env, client, monkeypatch
):
    migrate = previous_upgrade.migrate
    refusals = []

    def track_guard(*args, **kwargs):
        try:
            return migrate(*args, **kwargs)
        except DatabaseError as exc:
            refusals.append(str(exc).split(" cannot be unapplied")[0])
            raise

    monkeypatch.setattr(previous_upgrade, "migrate", track_guard)
    previous_upgrade.test_question_q1_events_of_dropped_records_attach_to_reseeded_ones(
        demo_env, client
    )
    assert len(refusals) == 2
    assert all(
        "catalog.0006" not in message and "catalog.0005" not in message for message in refusals
    ), refusals


def test_stricter_isolation_race_still_checks_audit_count(setting, make_user, monkeypatch):
    run_race = races.race

    def race_with_stray_audit(*jobs):
        results = run_race(*jobs)
        assert results == [False, False]
        AuditEvent.objects.create(
            actor=setting["keeper"],
            action="referenceinterval.created",
            object_type="catalog.referenceinterval",
            object_id="1",
            after={"source": "Synthetic test of the audit assertion"},
        )
        return results

    monkeypatch.setattr(races, "race", race_with_stray_audit)
    with pytest.raises(AssertionError):
        races.test_equal_pair_in_concurrent_transactions(
            setting, ("service", "service"), "REPEATABLE READ", make_user
        )


@pytest.mark.parametrize("path", ["service", "database"])
def test_changed_date_test_still_passes_before_midnight_in_the_laboratory(
    setting, settings, monkeypatch, path
):
    settings.TIME_ZONE = "America/New_York"
    day = db_rules.db_today()
    instant = datetime.combine(day, time(1, 30), tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    # Under this ordinary winter or summer offset the lab's "today" is the database's yesterday.
    assert races.intervals.today() < day
    races.test_unit_change_with_dated_intervals(setting, path, -3, 0, True)


def test_new_conservative_message_test_still_passes_before_lab_midnight(
    setting, settings, monkeypatch
):
    from . import test_interval_review_fixes as fixes

    settings.TIME_ZONE = "America/New_York"
    instant = datetime.combine(db_rules.db_today(), time(1, 30), tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: instant)
    fixes.test_a_component_unit_change_waits_a_day_after_an_end_in_both_paths(setting)


def test_strict_race_rejects_a_wrong_explanation_from_either_writer(
    setting, make_user, monkeypatch
):
    from django.db import IntegrityError

    def reject_for_unrelated_reason(*args, **kwargs):
        raise IntegrityError("same specificity")

    monkeypatch.setattr(races, "raw_insert", reject_for_unrelated_reason)
    with pytest.raises(AssertionError):
        races.test_equal_pair_in_concurrent_transactions(
            setting, ("service", "raw"), "REPEATABLE READ", make_user
        )
