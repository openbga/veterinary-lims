"""Independent PostgreSQL checks for interval values and the history attached to them."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from animals.models import Breed
from catalog.interval_forms import IntervalEditForm, IntervalForm
from catalog.interval_models import ReferenceInterval
from catalog.intervals import UNCLAIMED, create_interval, update_interval
from core.models import AuditEvent

pytestmark = pytest.mark.django_db
START = date(2026, 1, 1)
LOW = "0.50"
HIGH = "2.250"
SOURCE = "Synthetic laboratory study"


def claimed(component):
    """What the add form posts for `component`: its option, the component and the unit its label
    shows, and the unit's wording as shown (units_shown). The claim is required (round 3)."""
    unit = component.unit
    return {
        "component": f"{component.pk}:{unit.pk if unit else ''}",
        "units_shown": f"{unit.pk}:{unit.revision}" if unit else "",
    }


@pytest.fixture
def component(antibody_test):
    return antibody_test.components.get(code="TITRE-IDX")


@pytest.fixture
def add_interval(keeper, component, dog):
    def add(**changes):
        data = {
            "component": component,
            "species": dog,
            "low": LOW,
            "high": HIGH,
            "source": SOURCE,
            "valid_from": START,
        }
        return create_interval(unit_shown=UNCLAIMED, actor=keeper, **(data | changes))

    return add


@pytest.fixture
def kept(add_interval):
    return add_interval()


def interval_events():
    return AuditEvent.objects.filter(object_type="catalog.referenceinterval")


def sql(statement, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


@pytest.mark.parametrize(
    ("low", "high", "stored_low", "stored_high", "label"),
    [
        (
            "999999999999.999998",
            "999999999999.999999",
            "999999999999.999998",
            "999999999999.999999",
            "999999999999.999998 to 999999999999.999999",
        ),
        ("-999999999999.999999", "", "-999999999999.999999", None, "From -999999999999.999999"),
        ("", "1.2500e-2", None, "0.012500", "Up to 0.012500"),
        ("0.5000", "0.50", "0.5000", "0.50", "0.5000 to 0.50"),
    ],
)
def test_exact_limits_round_trip_from_create_form_to_audit_and_pages(
    client, keeper, component, dog, low, high, stored_low, stored_high, label
):
    client.force_login(keeper)
    posted = client.post(
        reverse("catalog:interval-create"),
        {
            # Round 3: a post claims the unit it showed (was "component": component.pk).
            **claimed(component),
            "species": dog.pk,
            "low": low,
            "high": high,
            "source": SOURCE,
            "valid_from": START.isoformat(),
        },
    )
    assert posted.status_code == 302
    interval = ReferenceInterval.objects.get()
    assert posted["Location"] == reverse("catalog:interval-detail", args=[interval.pk])
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT low::text, high::text FROM catalog_referenceinterval WHERE id = %s",
            [interval.pk],
        )
        assert cursor.fetchone() == (stored_low, stored_high)
    for field, expected in (("low", stored_low), ("high", stored_high)):
        value = getattr(interval, field)
        assert (
            value is None if expected is None else value.as_tuple() == Decimal(expected).as_tuple()
        )
    event = interval_events().get()
    assert (event.actor, event.action, event.object_id) == (
        keeper,
        "referenceinterval.created",
        str(interval.pk),
    )
    assert (event.after["low"], event.after["high"]) == (stored_low, stored_high)
    for response in (
        client.get(posted["Location"]),
        client.get(reverse("catalog:interval-list")),
        client.get(
            reverse("catalog:interval-preview"),
            {"test": component.test_id, "species": dog.pk, "on": START.isoformat()},
        ),
    ):
        assert response.status_code == 200
        assert f"{label} mmol/L" in response.content.decode()


