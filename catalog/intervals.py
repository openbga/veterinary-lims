"""Reference intervals: which one applies to a subject, and the changes a supervisor makes.

Matching. An interval matches a subject (an animal's species, sex, age in days and breed, on a
day) when all of these hold:

- its component and species are the subject's;
- it is in use that day: `valid_from` <= day, and day < `valid_to` when it has an end (the end is
  the first day it no longer applies);
- sex: an interval with no sex matches every subject. Male matches male and castrated male,
  Female matches female and spayed female; Castrated male and Spayed female match only those.
  A subject whose sex is unknown (None, "" or Sex.UNKNOWN) matches only intervals with no sex;
- age: an interval with no age range matches every subject. One with a range matches a subject
  whose age in days is at least its lower age (when given) and below its upper age (when given).
  A subject whose age is unknown (None) matches only intervals with no age range;
- breed: an interval with no breed matches every subject. One with a breed matches only a subject
  of that breed; a subject whose breed is unknown (None) matches only intervals with no breed.

Specificity. Of the intervals that match, the most specific applies. Specificity is the tuple
(breed given, age range given, sex level) compared in that order, where the sex level is 0 for no
sex, 1 for Male or Female and 2 for Castrated male or Spayed female. So a breed's interval beats
any interval without a breed, whatever else that one sets; among intervals alike in breed, one
with an age range beats one without; and among those alike in both, the sex decides. The order is
total over the twelve combinations: two intervals that match one subject either differ in
specificity, and the higher applies, or are alike, and then they would match that subject equally.

Equal matches. Two intervals of a component and species are refused together when some subject on
some day would be matched by both with equal specificity: the same sex value (or both none), the
same breed (or both none), both without an age range or both with ranges that overlap, and days in
use that overlap. The check runs when an interval is added or its end is moved, holding the
component's row (FOR NO KEY UPDATE), and the database repeats it under the same lock (migration
0006), so two supervisors saving such a pair at once are decided one after the other.

Changes. What an interval applies to, its limits, unit and first day never change once saved:
only its source text can be corrected and its end given. An end is the first day it no longer
applies, today or later, never earlier: what applied on a day already past stays as it was.
Nothing deletes an interval, so ending is the only way one stops applying, and a result that
names one always finds it. Each change is audited in its transaction.

Lock order: the catalog's one order (catalog.lab_tests; docs/architecture.md), never going back
up it. create_interval: the acting account, then the component (step 3, FOR NO KEY UPDATE), then
the intervals of that component and species it compares with (step 4, ascending id, FOR SHARE),
then the species, the breed and the component's unit FOR SHARE (step 5, in that order), each
once. update_interval: the acting account, the component (3), then that component's intervals of
the interval's species, ascending id, FOR NO KEY UPDATE (4); it takes nothing at step 5.
check_unit_change runs inside catalog.lab_tests.update_component, which holds the component; it
only reads intervals. The database's equal-match trigger takes the component first as well.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from animals.models import Breed, Species
from animals.vocabulary import DAYS_PER_UNIT, NEUTERED_SEXES, AgeUnit, Sex, sex_choices
from core.audit import record_event, snapshot
from core.blank_text import WHITESPACE
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from .interval_models import (
    AGE_DECIMALS,
    AGE_WHOLE_DIGITS,
    LIMIT_DECIMALS,
    LIMIT_WHOLE_DIGITS,
    IntervalSex,
    ReferenceInterval,
)
from .models import Component, ResultKind, Unit
from .permissions import require_catalog_keeper
from .services import NO_CHANGE, _held_keeper, _reason

# What an interval with no breed, age range or sex reads as.
EVERY_SEX = "Every sex"
EVERY_AGE = "Every age"
EVERY_BREED = "Every breed"

# Which subject sexes each interval sex matches.
SEX_MATCHES = {
    "": None,  # every subject
    IntervalSex.MALE: {Sex.MALE, Sex.MALE_CASTRATED},
    IntervalSex.FEMALE: {Sex.FEMALE, Sex.FEMALE_SPAYED},
    IntervalSex.MALE_CASTRATED: {Sex.MALE_CASTRATED},
    IntervalSex.FEMALE_SPAYED: {Sex.FEMALE_SPAYED},
}
SEX_LEVEL = {
    "": 0,
    IntervalSex.MALE: 1,
    IntervalSex.FEMALE: 1,
    IntervalSex.MALE_CASTRATED: 2,
    IntervalSex.FEMALE_SPAYED: 2,
}

INTERVAL_CHANGED = "This interval changed. Reload and review the current record."
CONFLICT = (
    "Another interval already applies to the same animals on some of the same days, and is as "
    "specific as this one: {other}. End it first, or narrow this one by sex, age, breed or dates."
)
NOT_NUMERIC = "Reference intervals are kept for numeric components only."
COMPONENT_RETIRED = "This component is retired. Choose an active one."
TEST_RETIRED = "This component's test is retired. Choose a component of an active test."
NOT_OFFERED = "{test} is not offered for {species}."
SPECIES_RETIRED = "{species} is retired. Choose an active species."
BREED_RETIRED = "{breed} is retired. Choose an active breed, or none."
BREED_OF_OTHER = "Choose a breed of {species}, or none."
NEEDS_LIMIT = "Give a low limit, a high limit or both."
LOW_ABOVE_HIGH = "The low limit cannot be above the high limit."
AGE_ORDER = "The upper age must be above the lower age."
AGE_EVERY = "An age range from 0 with no upper age covers every known age. Leave both ages empty."
AGE_UNIT = "Choose the unit of this age."
ENDS_BEFORE = "The end must be after the first day in use."
END_PAST = "An end is today or later: what applied on a day already past stays as it was."
END_BEFORE_START = "The end cannot be before the first day in use ({day})."
ALREADY_ENDED = "This interval has ended. Its end no longer changes."
END_REMOVED = "An end, once given, is never removed."
FIXED = (
    "What an interval applies to, its limits, unit and first day never change once saved. End it "
    "and add another."
)
UPDATE_FIELDS = ("source", "valid_to")
UNIT_IN_USE = (
    "This component has reference intervals that have not ended. End them, as of today at the "
    "latest, before changing its unit, then add intervals in the new unit."
)
UNIT_ENDED_LATELY = (
    "One of this component's reference intervals ended within the last day. Its unit can change "
    "from tomorrow, once the end has been reached in every time zone."
)
SOURCE_MAX = ReferenceInterval._meta.get_field("source").max_length
UNIT_CHANGED = (
    "This component's unit is now {unit}, not the one shown when the form was opened. Check the "
    "limits are in {unit}, choose the component again and save."
)
AGE_WITHOUT_AMOUNT = "Give the age for this unit, or clear the unit."
END_NEAR = (
    "This end is within a day of the database's date, so it may already have been reached in "
    "another time zone and can no longer be moved. Leave it as it is."
)
ISOLATION = (
    "Reference intervals are saved only at READ COMMITTED isolation: at a stricter level the "
    "check for an interval that would match the same animals reads a snapshot taken before the "
    "component's lock, and could miss one saved meanwhile."
)
DEMO_MARK = "Demonstration values"
END_TOO_EARLY = (
    "The database's date is ahead of the laboratory's, and an end is not set earlier than the "
    "database's yesterday. Choose a later day."
)


@dataclass(frozen=True)
class UnitShown:
    """The unit wording a person saw beside the limits they typed: the unit record (`unit_id`)
    and the revision of its wording as shown (a corrected symbol or UCUM code advances it), or
    no unit (`UnitShown(None)`). A claim for a unit is complete or it is not a claim: it always
    carries the revision. The component is named by the caller; the claim is true for any
    component in that unit wording."""

    unit_id: int | None
    revision: int | None = None


NO_UNIT = UnitShown(None)
# The code of the refusal a claim that is not the unit as it now stands gets: the add page draws
# the form again with the current claim, so the person, now told, can save again.
UNIT_CHANGED_CODE = "unit_changed"


@dataclass(frozen=True)
class UnitWritten:
    """The unit a file's limits were written for, by the symbol a report prints (the
    demonstration seed's)."""

    symbol: str | None


