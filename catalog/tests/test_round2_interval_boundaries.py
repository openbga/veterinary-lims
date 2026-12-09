"""PostgreSQL boundary checks for the reference-interval review's date and isolation rules."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from catalog import intervals
from catalog.interval_forms import IntervalEditForm, IntervalForm, IntervalPreviewForm
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import update_component
from catalog.models import Unit
from core.models import AuditEvent

from . import test_interval_database_rules as db_rules
from .test_interval_review_fixes import add

setting = db_rules.setting
pytestmark = pytest.mark.django_db

DAY = timedelta(days=1)
OFFSETS = [-2, -1, 0, 1, 2]
PATHS = ["database", "service"]


@pytest.fixture
def calendar(settings, monkeypatch):
    def freeze(*, database_zone="UTC", laboratory_zone="UTC", utc_hour=12):
        settings.TIME_ZONE = laboratory_zone
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('TimeZone', %s, true)", [database_zone])
            database_day = db_rules.db_today()
            stamp = datetime.combine(database_day, time(utc_hour), tzinfo=UTC)
            # Replay the chosen UTC hour on a day that gives PostgreSQL's current session date.
            # Both zones are projected from that one instant, even when it crosses two midnights.
            stamp += database_day - stamp.astimezone(ZoneInfo(database_zone)).date()
            cursor.execute(
                "SELECT (%s::timestamptz AT TIME ZONE current_setting('TimeZone'))::date", [stamp]
            )
            assert cursor.fetchone()[0] == database_day
        monkeypatch.setattr(timezone, "now", lambda: stamp)
        return database_day, stamp.astimezone(ZoneInfo(laboratory_zone)).date()

    return freeze


def edit(setting, kept, **changes):
    return intervals.update_interval(
        actor=setting["keeper"],
        interval_id=kept.pk,
        expected_revision=kept.revision,
        reason="Synthetic interval correction",
        **changes,
    )


def set_end(setting, kept, end, path):
    if path == "database":
        db_rules.raw(
            "UPDATE catalog_referenceinterval SET valid_to = %s WHERE id = %s", [end, kept.pk]
        )
    else:
        edit(setting, kept, valid_to=end)


def assert_end(kept, end, *, service_wrote=False):
    kept.refresh_from_db()
    assert kept.valid_to == end
    assert kept.revision == (2 if service_wrote else 1)
    updates = AuditEvent.objects.filter(action="referenceinterval.updated", object_id=str(kept.pk))
    if service_wrote:
        assert updates.get().after["valid_to"] == end.isoformat()
    else:
        assert not updates.exists()


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("offset", OFFSETS)
def test_giving_an_open_interval_its_first_end(setting, calendar, path, offset):
    database_day, _ = calendar()
    kept = add(setting)
    end = database_day + offset * DAY

    if path == "database" and offset == -2:
        with pytest.raises(IntegrityError, match="not set earlier than yesterday"):
            set_end(setting, kept, end, path)
    elif path == "service" and offset < 0:
        with pytest.raises(ValidationError) as refused:
            set_end(setting, kept, end, path)
        assert refused.value.message_dict == {"valid_to": [intervals.END_PAST]}
    else:
        set_end(setting, kept, end, path)
        assert_end(kept, end, service_wrote=path == "service")
        return
    assert_end(kept, None)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("offset", OFFSETS)
def test_moving_an_interval_end(setting, calendar, path, offset):
    database_day, _ = calendar()
    old_end = database_day + offset * DAY
    kept = add(setting, valid_to=old_end)
    new_end = database_day + 10 * DAY

    if offset == 2:
        set_end(setting, kept, new_end, path)
        assert_end(kept, new_end, service_wrote=path == "service")
        return
    if path == "database":
        with pytest.raises(IntegrityError, match="no longer moves"):
            set_end(setting, kept, new_end, path)
    else:
        with pytest.raises(ValidationError) as refused:
            set_end(setting, kept, new_end, path)
        message = intervals.ALREADY_ENDED if offset <= 0 else intervals.END_NEAR
        assert refused.value.message_dict == {"valid_to": [message]}
    assert_end(kept, old_end)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("offset", [None, *OFFSETS])
def test_changing_the_unit_of_a_component_with_an_interval(setting, calendar, path, offset):
    database_day, _ = calendar()
    add(setting, valid_to=None if offset is None else database_day + offset * DAY)
    replacement = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    component = setting["wbc"]
    allowed = offset in (-2, -1)
    if path == "database":
        sql = "UPDATE catalog_component SET unit_id = %s WHERE id = %s"
        params = [replacement.pk, component.pk]
        if allowed:
            db_rules.raw(sql, params)
        else:
            with pytest.raises(IntegrityError, match="has not ended"):
                db_rules.raw(sql, params)
    else:
        changes = {
            "actor": setting["keeper"],
            "component_id": component.pk,
            "expected_revision": component.revision,
            "reason": "Synthetic unit correction",
            "unit": replacement,
        }
        if allowed:
            update_component(**changes)
        else:
            with pytest.raises(ValidationError) as refused:
                update_component(**changes)
            message = intervals.UNIT_ENDED_LATELY if offset == 0 else intervals.UNIT_IN_USE
            assert refused.value.message_dict == {"unit": [message]}
    component.refresh_from_db()
    assert component.unit_id == (replacement.pk if allowed else setting["unit"].pk)
    assert component.revision == (2 if allowed and path == "service" else 1)
    events = AuditEvent.objects.filter(action="component.updated", object_id=str(component.pk))
    assert events.count() == (1 if allowed and path == "service" else 0)


def test_forms_status_and_end_validation_follow_the_lab_day(setting, calendar):
    database_day, lab_day = calendar(laboratory_zone="Pacific/Kiritimati", utc_hour=11)
    open_interval = add(setting)
    preview_data = {"test": setting["wbc"].test_id, "species": setting["dog"].pk}

    with timezone.override("Etc/GMT+12"):
        assert timezone.localdate() == database_day - DAY
        assert lab_day == database_day + DAY
        assert IntervalForm().fields["valid_from"].initial == lab_day
        preview = IntervalPreviewForm(preview_data)
        assert preview.is_valid(), preview.errors
        assert preview.cleaned_data["on"] == lab_day
        assert not IntervalEditForm(interval=open_interval).fields["valid_to"].disabled
        with pytest.raises(ValidationError) as refused:
            edit(setting, open_interval, valid_to=database_day)
        assert refused.value.message_dict == {"valid_to": [intervals.END_PAST]}
        ended = edit(setting, open_interval, valid_to=lab_day)
        assert ended.state == ("ended", "Ended")
        assert IntervalEditForm(interval=ended).fields["valid_to"].disabled


@pytest.mark.parametrize(("laboratory_zone", "days_apart"), [("Etc/GMT+10", 1), ("Etc/GMT+12", 2)])
def test_setting_the_first_end_across_the_date_line(setting, calendar, laboratory_zone, days_apart):
    # Restored for R3-13: one instant, 11:00 UTC on the database's UTC date. The session's zone
    # (UTC+14) is then a date ahead of UTC and the laboratory's (UTC-10 or UTC-12) one or two
    # dates behind the session's; the database reads the UTC date, which no session zone moves,
    # so the laboratory's end, its today, is never before the UTC yesterday and saves.
    utc_day, lab_day = calendar(laboratory_zone=laboratory_zone, utc_hour=11)
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('TimeZone', 'Pacific/Kiritimati', true)")
        cursor.execute("SELECT CURRENT_DATE")
        session_day = cursor.fetchone()[0]
    east = timezone.now().astimezone(ZoneInfo("Pacific/Kiritimati")).date()
    assert east == utc_day + DAY
    assert lab_day == east - days_apart * DAY
    assert session_day in (utc_day, utc_day + DAY)  # the real session date, for the record
    kept = add(setting)

    edit(setting, kept, valid_to=lab_day)
    assert_end(kept, lab_day, service_wrote=True)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "isolation", ["SERIALIZABLE", "REPEATABLE READ", "READ COMMITTED", "READ UNCOMMITTED"]
)
def test_isolation_for_interval_mutations_and_sql_insert(setting, isolation):
    database_day = db_rules.db_today()
    open_interval = add(setting)
    dated = add(setting, sex="male", valid_to=database_day + 14 * DAY)
    scheduled = add(setting, sex="female", valid_from=database_day + 14 * DAY)

    def create():
        return add(setting, sex="male_castrated")

    def correct_source():
        return edit(setting, open_interval, source="Corrected synthetic study")

    def give_end():
        return edit(setting, open_interval, valid_to=database_day + 7 * DAY)

    def move_end():
        return edit(setting, dated, valid_to=database_day + 21 * DAY)

    def withdraw():
        return edit(setting, scheduled, valid_to=scheduled.valid_from)

    def insert():
        db_rules.raw_insert(setting, sex="female_spayed")

    allowed = isolation in ("READ COMMITTED", "READ UNCOMMITTED")
    for mutation in (create, correct_source, give_end, move_end, withdraw, insert):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            if allowed:
                mutation()
            else:
                error = DatabaseError if mutation is insert else ValidationError
                with pytest.raises(error, match="READ COMMITTED"):
                    mutation()
        open_interval.refresh_from_db()

    assert ReferenceInterval.objects.count() == (5 if allowed else 3)
    assert AuditEvent.objects.filter(action="referenceinterval.updated").count() == (
        4 if allowed else 0
    )
    assert open_interval.source == ("Corrected synthetic study" if allowed else "Synthetic study")
    assert open_interval.valid_to == (database_day + 7 * DAY if allowed else None)
    dated.refresh_from_db()
    scheduled.refresh_from_db()
    assert dated.valid_to == database_day + (21 if allowed else 14) * DAY
    assert scheduled.valid_to == (scheduled.valid_from if allowed else None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"])
def test_unit_change_sees_an_interval_committed_after_its_first_read(setting, path, isolation):
    replacement = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    component = setting["wbc"]

    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                cursor.execute("SELECT count(*) FROM catalog_referenceinterval")
                assert cursor.fetchone() == (0,)
                kept = db_rules.other_thread(pool, lambda: add(setting)).result(10)

                if path == "database":
                    cursor.execute(
                        "UPDATE catalog_component SET unit_id = %s WHERE id = %s",
                        [replacement.pk, component.pk],
                    )
                else:
                    update_component(
                        actor=setting["keeper"],
                        component_id=component.pk,
                        expected_revision=component.revision,
                        reason="Synthetic unit correction",
                        unit=replacement,
                    )
        except ValidationError as exc:
            assert exc.messages in ([intervals.UNIT_IN_USE], [intervals.ISOLATION])
        except DatabaseError as exc:
            assert (
                "has not ended" in str(exc)
                or "READ COMMITTED" in str(exc)
                or getattr(exc.__cause__, "sqlstate", None) == "40001"
            )

    component.refresh_from_db()
    kept.refresh_from_db()
    assert kept.unit_id == setting["unit"].pk
    assert component.unit_id == kept.unit_id
