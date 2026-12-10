"""Independent review: typed service arguments, codes that differ, blank reasons."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from catalog.models import Test
from core.models import AuditEvent
from turnaround import services
from turnaround.models import Holiday, Target

pytestmark = pytest.mark.django_db

NBSP = " "


@pytest.mark.parametrize(
    "values",
    [
        {"weekdays": [True, 1]},
        {"weekdays": "01"},
        {"weekdays": [0, 7]},
        {"weekdays": []},
        {"weekdays": 3},
        {"weekdays": [0, 1], "expected_revision": True},
        {"weekdays": [0, 1], "expected_revision": "0"},
        {"weekdays": [0, 1], "reason": NBSP + "　"},
        {"weekdays": [0, 1], "reason": None},
    ],
)
def test_weekdays_refuse_untyped_or_blank_input(sup, values):
    values = {"expected_revision": 0, "reason": "Review", **values}
    with pytest.raises(ValidationError):
        services.save_weekdays(actor=sup, **values)
    assert not AuditEvent.objects.exists()


def test_weekdays_read_an_iterator_once(sup):
    week = services.save_weekdays(
        actor=sup, weekdays=(d for d in (0, 1, 2, 3, 4, 5)), expected_revision=0, reason="Review"
    )
    assert week.weekdays == (0, 1, 2, 3, 4, 5)


@pytest.mark.parametrize(
    "values",
    [
        {"day": datetime(2026, 12, 24, 9)},
        {"day": "2026-12-24"},
        {"name": NBSP},
        {"name": "x" * 121},
        {"name": 5},
        {"active": 1},
        {"is_demo": "yes"},
        {"holiday_id": True},
        {"holiday_id": "1"},
    ],
)
def test_holiday_refuses_untyped_input(sup, values):
    values = {"day": date(2026, 12, 24), "name": "Review closure", **values}
    with pytest.raises(ValidationError):
        services.save_holiday(actor=sup, **values)
    assert not Holiday.objects.exists()


def test_holiday_correction_needs_a_reason_and_keeps_who_and_why(sup):
    row = services.save_holiday(actor=sup, day=date(2026, 12, 24), name="Review closure")
    for reason in ("", NBSP, " \t"):
        with pytest.raises(ValidationError):
            services.save_holiday(
                actor=sup,
                holiday_id=row.pk,
                day=date(2026, 12, 25),
                name="Review closure",
                expected_revision=1,
                reason=reason,
            )
    services.save_holiday(
        actor=sup,
        holiday_id=row.pk,
        day=date(2026, 12, 25),
        name="Review closure",
        expected_revision=1,
        reason="Moved by a day",
    )
    event = AuditEvent.objects.get(action="turnaround.holiday_saved", reason="Moved by a day")
    assert event.before["day"] == "2026-12-24" and event.after["day"] == "2026-12-25"
    assert event.actor == sup and event.reason == "Moved by a day"


@pytest.mark.parametrize(
    "value", [True, Decimal("2"), 2.0, "2", -1, 32768], ids=lambda v: f"{type(v).__name__}-{v}"
)
def test_target_refuses_untyped_days(sup, chem, value):
    with pytest.raises(ValidationError):
        services.save_target(actor=sup, test_code="CHEM", business_days=value, expected_revision=0)


def test_target_codes_unknown_case_and_retired(sup, chem, titre):
    with pytest.raises(ValidationError):
        services.save_target(actor=sup, test_code="NOPE", business_days=1, expected_revision=0)
    with pytest.raises(ValidationError):
        services.save_target(actor=sup, test_code=NBSP, business_days=1, expected_revision=0)
    saved = services.save_target(
        actor=sup, test_code=" chem ", business_days=2, expected_revision=0
    )
    assert saved.test_id == "CHEM"
    Test.objects.filter(pk=titre.pk).update(is_active=False)
    services.save_target(actor=sup, test_code="TITRE", business_days=4, expected_revision=0)
    with pytest.raises(ValidationError):
        services.save_target(
            actor=sup,
            test_code="TITRE",
            business_days=5,
            expected_revision=1,
            reason=NBSP,
        )
    assert Target.objects.get(test_id="TITRE").business_days == 4