@pytest.mark.parametrize(
    ("low", "high", "field", "constraint"),
    [
        ("0.0000000", "1", "low", "refinterval_low_digits"),
        ("-1000000000000", "1", "low", "refinterval_low_digits"),
        ("0", "NaN", "high", "refinterval_high_digits"),
        ("0", "Infinity", "high", "refinterval_high_digits"),
        (
            "999999999999.999999",
            "999999999999.999998",
            "high",
            "refinterval_low_not_above_high",
        ),
    ],
)
def test_invalid_limits_fail_through_form_service_and_raw_insert(
    client, keeper, component, dog, add_interval, low, high, field, constraint
):
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:interval-create"),
        {
            # Round 3: a post claims the unit it showed (was "component": component.pk).
            **claimed(component),
            "species": dog.pk,
            "low": low,
            "high": high,
            "source": SOURCE,
            "valid_from": START.isoformat(),
        },
    )
    assert response.status_code == 200
    assert field in response.context["form"].errors
    with pytest.raises(ValidationError) as rejected:
        add_interval(low=low, high=high)
    assert field in rejected.value.message_dict
    with pytest.raises(IntegrityError, match=constraint):
        sql(
            """
            INSERT INTO catalog_referenceinterval (
                component_id, species_id, sex, age_from_unit, age_under_unit, low, high,
                unit_id, source, valid_from, is_demo, revision, created_at, created_by_id
            ) VALUES (%s, %s, '', '', '', %s, %s, %s, %s, %s, false, 1, now(), %s)
            """,
            [component.pk, dog.pk, low, high, component.unit_id, SOURCE, START, keeper.pk],
        )
    assert not ReferenceInterval.objects.exists()
    assert not interval_events().exists()


def test_service_reports_a_limit_with_a_large_exponent_on_its_field(add_interval):
    with pytest.raises(ValidationError) as rejected:
        add_interval(low="1e1000")
    assert "low" in rejected.value.message_dict
    assert not ReferenceInterval.objects.exists()
    assert not interval_events().exists()


def test_creation_audit_reflects_the_signed_zero_stored_in_postgresql(add_interval):
    interval = add_interval(low="-0.000")
    interval.refresh_from_db()
    assert interval.low == Decimal("0")
    assert interval.low.as_tuple().exponent == -3
    assert interval_events().get().after["low"] == str(interval.low)


@pytest.mark.parametrize(
    "field",
    (
        "component",
        "species",
        "sex",
        "age_from",
        "age_from_unit",
        "age_under",
        "age_under_unit",
        "breed",
        "low",
        "high",
        "unit",
        "valid_from",
        "is_demo",
        "created_at",
        "created_by",
        "revision",
    ),
)
def test_the_service_rejects_noneditable_fields_even_with_a_source_change(keeper, kept, field):
    with pytest.raises(ValidationError, match="never change once saved"):
        update_interval(
            actor=keeper,
            interval_id=kept.pk,
            expected_revision=kept.revision,
            reason="Synthetic correction",
            source="Changed source",
            **{field: None},
        )
    kept.refresh_from_db()
    assert (kept.source, kept.revision) == (SOURCE, 1)
    assert interval_events().count() == 1


@pytest.mark.parametrize(
    "column",
    (
        "component_id",
        "species_id",
        "breed_id",
        "age_from_unit",
        "age_under_days",
        "age_under_unit",
        "high",
        "created_at",
    ),
)
def test_sql_preserves_the_subject_precision_and_attribution(
    add_interval, antibody_test, dog, cat, column
):
    breed = Breed.objects.create(species=dog, name="Beagle")
    kept = add_interval(age_from="1.5", age_from_unit="months", age_under=1, age_under_unit="years")
    replacement = {
        "component_id": antibody_test.components.get(code="NOTE").pk,
        "species_id": cat.pk,
        "breed_id": breed.pk,
        "age_from_unit": "days",
        "age_under_days": "360.000000",
        "age_under_unit": "months",
        "high": "2.25",
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
    }
    with pytest.raises(IntegrityError, match="never change"):
        sql(
            f"UPDATE catalog_referenceinterval SET {column} = %s WHERE id = %s",
            [replacement[column], kept.pk],
        )
    assert interval_events().count() == 1


