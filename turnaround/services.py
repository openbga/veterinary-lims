"""Calendar and target changes, with the audit event in the same transaction.

Lock order: acting account and its role grants, then either the calendar advisory lock
(weekdays and holidays) or the catalog test row (target). Finally hold the configuration row
FOR UPDATE. A calendar can be at its default without a row and two holidays can be corrected
onto the same day, so calendar writers share one lock even for the first change.
A test's code is immutable. Holding the test also serializes creation of its first target.
"""

from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction

from accounts.acting import hold_actor
from animals.services import normalise_code
from catalog.models import Test
from core.audit import record_event
from core.blank_text import is_blank
from core.constraints import save_unique
from core.preferences import WRITABLE_ISOLATION

from .models import MAX_BUSINESS_DAYS, Holiday, Target, WorkingWeek
from .permissions import require_manager, require_reader

CALENDAR_LOCK = 19563
CHANGED = "This setting changed. Review the current value and save again."
NO_CHANGE = "Change at least one detail before saving."


def _manager(actor):
    require_manager(actor)
    current = hold_actor(actor)
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require_manager(current)
    with connection.cursor() as cursor:
        cursor.execute("SHOW transaction_isolation")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Turnaround settings are saved only at READ COMMITTED isolation.")
    return current


def _lock_calendar():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, 1)", [CALENDAR_LOCK])


def working_week(actor):
    """The current week, including the default on a fresh installation."""
    require_reader(actor)
    return WorkingWeek.objects.filter(pk=1).first() or WorkingWeek(pk=1, revision=0)


def _check_revision(actual, expected):
    if type(expected) is not int or expected < 0:
        raise ValidationError("The original revision must be a nonnegative whole number.")
    if actual != expected:
        raise ValidationError(CHANGED)


def _reason(value, *, required):
    if not isinstance(value, str) or "\x00" in value:
        raise ValidationError({"reason": "Give a reason in words."})
    if required and is_blank(value):
        raise ValidationError({"reason": "A reason is required."})
    return value.strip()


@transaction.atomic
def save_weekdays(*, actor, weekdays, expected_revision, reason):
    actor = _manager(actor)
    _lock_calendar()
    week = WorkingWeek.objects.select_for_update().filter(pk=1).first()
    if week is None:
        week = WorkingWeek(pk=1, revision=0)
    _check_revision(week.revision, expected_revision)
    reason = _reason(reason, required=True)
    try:
        days = tuple(weekdays)
    except TypeError:
        days = ()
    if not days or any(type(day) is not int or day not in range(7) for day in days):
        raise ValidationError({"weekdays": "Choose at least one working weekday from the list."})
    mask = sum(1 << day for day in set(days))
    if mask == week.mask:
        raise ValidationError(NO_CHANGE)
    before = {"weekdays": list(week.weekdays), "revision": week.revision}
    week.mask = mask
    week.revision += 1
    week.save()
    record_event(
        actor=actor,
        action="turnaround.weekdays_changed",
        obj=week,
        before=before,
        after={"weekdays": list(week.weekdays), "revision": week.revision},
        reason=reason,
    )
    return week


def _holiday_state(holiday):
    return {
        "day": holiday.day.isoformat(),
        "name": holiday.name,
        "active": holiday.active,
        "is_demo": holiday.is_demo,
        "revision": holiday.revision,
    }


@transaction.atomic
def save_holiday(
    *, actor, day, name, holiday_id=None, active=True, expected_revision=0, reason="", is_demo=False
):
    actor = _manager(actor)
    _lock_calendar()
    if type(day) is not date:
        raise ValidationError({"day": "Give the holiday date."})
    if not isinstance(name, str) or "\x00" in name or is_blank(name) or len(name.strip()) > 120:
        raise ValidationError({"name": "Give a holiday name of up to 120 characters."})
    if type(active) is not bool or type(is_demo) is not bool:
        raise ValidationError("Use a true or false value for the holiday flags.")
    if holiday_id is not None and (type(holiday_id) is not int or holiday_id <= 0):
        raise ValidationError("Choose a holiday from the calendar.")
    if holiday_id is None:
        holiday = Holiday(is_demo=is_demo, revision=0)
        before = {}
    else:
        holiday = Holiday.objects.select_for_update().filter(pk=holiday_id).first()
        if holiday is None:
            raise ValidationError("Choose a holiday from the calendar.")
        before = _holiday_state(holiday)
    _check_revision(holiday.revision, expected_revision)
    reason = _reason(reason, required=holiday_id is not None)
    holiday.day, holiday.name, holiday.active = day, name.strip(), active
    if _holiday_state(holiday) == before:
        raise ValidationError(NO_CHANGE)
    if active and Holiday.objects.exclude(pk=holiday.pk).filter(day=day, active=True).exists():
        raise ValidationError({"day": "An active holiday already uses this date."})
    holiday.revision += 1
    save_unique(holiday)
    record_event(
        actor=actor,
        action="turnaround.holiday_saved",
        obj=holiday,
        before=before,
        after=_holiday_state(holiday),
        reason=reason,
    )
    return holiday


@transaction.atomic
def save_target(*, actor, test_code, business_days, expected_revision, reason="", is_demo=False):
    actor = _manager(actor)
    if not isinstance(test_code, str):
        raise ValidationError({"test_code": "Choose a catalog test."})
    try:
        code = Test._meta.get_field("code").clean(normalise_code(test_code), None)
    except ValidationError as exc:
        raise ValidationError({"test_code": exc}) from exc
    if business_days is not None and (
        type(business_days) is not int or not 0 <= business_days <= MAX_BUSINESS_DAYS
    ):
        raise ValidationError(
            {"business_days": f"Use a whole number from 0 to {MAX_BUSINESS_DAYS} or leave blank."}
        )
    if type(is_demo) is not bool:
        raise ValidationError("Use a true or false value for the demonstration flag.")
    test = (
        Test.objects.select_for_update(no_key=True)
        .filter(code=code)
        .only("code", "is_active")
        .first()
    )
    if test is None:
        raise ValidationError({"test_code": "Choose an existing catalog test."})
    if is_demo and not test.is_active:
        raise ValidationError("A demonstration target needs an active test.")
    target = Target.objects.select_for_update().filter(test=test).first()
    current = target.revision if target else 0
    _check_revision(current, expected_revision)
    reason = _reason(reason, required=target is not None)
    if target is None:
        target = Target(test=test, is_demo=is_demo, revision=0)
    if target.business_days == business_days:
        raise ValidationError(NO_CHANGE)
    before = (
        {
            "test_code": test.code,
            "business_days": target.business_days,
            "is_demo": target.is_demo,
            "revision": current,
        }
        if current
        else {}
    )
    target.business_days = business_days
    target.revision += 1
    save_unique(target)
    record_event(
        actor=actor,
        action="turnaround.target_saved",
        obj=target,
        before=before,
        after={
            "test_code": test.code,
            "business_days": business_days,
            "is_demo": target.is_demo,
            "revision": target.revision,
        },
        reason=reason,
    )
    return target