class _Unclaimed:
    def __repr__(self):
        return "UNCLAIMED"


# create_interval's unit_shown for a caller that has no unit to claim, said by name. Only tests'
# own factories use it (catalog/tests/test_interval_claims.py checks the application never does).
UNCLAIMED = _Unclaimed()


def today():
    """The laboratory's day now: the date in the deployment's TIME_ZONE setting, whatever zone
    is active on the thread. Every default, end check and "has it ended" decision of reference
    intervals reads it."""
    return timezone.now().astimezone(ZoneInfo(settings.TIME_ZONE)).date()


def _require_read_committed():
    """Refuse the change at an isolation stricter than READ COMMITTED (core.preferences'
    rule): the equal-match check reads under the component's lock, which is sound only when
    each statement sees what the previous holder committed. The database refuses the same
    (migration 0006)."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(ISOLATION)


# Matching


def _subject_sex(sex):
    return None if sex in (None, "", Sex.UNKNOWN) else sex


def _age(age_days):
    if age_days is None:
        return None
    if isinstance(age_days, float):
        raise TypeError("Give an age in days as a Decimal or an int, never a float.")
    age = Decimal(age_days)
    if not age.is_finite() or age < 0:
        raise ValueError("An age in days is a number of zero or more.")
    return age


def specificity(interval):
    """The interval's place in the order of specificity: (breed given, age range given, sex
    level). A higher tuple is more specific."""
    return (
        interval.breed_id is not None,
        has_age_range(interval),
        SEX_LEVEL[interval.sex],
    )


def has_age_range(interval):
    return interval.age_from_days is not None or interval.age_under_days is not None


def in_use_on(interval, day):
    return interval.valid_from <= day and (interval.valid_to is None or day < interval.valid_to)


def sex_matches(interval_sex, subject_sex):
    allowed = SEX_MATCHES[interval_sex]
    subject_sex = _subject_sex(subject_sex)
    return allowed is None or (subject_sex is not None and subject_sex in allowed)


def age_matches(interval, age_days):
    if not has_age_range(interval):
        return True
    if age_days is None:
        return False
    low, high = interval.age_from_days, interval.age_under_days
    return (low is None or low <= age_days) and (high is None or age_days < high)


def matches(interval, *, species, sex, age_days, breed, on):
    """Whether `interval` matches the subject on day `on` (its component is the caller's)."""
    age_days = _age(age_days)
    return (
        interval.species_id == _id(species)
        and in_use_on(interval, on)
        and sex_matches(interval.sex, sex)
        and age_matches(interval, age_days)
        and (interval.breed_id is None or interval.breed_id == _id(breed))
    )


def _date(value):
    return value if isinstance(value, date) else date.fromisoformat(value)


def _id(record):
    return getattr(record, "pk", record)


def _ranked(component, *, species, sex, age_days, breed, on):
    if not isinstance(on, date) or isinstance(on, datetime):  # a datetime is not a day
        raise TypeError("Give the day as a date.")
    candidates = (
        ReferenceInterval.objects.filter(
            component_id=_id(component), species_id=_id(species), valid_from__lte=on
        )
        .exclude(valid_to__lte=on)
        .select_related("unit", "breed", "species")
    )
    found = [
        interval
        for interval in candidates
        if matches(interval, species=species, sex=sex, age_days=age_days, breed=breed, on=on)
    ]
    # Most specific first. Two alike are refused when saved; were the rule ever bypassed, the one
    # that started last, then the newest, comes first, so the answer is still one interval.
    found.sort(key=lambda i: (specificity(i), i.valid_from, i.pk), reverse=True)
    return found


def interval_for(component, *, species, sex=None, age_days=None, breed=None, on):
    """The reference interval that applies to a result of `component` (a Component or its id)
    for a subject of `species`, `sex` (an animals.vocabulary.Sex value; None, "" or unknown when
    not known), `age_days` (a Decimal or int number of days at collection, from
    animals.vocabulary.age_in_days; None when not known) and `breed` (a Breed, its id or None),
    on day `on` (a date: the collection date). None when no interval matches. The rule is this
    module's docstring; the preview page shows the same answer (applicable_intervals)."""
    found = _ranked(component, species=species, sex=sex, age_days=age_days, breed=breed, on=on)
    return found[0] if found else None


def applicable_intervals(component, *, species, sex=None, age_days=None, breed=None, on):
    """Every interval of `component` that matches the subject, most specific first: the first is
    interval_for's answer, the rest are what it was preferred to."""
    return _ranked(component, species=species, sex=sex, age_days=age_days, breed=breed, on=on)


def _ages_overlap(a, b):
    a_range, b_range = has_age_range(a), has_age_range(b)
    if a_range != b_range:
        return False
    if not a_range:
        return True
    a_low, b_low = a.age_from_days or 0, b.age_from_days or 0
    return (b.age_under_days is None or a_low < b.age_under_days) and (
        a.age_under_days is None or b_low < a.age_under_days
    )


def _never_in_use(interval):
    return interval.valid_to is not None and interval.valid_to <= interval.valid_from


def _days_overlap(a, b):
    if _never_in_use(a) or _never_in_use(b):
        return False
    return (b.valid_to is None or a.valid_from < b.valid_to) and (
        a.valid_to is None or b.valid_from < a.valid_to
    )


def conflicts(a, b):
    """Whether some subject on some day would be matched by both `a` and `b` with equal
    specificity."""
    return (
        a.pk != b.pk
        and a.component_id == b.component_id
        and a.species_id == b.species_id
        and a.sex == b.sex
        and a.breed_id == b.breed_id
        and _ages_overlap(a, b)
        and _days_overlap(a, b)
    )


# What an interval reads as


def _amount(days, unit):
    amount = (days / DAYS_PER_UNIT[unit]).normalize()
    # normalize() writes 100 as 1E+2.
    return f"{amount:f}"


def _age_label(days, unit):
    amount = _amount(days, unit)
    label = AgeUnit(unit).label.lower()
    return f"{amount} {label[:-1] if amount == '1' else label}"


def age_range_label(interval):
    """The age range as staff typed it: "6 months to under 1 year", "From 7 years",
    "Under 6 months", or "Every age"."""
    low, high = interval.age_from_days, interval.age_under_days
    if low is None and high is None:
        return EVERY_AGE
    if high is None:
        return f"From {_age_label(low, interval.age_from_unit)}"
    if low is None:
        return f"Under {_age_label(high, interval.age_under_unit)}"
    return (
        f"{_age_label(low, interval.age_from_unit)} to under "
        f"{_age_label(high, interval.age_under_unit)}"
    )


def age_amount(interval, which):
    """The amount staff typed for the lower ("from") or upper ("under") age, or None."""
    days = getattr(interval, f"age_{which}_days")
    if days is None:
        return None
    return _amount(days, getattr(interval, f"age_{which}_unit"))


def sex_label(interval):
    return IntervalSex(interval.sex).label if interval.sex else EVERY_SEX


def limits_label(interval):
    """The limits as typed, with the unit: "5.50 to 16.90 ×10³/µL", "Up to 1.4 mg/dL",
    "From 10 U/L"."""
    unit = f" {interval.unit.symbol}" if interval.unit_id else ""
    low, high = interval.low, interval.high
    if low is not None and high is not None:
        return f"{low} to {high}{unit}"
    if high is not None:
        return f"Up to {high}{unit}"
    return f"From {low}{unit}"


def critical_label(low, high, unit_symbol):
    """The two strict comparisons, using only the supplied limits and unit."""
    parts = []
    if low is not None:
        parts.append(f"below {low:f}")
    if high is not None:
        parts.append(f"above {high:f}")
    if not parts:
        return ""
    return f"Critical {' or '.join(parts)} {unit_symbol}".rstrip()


def subject_parts(interval):
    """What the interval narrows its species to: its sex, age range and breed, the ones it sets."""
    parts = []
    if interval.sex:
        parts.append(sex_label(interval))
    if has_age_range(interval):
        parts.append(age_range_label(interval))
    if interval.breed_id:
        parts.append(interval.breed.name)
    return parts


def subject_label(interval):
    """Who the interval is for: "Dog · Female, intact or spayed · 6 months to under 1 year ·
    Beagle"; the parts it does not set are left out."""
    return " · ".join([str(interval.species), *subject_parts(interval)])


def status(interval, day=None):
    """("scheduled" | "in_use" | "ended", label) on `day` (today by default)."""
    day = day or today()
    if interval.valid_to is not None and interval.valid_to <= interval.valid_from:
        return "ended", "Never in use"
    if interval.valid_from > day:
        return "scheduled", "Not yet in use"
    if interval.valid_to is not None and interval.valid_to <= day:
        return "ended", "Ended"
    return "in_use", "In use"


# Coverage: which components have an interval in use for which species

# An interval whose end falls within this many days of the day asked about is changing soon.
ENDS_SOON_DAYS = 30
# The parts of a subject an interval may narrow its species to, in the order their words are
# given: each with the value that tells bands apart (None when the interval does not set it) and
# its words.
PARTS = (
    ("sex", lambda interval: interval.sex or None, sex_label),
    (
        "age",
        lambda interval: (
            (interval.age_from_days, interval.age_under_days) if has_age_range(interval) else None
        ),
        age_range_label,
    ),
    ("breed", lambda interval: interval.breed_id, lambda interval: interval.breed.name),
)


def _joined(words):
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


@dataclass(frozen=True)
class Cover:
    """The intervals of one component and species in use on `day`, the most general first. Only
    a component and species with at least one has a Cover (coverage())."""

    day: date
    intervals: tuple

    @property
    def interval(self):
        """The one interval in use, or None when bands split the subject."""
        return self.intervals[0] if len(self.intervals) == 1 else None

    def _values(self, value):
        return {value(interval) for interval in self.intervals}

    @property
    def split(self):
        """What the bands differ by, in words: "by age", "by sex and age"; a part is named only
        when its values differ across the bands (the age range's lower and upper age together).
        "" for one interval, or for bands alike in every part."""
        words = [word for word, value, _label in PARTS if len(self._values(value)) > 1]
        return f"by {_joined(words)}" if words else ""

    @property
    def for_every_animal(self):
        """Whether one of the intervals applies to every animal of the species: it sets no sex,
        age range or breed. Otherwise an animal outside the bands, or whose sex, age or breed is
        unknown, has none."""
        return any(
            all(value(interval) is None for _word, value, _label in PARTS)
            for interval in self.intervals
        )

    @property
    def shared(self):
        """What every interval narrows the species to alike, in words, in PARTS order: ["Beagle"]
        for bands of Beagles that differ by age; a single interval's own parts (subject_parts)."""
        first = self.intervals[0]
        return [
            label(first)
            for _word, value, label in PARTS
            if self._values(value) == {value(first)} and value(first) is not None
        ]

    @property
    def ends_on(self):
        """The first end within ENDS_SOON_DAYS of the day among the intervals, or None."""
        soon = self.day + timedelta(days=ENDS_SOON_DAYS)
        return min(
            (i.valid_to for i in self.intervals if i.valid_to is not None and i.valid_to <= soon),
            default=None,
        )

    @property
    def is_demo(self):
        return any(interval.is_demo for interval in self.intervals)


def _in_use(day, **scope):
    """One query: the intervals in use on `day` of active numeric components, narrowed by
    `scope`, each with its component, species, breed and unit."""
    if not isinstance(day, date) or isinstance(day, datetime):  # a datetime is not a day
        raise TypeError("Give the day as a date.")
    return (
        ReferenceInterval.objects.filter(
            valid_from__lte=day,
            component__is_active=True,
            component__kind=ResultKind.NUMERIC,
            **scope,
        )
        .exclude(valid_to__lte=day)
        .select_related("component", "species", "breed", "unit")
        .order_by("pk")
    )


def _covers(found, day):
    grouped = {}
    for interval in found:
        grouped.setdefault((interval.component_id, interval.species_id), []).append(interval)
    return {
        key: Cover(day, tuple(sorted(bands, key=lambda i: (specificity(i), i.valid_from, i.pk))))
        for key, bands in grouped.items()
    }


def coverage(test, day):
    """Which of `test`'s active numeric components have an interval in use on `day`, for which
    species: {(component id, species id): Cover}, read in one query. A pair with none is absent.
    It reads the intervals as they stand: whether the test is offered for a species is the
    caller's to say."""
    return _covers(_in_use(day, component__test_id=_id(test)), day)


def species_coverage(species, day):
    """Which active numeric components have an interval in use on `day` for `species`, of every
    test: {(component id, species id): Cover}, read in one query, each interval with its
    component (so its test id). The same reading as coverage(), by species. It reads every
    test's components, retired and never-revised tests included: the species page's selector
    (catalog.selectors.tests_for_species) drops those."""
    return _covers(_in_use(day, species_id=_id(species)), day)


def describe(interval):
    """One line naming an interval, for messages."""
    days = f"from {interval.valid_from:%Y-%m-%d}"
    if interval.valid_to:
        days += f" until {interval.valid_to:%Y-%m-%d}"
    limits = limits_label(interval)
    if interval.is_demo:
        limits += f" ({DEMO_MARK})"
    return f"{subject_label(interval)}, {limits}, {days}"


# Checks


def _limit(value, field):
    """A limit as typed: a finite Decimal with at most LIMIT_DECIMALS places and
    LIMIT_WHOLE_DIGITS digits before the point. An exponent form (1E+2) is written out (100)."""
    if value is None or value == "":
        return None
    if isinstance(value, float):
        raise TypeError("Give a limit as a Decimal or text, never a float.")
    try:
        value = Decimal(str(value).strip())
    except ArithmeticError:
        raise ValidationError({field: "Enter a number."}) from None
    if not value.is_finite():
        raise ValidationError({field: "Enter a number."})
    # The size is judged before an exponent is written out: 1E+1000 is refused, not expanded.
    if value and value.adjusted() >= LIMIT_WHOLE_DIGITS:
        raise ValidationError(
            {field: f"Use {LIMIT_WHOLE_DIGITS} digits or fewer before the point."}
        )
    exponent = value.as_tuple().exponent
    if exponent > 0:
        value = value.quantize(Decimal(1))
    elif -exponent > LIMIT_DECIMALS:
        raise ValidationError({field: f"Use {LIMIT_DECIMALS} decimal places or fewer."})
    # PostgreSQL keeps no negative zero: -0.000 is stored, shown and audited as 0.000.
    return value.copy_abs() if value.is_zero() else value


def _age_days(amount, unit, field):
    """An age typed as `amount` `unit`s, as days; None when no amount is given."""
    if amount is None or amount == "":
        if unit:
            raise ValidationError({field: AGE_WITHOUT_AMOUNT})
        return None, ""
    if isinstance(amount, float):
        raise TypeError("Give an age as a Decimal or text, never a float.")
    try:
        amount = Decimal(str(amount).strip())
    except ArithmeticError:
        raise ValidationError({field: "Enter a number."}) from None
    if not amount.is_finite() or amount < 0:
        raise ValidationError({field: "Enter an age of zero or more."})
    if amount and amount.adjusted() >= AGE_WHOLE_DIGITS:
        raise ValidationError({field: f"Use {AGE_WHOLE_DIGITS} digits or fewer for an age."})
    amount = amount.copy_abs() if amount.is_zero() else amount
    if -amount.as_tuple().exponent > AGE_DECIMALS:
        raise ValidationError({field: f"Use {AGE_DECIMALS} decimal places or fewer."})
    if unit not in AgeUnit.values:
        raise ValidationError({f"{field}_unit": AGE_UNIT})
    return amount * DAYS_PER_UNIT[unit], unit


def _check_subject(interval, species, *, historical):
    if interval.sex and interval.sex not in IntervalSex.values:
        raise ValidationError({"sex": "Choose a sex from the list."})
    if not historical and interval.sex in NEUTERED_SEXES and not species.neutered_sex_values:
        offered = ", ".join(
            label.lower() for value, label in sex_choices(species) if value != Sex.UNKNOWN
        )
        raise ValidationError(
            {
                "sex": f"{species.common_name} does not use castrated and spayed: choose "
                f"{offered}, or every sex."
            }
        )
    low, high = interval.age_from_days, interval.age_under_days
    if low is not None and high is not None and low >= high:
        raise ValidationError({"age_under": AGE_ORDER})
    if low is not None and low == 0 and high is None:
        raise ValidationError({"age_from": AGE_EVERY})


def _check_limits(interval):
    if interval.low is None and interval.high is None:
        raise ValidationError({"low": NEEDS_LIMIT})
    if interval.low is not None and interval.high is not None and interval.low > interval.high:
        raise ValidationError({"high": LOW_ABOVE_HIGH})
    if (
        interval.critical_low is not None
        and interval.critical_high is not None
        and interval.critical_low > interval.critical_high
    ):
        raise ValidationError(
            {"critical_high": "The critical low limit cannot exceed the critical high limit."}
        )


def _refuse_conflicts(interval):
    """Refuse `interval` when another interval of its component and species would match some
    subject equally. Call it holding the component's row."""
    others = (
        ReferenceInterval.objects.filter(
            component_id=interval.component_id, species_id=interval.species_id
        )
        .exclude(pk=interval.pk)
        .select_related("species", "breed", "unit")
        .order_by("pk")
    )
    for other in others:
        if conflicts(interval, other):
            raise ValidationError(CONFLICT.format(other=describe(other)))


def _held_component(component_id):
    """Step 3 of the catalog's lock order: the component, FOR NO KEY UPDATE, read under that
    lock. Its unit is read separately, under its own lock at step 5 (_held_unit)."""
    return (
        Component.objects.select_for_update(no_key=True, of=("self",))
        .select_related("test")
        .get(pk=component_id)
    )


def _held_intervals(component_id, species_id, *, mode="share"):
    """Step 4: the intervals of a component and species, ascending id, held until the
    transaction ends (FOR SHARE to compare with; FOR NO KEY UPDATE when one of them changes).
    Every writer of an interval holds its component first, so these are stable already; holding
    them keeps the order the catalog's other services expect."""
    rows = ReferenceInterval.objects.filter(
        component_id=component_id, species_id=species_id
    ).order_by("pk")
    if mode == "share":
        share_lock(ReferenceInterval, list(rows.values_list("pk", flat=True)))
        return list(rows)
    # ORDER BY under FOR NO KEY UPDATE: PostgreSQL locks the rows in the sorted order.
    return list(rows.select_for_update(no_key=True, of=("self",)))


def interval_state(interval):
    """What the audit records of an interval: its fields, limits as typed, and whether it is a
    demonstration value (not an editable field, so snapshot() leaves it out)."""
    return {**snapshot(interval), "is_demo": interval.is_demo}


# Changes


@transaction.atomic
def create_interval(
    *,
    actor,
    component,
    species,
    source,
    valid_from,
    unit_shown,
    sex="",
    age_from=None,
    age_from_unit="",
    age_under=None,
    age_under_unit="",
    breed=None,
    low=None,
    high=None,
    critical_low=None,
    critical_high=None,
    valid_to=None,
    reason="",
    is_demo=False,
    restore_ended=False,
):
    """Add a reference interval for a numeric component of an active test, in the component's
    unit. `age_from` and `age_under` are amounts of their units, as typed (6 and months).
    Refused when another interval would match some subject equally (see the module docstring).
    `is_demo` marks invented values. A file may restore an ended or withdrawn interval under
    retired records. It must still match the unit, component kind, breed and overlap rules.

    `unit_shown` is required: the unit wording the limits were typed or written for. A
    UnitShown (a unit and the revision of its wording, or NO_UNIT) for numbers a person typed,
    or a UnitWritten (a file's symbol). It is compared under the locks with the component's unit
    as it now stands; any difference saves nothing and says what the unit now is. Only tests'
    own factories pass UNCLAIMED.

    Locks, in the catalog's order: the acting account; the component (3); the intervals of the
    component and species it is compared with (4); the species, the breed and the unit FOR SHARE
    (5)."""
    _typed_claim(unit_shown)  # a programming error, before anything else is read or refused
    actor = _held_keeper(actor)
    _require_read_committed()
    if component is None:
        raise ValidationError({"component": "Choose the component."})
    if species is None:
        raise ValidationError({"species": "Choose the species."})
    species_id, breed_id = _id(species), _id(breed)
    held = _held_component(_id(component))
    if held.kind != ResultKind.NUMERIC:
        raise ValidationError({"component": NOT_NUMERIC})
    _held_intervals(held.pk, species_id)
    share_lock(Species, [species_id])
    if breed_id is not None:
        share_lock(Breed, [breed_id])
    unit = _held_unit(held.unit_id)
    _check_claim(unit_shown, unit)
    species = Species.objects.get(pk=species_id)
    historical = (
        restore_ended
        and isinstance(unit_shown, UnitWritten)
        and valid_to is not None
        and (valid_to <= today() or valid_to == valid_from)
    )
    if not historical and not species.is_active:
        raise ValidationError({"species": SPECIES_RETIRED.format(species=species)})
    if breed_id is not None:
        breed = Breed.objects.filter(pk=breed_id).first()
        if breed is None or breed.species_id != species.pk:
            raise ValidationError({"breed": BREED_OF_OTHER.format(species=species)})
        if not historical and not breed.is_active:
            raise ValidationError({"breed": BREED_RETIRED.format(breed=breed.name)})
    if not historical and not held.is_active:
        raise ValidationError({"component": COMPONENT_RETIRED})
    if not historical and not held.test.is_active:
        raise ValidationError({"component": TEST_RETIRED})
    offered = list(held.test.species.values_list("pk", flat=True))
    if not historical and offered and species.pk not in offered:
        raise ValidationError(
            {
                "species": NOT_OFFERED.format(
                    test=held.test.name, species=species.common_name.lower()
                )
            }
        )
    from_days, from_unit = _age_days(age_from, age_from_unit, "age_from")
    under_days, under_unit = _age_days(age_under, age_under_unit, "age_under")
    if (
        valid_to is not None
        and valid_from is not None
        and (valid_to < valid_from or (valid_to == valid_from and not historical))
    ):
        raise ValidationError({"valid_to": ENDS_BEFORE})
    interval = ReferenceInterval(
        component=held,
        species=species,
        sex=sex or "",
        age_from_days=from_days,
        age_from_unit=from_unit,
        age_under_days=under_days,
        age_under_unit=under_unit,
        breed_id=breed_id,
        low=_limit(low, "low"),
        high=_limit(high, "high"),
        critical_low=_limit(critical_low, "critical_low"),
        critical_high=_limit(critical_high, "critical_high"),
        unit=unit,
        source=(source or "").strip(WHITESPACE),
        valid_from=valid_from,
        valid_to=valid_to,
        is_demo=bool(is_demo),
        created_by=actor,
    )
    _check_subject(interval, species, historical=historical)
    _check_limits(interval)
    interval.full_clean(exclude=["created_by"])
    _refuse_conflicts(interval)
    interval.save()
    record_event(
        actor=actor,
        action="referenceinterval.created",
        obj=interval,
        after=interval_state(interval),
        reason=(reason or "").strip(),
    )
    return interval


def _held_unit(unit_id):
    """Step 5: the component's unit FOR SHARE, read under that lock (None for no unit)."""
    if unit_id is None:
        return None
    share_lock(Unit, [unit_id])
    return Unit.objects.get(pk=unit_id)


def unit_wording(unit):
    return unit.symbol if unit is not None else "no unit"


def _typed_claim(claim):
    """TypeError unless `claim` is one create_interval takes: UNCLAIMED, a UnitWritten, or a
    complete UnitShown (a unit with the revision of its wording, or NO_UNIT)."""
    if claim is UNCLAIMED or isinstance(claim, UnitWritten):
        return
    if not isinstance(claim, UnitShown):
        raise TypeError(
            "Say which unit wording the limits are for: a UnitShown with its revision, "
            "NO_UNIT, or a UnitWritten."
        )
    if (claim.unit_id is None) != (claim.revision is None):
        raise TypeError(
            "A claim of a unit carries the revision of its wording as shown; a claim of no "
            "unit carries none."
        )


def _check_claim(claim, unit):
    """Refuse when `claim` (see create_interval) does not name `unit`, the component's unit as
    read under its lock, as it now stands."""
    _typed_claim(claim)
    if claim is UNCLAIMED:
        return
    if isinstance(claim, UnitWritten):
        same = (unit is None and claim.symbol is None) or (
            unit is not None and unit.symbol == claim.symbol
        )
    else:
        same = claim_matches(claim, unit)
    if not same:
        raise ValidationError({"component": unit_changed_error(unit)})


def claim_matches(claim, unit):
    """Whether UnitShown `claim` names `unit` (a Unit or None) in its wording as it now is."""
    if unit is None:
        return claim.unit_id is None
    return claim.unit_id == unit.pk and claim.revision == unit.revision


def unit_changed_error(unit):
    return ValidationError(UNIT_CHANGED.format(unit=unit_wording(unit)), code=UNIT_CHANGED_CODE)


@transaction.atomic
def update_interval(*, actor, interval_id, expected_revision, reason, **data):
    """Correct an interval's source, or give or move its end (`valid_to`). An end is today or
    later, and on or after the first day in use (equal to it: the interval is withdrawn before it
    applied); it moves only while the interval has not ended, and is never removed. Moving it
    later is refused when another interval would then match some subject equally."""
    require_catalog_keeper(actor)  # who asks, before the reason and before anything is locked
    if set(data) - set(UPDATE_FIELDS):
        raise ValidationError(FIXED)
    reason = _reason(reason)
    actor = _held_keeper(actor)
    _require_read_committed()
    component_id = (
        ReferenceInterval.objects.filter(pk=interval_id)
        .values_list("component_id", flat=True)
        .get()
    )
    # Locks: the component (3), then its intervals of this species, the one changed among them,
    # ascending id (4). Nothing at step 5: what the interval names never changes.
    species_id = (
        ReferenceInterval.objects.filter(pk=interval_id).values_list("species_id", flat=True).get()
    )
    _held_component(component_id)
    _held_intervals(component_id, species_id, mode="update")
    interval = ReferenceInterval.objects.select_related("species", "breed", "unit").get(
        pk=interval_id
    )
    if interval.revision != expected_revision:
        raise ValidationError(INTERVAL_CHANGED)
    before = interval_state(interval)
    day = today()
    if "source" in data:
        interval.source = (data["source"] or "").strip(WHITESPACE)
    if "valid_to" in data and data["valid_to"] != interval.valid_to:
        end = data["valid_to"]
        if interval.valid_to is not None and interval.valid_to <= day:
            raise ValidationError({"valid_to": ALREADY_ENDED})
        if end is None:
            raise ValidationError({"valid_to": END_REMOVED})
        if end < day:
            raise ValidationError({"valid_to": END_PAST})
        if end < interval.valid_from:
            raise ValidationError(
                {"valid_to": END_BEFORE_START.format(day=f"{interval.valid_from:%Y-%m-%d}")}
            )
        interval.valid_to = end
    interval.full_clean(exclude=["created_by"])
    if interval_state(interval) == before:
        raise ValidationError(NO_CHANGE)
    _refuse_conflicts(interval)
    interval.revision += 1
    try:
        with transaction.atomic():
            interval.save(update_fields=["source", "valid_to", "revision"])
    except IntegrityError as exc:
        # The database has only the UTC date, within a day of the laboratory's: it refuses an end
        # it cannot be sure is not past, or a move of one that may have been reached (migration
        # 0006). The service's rule is exact; no such refusal reaches the person as an error.
        if interval.valid_to != (before["valid_to"] and _date(before["valid_to"])):
            moved = before["valid_to"] is not None and "no longer moves" in str(exc)
            raise ValidationError({"valid_to": END_NEAR if moved else END_TOO_EARLY}) from None
        raise
    record_event(
        actor=actor,
        action="referenceinterval.updated",
        obj=interval,
        before=before,
        after=interval_state(interval),
        reason=reason,
    )
    return interval


def check_unit_change(component, unit_id):
    """Refuse changing `component`'s unit to `unit_id` while one of its intervals has not ended
    by the laboratory's today: the exact rule. catalog.lab_tests.update_component calls it
    holding the component's row. The database, which has only its own date, refuses while one
    has an end later than its yesterday (migration 0006); an interval that ended within that day
    is refused here too, with a message saying when the unit can change, rather than by the
    database."""
    if getattr(component, "unit_id", None) == unit_id:
        return
    # The decision reads the intervals under the component's lock: sound only at READ COMMITTED.
    try:
        _require_read_committed()
    except ValidationError:
        raise ValidationError({"unit": ISOLATION}) from None
    day = today()
    intervals = ReferenceInterval.objects.filter(component_id=component.pk)
    if intervals.exclude(valid_to__lte=day).exists():
        raise ValidationError({"unit": UNIT_IN_USE})
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM catalog_referenceinterval WHERE component_id = %s "
            "AND valid_to > (now() AT TIME ZONE 'UTC')::date - 1)",
            [component.pk],
        )
        if cursor.fetchone()[0]:
            raise ValidationError({"unit": UNIT_ENDED_LATELY})
