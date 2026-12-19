"""Which reference interval a numeric result is judged against, and how.

The one place this app asks the catalog (catalog.selectors.interval_for), with the subject as the
accession copied it (its species, sex, breed and the basis of its age, not the animal as its record
reads today) and the day the specimen answers for its collection (its own date, or the
accession's). The age is worked out on that day from the copied basis by animals.vocabulary.age_at,
the rule every age uses; an age that cannot be known (no date of birth or estimate, or a day before
the basis begins) is None, and the catalog then matches only intervals without an age range.

Units. The number is in the unit the order's test revision gives its component. An interval keeps
the unit its limits are in. When the two differ (the component's unit was changed after the order
was placed), the number is not compared: the result keeps the interval it found with the judgement
"in another unit" and no flag, never a comparison across units. A component without a unit is
compared with an interval without a unit.

The caller holds the component FOR SHARE (step 3 of the catalog's lock order) while it asks, so an
interval added or ended for the component (which holds it FOR NO KEY UPDATE) is decided before or
after this reading, never during it; interval rows themselves are not locked: their limits, unit
and subject never change once saved.
"""

from typing import NamedTuple

from animals.vocabulary import age_at
from catalog.models import ResultKind
from catalog.selectors import interval_for

from .models import Flag, Judgement
from .values import flag as flag_of


class Judged(NamedTuple):
    """What a number was judged against and how (results.models.ValueFields' interval fields)."""

    collected_on: object  # datetime.date
    age_days: object  # Decimal or None
    judgement: str
    interval: object  # catalog.ReferenceInterval or None
    flag: str
    critical_flag: str = Flag.NONE


def age_on(subject, day):
    """The subject's age on `day` from the basis the accession copied (animals.vocabulary.Age:
    days and whether estimated), or None."""
    return age_at(
        day,
        birth_date=subject.birth_date,
        estimated_value=subject.estimated_age_value,
        estimated_unit=subject.estimated_age_unit,
        estimated_on=subject.estimated_age_given_on,
    )


def age_days_on(subject, day):
    """The subject's age in days on `day` from the basis the accession copied, or None."""
    age = age_on(subject, day)
    return None if age is None else age.days


class Inputs(NamedTuple):
    """What a number's judgement is decided from besides the number and its line: the subject's
    species, sex and breed as the accession copied them, the collection day the specimen answers
    for, and the age on that day from the copied basis."""

    species: int
    sex: str | None
    breed: int | None
    on: object  # datetime.date
    age_days: object  # Decimal or None


def judgement_inputs(subject, collected_on):
    """The Inputs of judging a number for `subject` collected on `collected_on`: the one source of
    judge() and of the rule that keeps a reviewed order's inputs (order_judgement_inputs)."""
    return Inputs(
        species=subject.species_id,
        sex=subject.sex or None,
        breed=subject.breed_id,
        on=collected_on,
        age_days=age_days_on(subject, collected_on),
    )


def order_judgement_inputs(order):
    """The Inputs every number of `order` (with its specimen and subject) is judged from, as the
    records read now: the day is the specimen's collection day (its own, its received ancestor's,
    or the accession's), as results.services.save_results gives judge(). While the order is
    reviewed, a correction that would change them is refused (accessions.orders.
    refuse_changing_what_was_reviewed; this function is registered there by results.apps)."""
    specimen = order.specimen
    return judgement_inputs(specimen.subject, specimen.collection_date)


def interval_for_line(component_id, inputs):
    """The reference interval the catalog applies to a result of `component_id` judged from
    `inputs` (Inputs), or None when none matches (catalog.selectors.interval_for)."""
    return interval_for(
        component_id,
        species=inputs.species,
        sex=inputs.sex,
        age_days=inputs.age_days,
        breed=inputs.breed,
        on=inputs.on,
    )


def judge(reading, *, component_id, unit_id, subject, collected_on):
    """Judge `reading` (results.values.Reading) for a line of `component_id` whose number is in
    `unit_id` (None for none), for `subject` collected on `collected_on`."""
    if subject.is_pool:
        # External pool records carry no individual reference interval or flag.
        return Judged(collected_on, None, Judgement.NO_INTERVAL, None, Flag.NONE)
    inputs = judgement_inputs(subject, collected_on)
    age_days = inputs.age_days
    interval = interval_for_line(component_id, inputs)
    if interval is None:
        return Judged(collected_on, age_days, Judgement.NO_INTERVAL, None, Flag.NONE)
    if interval.unit_id != unit_id:
        return Judged(collected_on, age_days, Judgement.OTHER_UNIT, interval, Flag.NONE)
    flag = flag_of(reading.number, reading.qualifier, low=interval.low, high=interval.high)
    critical = flag_of(
        reading.number,
        reading.qualifier,
        low=interval.critical_low,
        high=interval.critical_high,
    )
    return Judged(collected_on, age_days, Judgement.JUDGED, interval, flag, critical)


# Far outside: the values result entry asks the person to confirm before they are saved. A preview
# only (results.views.enter): the saved flag and interval are still decided by judge() on save.


def far_limits(interval):
    """The limits beyond which a number lies far outside `interval` (a catalog
    ReferenceInterval), as (low, high), either None: on each side the interval's critical limit
    where the laboratory set one; otherwise half its low limit and twice its high limit. A limit at
    or below zero gives no far limit on that side."""
    low, high = interval.critical_low, interval.critical_high
    if low is None and interval.low is not None and interval.low > 0:
        low = interval.low / 2
    if high is None and interval.high is not None and interval.high > 0:
        high = interval.high * 2
    return low, high


def is_far_outside(reading, interval, unit_id):
    """Whether `reading` (results.values.Reading) of a line whose number is in `unit_id` lies far
    outside `interval` (None: no interval, never far), by what the value says for certain, as its
    flag is (results.values.flag). A number in another unit than the interval is not compared."""
    if interval is None or interval.unit_id != unit_id:
        return False
    low, high = far_limits(interval)
    return flag_of(reading.number, reading.qualifier, low=low, high=high) != Flag.NONE


def entry_intervals(order, lines):
    """Each numeric line's interval as a save of `order` would find it now: component id to the
    catalog ReferenceInterval, or None when none matches. Calculated lines are left out, and a
    pool has none (its result carries no individual interval)."""
    if order.specimen.subject.is_pool:
        return {}
    inputs = order_judgement_inputs(order)
    return {
        line.component.component_id: interval_for_line(line.component.component_id, inputs)
        for line in lines
        if line.component.kind == ResultKind.NUMERIC and not line.component.calculation
    }
