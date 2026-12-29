"""Set up a control material of a test and the ranges the laboratory sets for its numeric lines.

Who: supervisors (catalog.permissions.KEEPER_ROLES; the admin role does this work too). Every staff
role reads materials. A change after creation names the revision the person saw, takes the next
one and records why; the audit event keeps the ranges before and after. A reading already taken
keeps the range it was judged against (runs.models.ControlReading).

What the form of a material can be refused for is worded there in the person's language
(runs.views); the other refusals guard callers that skip the form and are in English.

Locks: the acting account, the test FOR SHARE, then the material FOR UPDATE.
"""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils.translation import gettext_noop

from accounts.acting import hold_actors
from accounts.roles import has_role
from catalog.models import Component, ResultKind, Test
from catalog.permissions import KEEPER_ROLES
from core.audit import record_event
from jobs.locks import share_lock

from .models import (
    CONTROL_MAX,
    REASON_MAX,
    VALUE_DIGITS,
    VALUE_PLACES,
    ControlMaterial,
    ControlRange,
)
from .services import _key, _require, _text

STALE = gettext_noop(
    "This control material changed. Nothing was saved. Check it before trying again."
)
NAME_TAKEN = gettext_noop("Another control material of this test has this name.")
NOTHING_CHANGED = gettext_noop("Nothing changed.")
TEST_RETIRED = gettext_noop("Choose an active test.")
# The form that records control values shows these two as well, in English.
NOT_A_NUMBER = gettext_noop("Enter a number, such as 4.2.")
TOO_MANY_DIGITS = gettext_noop(
    "Use at most %(whole)d digits before the point and %(places)d after it."
)
HIGHEST_BELOW = gettext_noop("The highest value cannot be below the lowest.")


def numeric_lines(test_id):
    """The active numeric lines of a test, in print order: the lines a control's range is for."""
    return Component.objects.filter(
        test_id=test_id, kind=ResultKind.NUMERIC, is_active=True
    ).order_by("order", "code", "pk")


def number(text, field):
    """A control value or limit typed as text: an exact Decimal, or None when left blank."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise ValidationError({field: "Enter a number."})
    text = text.strip()
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = None
    if value is None or not value.is_finite() or text.lower().count("e"):
        raise ValidationError({field: NOT_A_NUMBER})
    places = max(-value.as_tuple().exponent, 0)
    whole = len(str(abs(value)).split(".")[0].lstrip("0"))
    if places > VALUE_PLACES or whole > VALUE_DIGITS - VALUE_PLACES:
        most = {"whole": VALUE_DIGITS - VALUE_PLACES, "places": VALUE_PLACES}
        raise ValidationError({field: ValidationError(TOO_MANY_DIGITS, params=most)})
    return value


def _keeper(actor):
    _require(actor)
    (current,) = hold_actors([actor])
    if current is None or not has_role(current, *KEEPER_ROLES):
        raise PermissionDenied("Your role does not permit this action.")
    return current


def _ranges(test_id, ranges):
    """{component id: (low, high)} for the test's numeric lines given; blank lines are left out."""
    if not isinstance(ranges, dict):
        raise ValidationError("Enter the ranges.")
    lines = {line.pk: line for line in numeric_lines(test_id)}
    found, errors = {}, {}
    for pk, limits in ranges.items():
        if type(pk) is not int or pk not in lines or not isinstance(limits, tuple | list):
            raise ValidationError(STALE)
        low_text, high_text = limits
        try:
            low = number(low_text, f"low_{pk}")
            high = number(high_text, f"high_{pk}")
        except ValidationError as exc:
            errors.update(exc.error_dict)
            continue
        if low is not None and high is not None and low > high:
            errors[f"high_{pk}"] = HIGHEST_BELOW
        elif low is not None or high is not None:
            found[pk] = (low, high)
    if errors:
        raise ValidationError(errors)
    return found


def _shown(ranges):
    return {
        str(pk): [None if v is None else str(v) for v in limits]
        for pk, limits in sorted(ranges.items())
    }