def test_giving_an_end_and_correcting_an_ended_source_require_attributed_reasons(
    monkeypatch, settings, keeper, add_interval, make_user, client
):
    settings.TIME_ZONE = "America/New_York"
    # Changed for RI-04: 16:00 UTC on the database's date (was 2026-03-08), so the end given is
    # not before the database's yesterday.
    utc_day = database_day()
    now = datetime(utc_day.year, utc_day.month, utc_day.day, 16, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: now)
    day = now.date()
    kept = add_interval()
    edit = {
        "actor": keeper,
        "interval_id": kept.pk,
        "expected_revision": 1,
        "valid_to": day,
    }
    with pytest.raises(ValidationError, match="reason"):
        update_interval(**edit, reason="  ")
    kept.refresh_from_db()
    assert kept.valid_to is None and interval_events().count() == 1
    now += timedelta(seconds=1)
    update_interval(**edit, reason="  Replaced with a new interval  ")
    second_keeper = make_user("source-corrector", "admin")
    correction = {
        "actor": second_keeper,
        "interval_id": kept.pk,
        "expected_revision": 2,
        "source": "Corrected synthetic study",
    }
    with pytest.raises(ValidationError, match="reason"):
        update_interval(**correction, reason="")
    with pytest.raises(ValidationError, match="end no longer changes"):
        update_interval(**correction, reason="Move", valid_to=day + timedelta(days=1))
    now += timedelta(seconds=1)
    update_interval(**correction, reason="  Matched the study title  ")
    kept.refresh_from_db()
    assert (kept.source, kept.valid_to, kept.revision) == (correction["source"], day, 3)

    created, ended, corrected = interval_events()
    assert (created.actor, ended.actor, corrected.actor, kept.created_by) == (
        keeper,
        keeper,
        second_keeper,
        keeper,
    )
    assert (ended.reason, corrected.reason) == (
        "Replaced with a new interval",
        "Matched the study title",
    )
    assert created.after == ended.before and ended.after == corrected.before
    for snapshot in (created.after, ended.before, ended.after, corrected.before, corrected.after):
        assert (snapshot["low"], snapshot["high"]) == (LOW, HIGH)
    client.force_login(second_keeper)
    history = client.get(reverse("catalog:interval-detail", args=[kept.pk])).context["history"]
    assert history[-2]["changes"] == [("Ends on", "No end", day.isoformat())]
    assert history[-1]["changes"] == [("Source", SOURCE, correction["source"])]


