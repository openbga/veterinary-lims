"""Check the isolation cutoff, UTC boundaries under differing session clocks and test oracles."""

import importlib.util
from datetime import UTC, datetime, time, timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from catalog import intervals
from catalog.lab_tests import update_component
from catalog.models import Unit
from core.models import AuditEvent

from . import test_interval_database_rules as rules
from . import test_intervals
from . import test_review_upgrade as previous_upgrade
from . import test_round2_interval_boundaries as boundaries


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


setting = rules.setting
demo_env = previous_upgrade.demo_env
calendar = boundaries.calendar
pytestmark = pytest.mark.django_db
DAY = timedelta(days=1)


@pytest.mark.parametrize("zone", ["Pacific/Kiritimati", "Etc/GMT+12"])
@pytest.mark.parametrize("path", ["database", "service"])
@pytest.mark.parametrize("operation", ["first end", "move end", "change unit"])
@pytest.mark.parametrize("offset", [-2, -1, 0, 1, 2])
def test_utc_cutoffs_even_when_server_and_lab_days_differ(
    setting, settings, monkeypatch, zone, path, operation, offset
):
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('TimeZone', %s, true)", [zone])
        cur.execute("SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date")
        day = cur.fetchone()[0]
    settings.TIME_ZONE = "Etc/GMT+12"
    stamp = datetime.combine(day, time(1), tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    assert intervals.today() == day - DAY
    boundary = day + offset * DAY
    row = rules.interval(setting, valid_to=None if operation == "first end" else boundary)
    old_end = row.valid_to
    if operation == "change unit":
        replacement = Unit.objects.create(code="ALT", symbol="alternate/L")
        allowed = offset <= -1

        def write():
            if path == "database":
                rules.raw(
                    "UPDATE catalog_component SET unit_id=%s WHERE id=%s",
                    [replacement.pk, row.component_id],
                )
            else:
                update_component(
                    actor=setting["keeper"],
                    component_id=row.component_id,
                    unit=replacement,
                    reason="Synthetic change",
                    expected_revision=1,
                )

    else:
        end = boundary if operation == "first end" else day + 10 * DAY
        allowed = offset >= -1 if operation == "first end" else offset >= 2

        def write():
            boundaries.set_end(setting, row, end, path)

    if allowed:
        write()
    else:
        with pytest.raises(ValidationError if path == "service" else IntegrityError) as exc:
            write()
        if path == "service":
            field = "unit" if operation == "change unit" else "valid_to"
            assert field in exc.value.message_dict
    row.refresh_from_db()
    if operation == "change unit":
        assert row.component.unit_id == (replacement.pk if allowed else setting["unit"].pk)
    else:
        boundaries.assert_end(
            row, end if allowed else old_end, service_wrote=allowed and path == "service"
        )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("path", ["service", "database"])
@pytest.mark.parametrize(
    "level", ["READ UNCOMMITTED", "READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"]
)
def test_unit_change_without_intervals_obeys_isolation(setting, path, level):
    new = Unit.objects.create(code="ALT", symbol="alternate/L")
    component = setting["wbc"]
    strict = level in ("REPEATABLE READ", "SERIALIZABLE")

    def write():
        if path == "service":
            update_component(
                actor=setting["keeper"],
                component_id=component.pk,
                unit=new,
                reason="Synthetic unit change",
                expected_revision=1,
            )
        else:
            rules.raw("UPDATE catalog_component SET unit_id=%s WHERE id=%s", [new.pk, component.pk])

    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")
        if strict:
            with pytest.raises(
                ValidationError if path == "service" else DatabaseError, match="READ COMMITTED"
            ):
                write()
        else:
            write()
    component.refresh_from_db()
    assert component.unit_id == (setting["unit"].pk if strict else new.pk)
    assert AuditEvent.objects.filter(action="component.updated").count() == int(
        not strict and path == "service"
    )


def test_two_days_apart_at_one_instant_the_end_saves_without_a_refusal(
    setting, calendar, monkeypatch
):
    received = []
    original = boundaries.edit

    def inspect_refusal(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except ValidationError as exc:
            received.append(exc.message_dict)
            raise

    monkeypatch.setattr(boundaries, "edit", inspect_refusal)
    boundaries.test_setting_the_first_end_across_the_date_line(setting, calendar, "Etc/GMT+12", 2)
    # Changed for R3-13 and renamed for R4-04: the adopted case is again one instant, at which
    # the laboratory's end is the UTC yesterday and saves, with no refusal to convert. The
    # service's conversion of the database's refusal is proved for a moved end in
    # test_interval_review_fixes (test_the_service_says_why_when_the_database_will_not_move_a_
    # near_end) and for a first end in test_round4_interval_verify
    # (test_the_service_turns_the_databases_first_end_refusal_into_a_field_error).
    assert received == []


def test_component_unit_regression_at_collection_before_local_midnight(
    setting, settings, monkeypatch
):
    # Collect the unchanged test module at a real clock configuration in which the lab lags UTC.
    settings.TIME_ZONE = "America/New_York"
    stamp = datetime.combine(rules.db_today(), time(1, 30), tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    spec = importlib.util.spec_from_file_location(
        "catalog.tests._round3_collected", test_intervals.__file__
    )
    collected = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collected)
    assert collected.TODAY == rules.db_today() - DAY
    monkeypatch.setattr(intervals, "today", lambda: collected.TODAY)
    collected.test_a_components_unit_does_not_change_while_an_interval_has_not_ended(
        lambda: rules.interval(setting), setting["keeper"], setting["wbc"], None
    )


@pytest.mark.django_db(transaction=True)
def test_foundation_history_guard_reaches_its_own_tables(demo_env, client, monkeypatch):
    actual = []
    migrate = previous_upgrade.migrate

    def capture(*args, **kwargs):
        try:
            return migrate(*args, **kwargs)
        except DatabaseError as exc:
            actual.append(str(exc).splitlines()[0])
            raise

    monkeypatch.setattr(previous_upgrade, "migrate", capture)
    previous_upgrade.test_question_q1_events_of_dropped_records_attach_to_reseeded_ones(
        demo_env, client
    )
    assert len(actual) == 2
    # Ruled (R3-10): with later migrations present, the newest applied guard with records or
    # history to keep refuses first (the test catalog's 0004 here; the demonstration's intervals
    # are not seeded in that test, so 0005 and 0006 let it pass). The sections item's own guard
    # keeps its dedicated tests.
    assert all(
        "catalog.0004_test_catalog_rules cannot be unapplied" in message for message in actual
    ), actual


def test_lab_today_on_a_real_instant_two_local_dates_apart(setting, settings, monkeypatch):
    from zoneinfo import ZoneInfo

    utc_day = rules.db_today()
    instant = datetime.combine(utc_day, time(11), tzinfo=UTC)
    settings.TIME_ZONE = "Etc/GMT+12"
    monkeypatch.setattr(timezone, "now", lambda: instant)
    with connection.cursor() as cur:
        cur.execute("SELECT set_config('TimeZone', 'Pacific/Kiritimati', true)")
    east = instant.astimezone(ZoneInfo("Pacific/Kiritimati")).date()
    lab = intervals.today()
    assert (east - lab).days == 2 and lab == utc_day - DAY
    kept = rules.interval(setting)
    boundaries.edit(setting, kept, valid_to=lab)
    boundaries.assert_end(kept, lab, service_wrote=True)


def test_adopted_two_day_scenario_projects_both_local_dates_from_database_utc(
    setting, calendar, monkeypatch
):
    observed = []
    edit = boundaries.edit

    def observe(*args, **kwargs):
        recorded = rules.db_today()
        application_utc = timezone.now().astimezone(UTC).date()
        observed.append((recorded, application_utc, kwargs["valid_to"]))
        return edit(*args, **kwargs)

    monkeypatch.setattr(boundaries, "edit", observe)
    boundaries.test_setting_the_first_end_across_the_date_line(setting, calendar, "Etc/GMT+12", 2)
    (clocks,) = observed
    db_utc, app_utc, lab_end = clocks
    # The original case was one instant: UTC+14 and UTC-12 are two local dates apart
    # at 11 UTC. For that instant the lab's end is yesterday in UTC and is allowed.
    assert (app_utc, lab_end) == (db_utc, db_utc - DAY), clocks
