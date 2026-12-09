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

from .models import Flag, Judgement
from .values import flag as flag_of


class Judged(NamedTuple):
    """What a number was judged against and how (results.models.ValueFields' interval fields)."""

    collected_on: object  # datetime.date
    age_days: object  # Decimal or None
    judgement: str
    interval: object  # catalog.ReferenceInterval or None
    flag: str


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


def interval_for_line(component_id, *, subject, on, age_days):
    """The reference interval the catalog applies to a result of `component_id` for `subject` on
    day `on` at `age_days`, or None when none matches (catalog.selectors.interval_for)."""
    try:
        from catalog.selectors import interval_for
    except ImportError:  # reference intervals are not on this branch's base yet (removed then)
        return None
    return interval_for(
        component_id,
        species=subject.species_id,
        sex=subject.sex or None,
        age_days=age_days,
        breed=subject.breed_id,
        on=on,
    )


def judge(reading, *, component_id, unit_id, subject, collected_on):
    """Judge `reading` (results.values.Reading) for a line of `component_id` whose number is in
    `unit_id` (None for none), for `subject` collected on `collected_on`."""
    age_days = age_days_on(subject, collected_on)
    interval = interval_for_line(component_id, subject=subject, on=collected_on, age_days=age_days)
    if interval is None:
        return Judged(collected_on, age_days, Judgement.NO_INTERVAL, None, Flag.NONE)
    if interval.unit_id != unit_id:
        return Judged(collected_on, age_days, Judgement.OTHER_UNIT, interval, Flag.NONE)
    flag = flag_of(reading.number, reading.qualifier, low=interval.low, high=interval.high)
    return Judged(collected_on, age_days, Judgement.JUDGED, interval, flag)