def database_day():
    """PostgreSQL's own date, which its rules about ends read (RI-04): a faked Python clock is set
    on it, so the database and the service agree on which days are past."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_DATE")
        return cursor.fetchone()[0]


@pytest.fixture
def lab_day(settings, monkeypatch):
    # Changed for RI-04: 01:30 UTC on the database's date (was 2026-01-15), the day before in
    # New York.
    settings.TIME_ZONE = "America/New_York"
    utc_day = database_day()
    stamp = datetime(utc_day.year, utc_day.month, utc_day.day, 1, 30, tzinfo=UTC)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    return utc_day - timedelta(days=1)


def test_setting_an_end_today_uses_the_deployment_date(keeper, kept, lab_day):
    with timezone.override("UTC"):
        updated = update_interval(
            actor=keeper,
            interval_id=kept.pk,
            expected_revision=1,
            reason="Replacement",
            valid_to=lab_day,
        )
    assert updated.valid_to == lab_day


def test_interval_forms_use_the_deployment_date_under_an_active_thread_zone(add_interval, lab_day):
    ending_tomorrow = add_interval(valid_to=lab_day + timedelta(days=1))
    with timezone.override("UTC"):
        create_day = IntervalForm().fields["valid_from"].initial
        end_disabled = IntervalEditForm(interval=ending_tomorrow).fields["valid_to"].disabled
    assert (create_day, end_disabled) == (lab_day, False)


@pytest.mark.parametrize("already_ended", [False, True], ids=["backdate", "move-previous-end"])
def test_sql_cannot_rewrite_a_day_that_has_already_passed(add_interval, already_ended):
    local_day = timezone.localdate()
    start = local_day - timedelta(days=30)
    end = local_day - timedelta(days=20) if already_ended else None
    kept = add_interval(valid_from=start, valid_to=end)
    with pytest.raises(IntegrityError):
        sql(
            "UPDATE catalog_referenceinterval SET valid_to = %s WHERE id = %s",
            [local_day - timedelta(days=10), kept.pk],
        )


def test_sql_upsert_preserves_limit_precision(kept):
    upsert = """
        INSERT INTO catalog_referenceinterval (
            id, component_id, species_id, sex, age_from_unit, age_under_unit, low, high, unit_id,
            source, valid_from, is_demo, revision, created_at, created_by_id
        )
        SELECT id, component_id, species_id, sex, age_from_unit, age_under_unit, low, high, unit_id,
            %s, valid_from, is_demo, revision, created_at, created_by_id
        FROM catalog_referenceinterval WHERE id = %s
        ON CONFLICT (id) DO UPDATE SET
    """
    sql(upsert + "source = excluded.source", ["Corrected with upsert", kept.pk])
    with pytest.raises(IntegrityError, match="never change"):
        sql(upsert + "low = 0.5", ["Skipped", kept.pk])
    kept.refresh_from_db()
    assert (kept.source, str(kept.low)) == ("Corrected with upsert", LOW)


def test_sql_merge_preserves_limit_precision_and_cannot_delete(kept):
    merge = """
        MERGE INTO catalog_referenceinterval AS target
        USING (VALUES (%s)) AS incoming(id) ON target.id = incoming.id
        WHEN MATCHED THEN
    """
    sql(merge + "UPDATE SET source = 'Corrected with merge'", [kept.pk])
    with pytest.raises(IntegrityError, match="never change"):
        sql(merge + "UPDATE SET high = 2.25", [kept.pk])
    with pytest.raises(IntegrityError, match="never deleted"):
        sql(merge + "DELETE", [kept.pk])
    kept.refresh_from_db()
    assert (kept.source, str(kept.high)) == ("Corrected with merge", HIGH)


def test_limit_service_rejects_binary_float_before_saving(add_interval):
    with pytest.raises(TypeError, match="float"):
        add_interval(low=0.5)
    assert not ReferenceInterval.objects.exists()
    assert not interval_events().exists()


def test_direct_model_creation_refuses_binary_float(add_interval):
    # Ruled (RI-17): the services refuse a float; direct model creation is not an application
    # path. The service is the boundary, for a limit and for an age.
    for field in ({"low": 0.5}, {"high": 2.5}, {"age_from": 0.5, "age_from_unit": "years"}):
        with pytest.raises(TypeError, match="float"):
            add_interval(**field)
    assert not ReferenceInterval.objects.exists()


def test_a_western_thread_cannot_backdate_an_end(keeper, kept, lab_day):
    # At 01:30 UTC the deployment's date in Tokyo is already the 15th.
    from django.test import override_settings

    with override_settings(TIME_ZONE="Asia/Tokyo"), timezone.override("America/New_York"):
        with pytest.raises(ValidationError, match="today or later"):
            update_interval(
                actor=keeper,
                interval_id=kept.pk,
                expected_revision=1,
                valid_to=lab_day,
                reason="Synthetic correction",
            )
    kept.refresh_from_db()
    assert kept.valid_to is None


def test_stale_revision_detects_a_prior_direct_source_correction(keeper, kept):
    # Ruled (Q-01): every change goes through the services; a direct SQL update is not a
    # supported correction and does not advance the revision, so a service edit made from that
    # revision is not stale and is recorded with its reason.
    seen_revision = kept.revision
    ReferenceInterval.objects.filter(pk=kept.pk).update(source="Second laboratory citation")
    update_interval(
        actor=keeper,
        interval_id=kept.pk,
        expected_revision=seen_revision,
        source="First laboratory citation",
        reason="Based on the earlier record",
    )
    kept.refresh_from_db()
    assert (kept.source, kept.revision) == ("First laboratory citation", 2)
    event = interval_events().get(action="referenceinterval.updated")
    assert event.before["source"] == "Second laboratory citation"