def _same(one, other):
    return {pk: tuple(v and v.normalize() for v in lim) for pk, lim in one.items()} == {
        pk: tuple(v and v.normalize() for v in lim) for pk, lim in other.items()
    }


@transaction.atomic
def create_material(*, actor, test_id, name, ranges):
    current = _keeper(actor)
    share_lock(Test, [_key(test_id, "test")])
    test = Test.objects.filter(pk=test_id, is_active=True).first()
    if test is None:
        raise ValidationError({"test": TEST_RETIRED})
    name = _text(name, "name", CONTROL_MAX, label="the control material's name")
    limits = _ranges(test.pk, ranges)
    material = ControlMaterial(test=test, name=name, created_by=current)
    try:
        with transaction.atomic():
            material.save()
    except IntegrityError as error:
        raise ValidationError({"name": NAME_TAKEN}) from error
    ControlRange.objects.bulk_create(
        ControlRange(material=material, component_id=pk, low=low, high=high)
        for pk, (low, high) in limits.items()
    )
    record_event(
        actor=current,
        action="controlmaterial.created",
        obj=material,
        after={"test": test.pk, "name": name, "ranges": _shown(limits)},
    )
    return material


@transaction.atomic
def change_material(*, actor, material_id, expected_revision, name, is_active, ranges, reason):
    """Rename, retire or bring back a material and set its ranges, with a reason. An active line
    left blank has no range from now on; a line retired since, which the form does not offer,
    keeps its range. The history keeps the ranges before and after."""
    current = _keeper(actor)
    test_id = (
        ControlMaterial.objects.filter(pk=_key(material_id))
        .values_list("test_id", flat=True)
        .first()
    )
    if test_id is None or type(expected_revision) is not int:
        raise ValidationError(STALE)
    share_lock(Test, [test_id])
    material = ControlMaterial.objects.select_for_update().get(pk=material_id)
    if material.revision != expected_revision:
        raise ValidationError(STALE)
    if type(is_active) is not bool:
        raise ValidationError({"is_active": "Say yes or no."})
    name = _text(name, "name", CONTROL_MAX, label="the control material's name")
    limits = _ranges(material.test_id, ranges)
    reason = _text(reason, "reason", REASON_MAX, label="a reason")
    before = {"name": material.name, "is_active": material.is_active}
    kept = {row.component_id: row for row in material.ranges.select_for_update().order_by("pk")}
    earlier = {pk: (row.low, row.high) for pk, row in kept.items()}
    # Only the test's active numeric lines, the ones `ranges` is for, change. The range of a line
    # retired since stays as it is.
    active = set(numeric_lines(material.test_id).values_list("pk", flat=True))
    after = {**{pk: lim for pk, lim in earlier.items() if pk not in active}, **limits}
    if before == {"name": name, "is_active": is_active} and _same(earlier, after):
        raise ValidationError(NOTHING_CHANGED)
    material.name, material.is_active = name, is_active
    material.revision += 1
    try:
        with transaction.atomic():
            material.save(update_fields=["name", "is_active", "revision"])
    except IntegrityError as error:
        raise ValidationError({"name": NAME_TAKEN}) from error
    for pk, (low, high) in limits.items():
        row = kept.get(pk)
        if row is None:
            ControlRange.objects.create(material=material, component_id=pk, low=low, high=high)
        elif not _same({pk: (row.low, row.high)}, {pk: (low, high)}):
            row.low, row.high = low, high
            row.save(update_fields=["low", "high"])
    ControlRange.objects.filter(material=material, component_id__in=active - set(limits)).delete()
    record_event(
        actor=current,
        action="controlmaterial.changed",
        obj=material,
        before={**before, "ranges": _shown(earlier)},
        after={"name": name, "is_active": is_active, "ranges": _shown(after)},
        reason=reason,
    )
    return material


def ranges_of(material_ids):
    """{material id: {component id: ControlRange}} for the materials given."""
    found = {}
    for row in ControlRange.objects.filter(material_id__in=material_ids):
        found.setdefault(row.material_id, {})[row.component_id] = row
    return found
