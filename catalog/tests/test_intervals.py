"""Reference intervals: the matching rule, specificity, refusal of equal matches, and the changes a
supervisor makes (catalog.intervals). Synthetic data only."""

import datetime
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.utils import timezone

from animals.models import Breed, Species, TaxonomicGroup
from animals.vocabulary import Sex, age_in_days
from catalog import intervals
from catalog.interval_models import IntervalSex, ReferenceInterval
from catalog.intervals import (
    UNCLAIMED,
    age_range_label,
    applicable_intervals,
    create_interval,
    interval_for,
    limits_label,
    specificity,
    update_interval,
)
from catalog.lab_tests import add_component, create_test, update_component
from catalog.models import Component, ResultKind, Section, Unit
from catalog.selectors import interval_for as selector_interval_for
from core.models import AuditEvent

from .conftest import NOT_KEEPERS

# No date is computed when this module is collected (R3-09): a test's day is the laboratory's
# day when it runs, read once by the fixture below and held for the test, and the dates the
# tests rely on are offsets from it (the database checks ends against its own UTC date,
# migration 0006).


@dataclass(frozen=True)
class Days:
    """A day given as days from the laboratory's today, resolved when the test runs."""

    offset: int

    def __call__(self):
        return intervals.today() + datetime.timedelta(days=self.offset)


FIRST = Days(-165)  # the first day in use of the intervals most tests add


def resolved(value):
    return value() if isinstance(value, Days) else value


def __getattr__(name):
    """TODAY and DAY, read from outside (the review's collection-time check): the laboratory's
    day when read, from the clock, not from intervals.today, which a caller may have pinned to
    this very value."""
    if name in ("TODAY", "DAY"):
        day = timezone.now().astimezone(ZoneInfo(settings.TIME_ZONE)).date()
        return day if name == "TODAY" else day - datetime.timedelta(days=165)
    raise AttributeError(name)


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    day = intervals.today()
    monkeypatch.setattr(intervals, "today", lambda: day)
    return day


@pytest.fixture
def thousand(db):
    return Unit.objects.create(code="K-UL", symbol="×10³/µL")


@pytest.fixture
def blood_count(keeper, dog, cat, whole_blood, thousand):
    section = Section.objects.create(code="CLINPATH", name="Clinical pathology")
    test = create_test(
        actor=keeper,
        code="CBC",
        name="Complete blood count",
        section=section,
        species=[dog, cat],
        specimen_types=[whole_blood],
    )
    add_component(
        actor=keeper,
        test_id=test.pk,
        code="WBC",
        name="White blood cells",
        kind=ResultKind.NUMERIC,
        unit=thousand,
        decimals=2,
    )
    add_component(
        actor=keeper, test_id=test.pk, code="FILM", name="Film comment", kind=ResultKind.TEXT
    )
    return test


@pytest.fixture
def wbc(blood_count):
    return blood_count.components.get(code="WBC")


@pytest.fixture
def beagle(dog):
    return Breed.objects.create(species=dog, name="Beagle")


@pytest.fixture
def add(keeper, wbc, dog):
    """Add an interval for the white cell count of dogs, in use from FIRST, with these details
    (a Days value is resolved to the laboratory's day)."""

    def make(**details):
        details.setdefault("low", "5.5")
        details.setdefault("high", "16.9")
        details.setdefault("source", "Synthetic study 2026")
        details = {name: resolved(value) for name, value in details.items()}
        details.setdefault("valid_from", FIRST())
        details.setdefault("species", dog)
        details.setdefault("component", wbc)
        return create_interval(unit_shown=UNCLAIMED, actor=keeper, **details)

    return make


def answer(wbc, dog, **subject):
    subject.setdefault("on", intervals.today())
    return interval_for(wbc, species=dog, **subject)


# Matching and specificity


def test_an_interval_for_the_species_applies_to_every_subject_of_it(add, wbc, dog, cat, beagle):
    interval = add()
    assert answer(wbc, dog) == interval
    assert answer(wbc, dog, sex=Sex.FEMALE, age_days=Decimal(400), breed=beagle) == interval
    assert interval_for(wbc, species=cat, on=intervals.today()) is None


def test_the_selector_is_the_same_rule(add, wbc, dog):
    interval = add()
    assert selector_interval_for(wbc.pk, species=dog.pk, on=intervals.today()) == interval


def test_male_covers_castrated_and_female_covers_spayed(add, wbc, dog):
    male = add(sex=IntervalSex.MALE)
    female = add(sex=IntervalSex.FEMALE)
    assert answer(wbc, dog, sex=Sex.MALE) == male
    assert answer(wbc, dog, sex=Sex.MALE_CASTRATED) == male
    assert answer(wbc, dog, sex=Sex.FEMALE) == female
    assert answer(wbc, dog, sex=Sex.FEMALE_SPAYED) == female
    for unknown in (None, "", Sex.UNKNOWN):
        assert answer(wbc, dog, sex=unknown) is None


def test_castrated_beats_male_and_unknown_sex_takes_the_interval_for_every_sex(add, wbc, dog):
    every = add()
    male = add(sex=IntervalSex.MALE)
    castrated = add(sex=IntervalSex.MALE_CASTRATED)
    assert answer(wbc, dog, sex=Sex.MALE_CASTRATED) == castrated
    assert answer(wbc, dog, sex=Sex.MALE) == male
    assert answer(wbc, dog, sex=Sex.FEMALE_SPAYED) == every
    assert answer(wbc, dog, sex=None) == every
    ranked = applicable_intervals(wbc, species=dog, sex=Sex.MALE_CASTRATED, on=intervals.today())
    assert ranked == [castrated, male, every]


def test_unknown_age_or_breed_takes_only_intervals_that_do_not_set_them(add, wbc, dog, beagle):
    young = add(age_under=1, age_under_unit="years")
    assert answer(wbc, dog) is None
    assert answer(wbc, dog, age_days=Decimal(100)) == young
    beagles = add(breed=beagle)
    assert answer(wbc, dog, breed=beagle) == beagles
    assert answer(wbc, dog, breed=None, age_days=Decimal(500)) is None


def test_breed_beats_age_and_sex_together_and_age_beats_sex(add, wbc, dog, beagle):
    female_puppy = add(sex=IntervalSex.FEMALE, age_under=1, age_under_unit="years")
    beagles = add(breed=beagle)
    puppies = add(age_under=1, age_under_unit="years", sex=IntervalSex.MALE)
    females = add(sex=IntervalSex.FEMALE_SPAYED)
    young = Decimal(100)
    assert answer(wbc, dog, sex=Sex.FEMALE, age_days=young, breed=beagle) == beagles
    assert answer(wbc, dog, sex=Sex.FEMALE, age_days=young) == female_puppy
    assert answer(wbc, dog, sex=Sex.MALE, age_days=young) == puppies
    # A spayed puppy: the age range (with Female) outranks Spayed female alone.
    assert answer(wbc, dog, sex=Sex.FEMALE_SPAYED, age_days=young) == female_puppy
    assert answer(wbc, dog, sex=Sex.FEMALE_SPAYED, age_days=Decimal(900)) == females


def test_specificity_is_a_total_order_over_every_combination(add, wbc, dog, beagle):
    """Twelve combinations of breed, age range and sex level: each has its own place."""
    probes = []
    for breed, aged, sex in product(
        (None, beagle), (False, True), ("", IntervalSex.MALE, IntervalSex.MALE_CASTRATED)
    ):
        probes.append(
            ReferenceInterval(
                breed=breed,
                sex=sex,
                age_under_days=Decimal(365) if aged else None,
                age_under_unit="days" if aged else "",
            )
        )
    keys = [specificity(probe) for probe in probes]
    assert len(set(keys)) == 12
    assert sorted(keys) == keys  # breed, then age, then sex: the order the docstring gives


@pytest.mark.parametrize(
    ("age", "expected"),
    [
        (Decimal("181.999999"), "young"),
        (Decimal("182.625"), "adult"),  # 6 months exactly: the upper age is not in the range
        (Decimal("182.625001"), "adult"),
        (Decimal(0), "young"),
        (age_in_days(7, "years") - Decimal("0.000001"), "adult"),
        (age_in_days(7, "years"), "senior"),  # the lower age is in the range
        (age_in_days(30, "years"), "senior"),
    ],
)
def test_age_ranges_include_their_lower_age_and_exclude_their_upper(add, wbc, dog, age, expected):
    made = {
        "young": add(age_under=6, age_under_unit="months"),
        "adult": add(age_from=6, age_from_unit="months", age_under=7, age_under_unit="years"),
        "senior": add(age_from=7, age_from_unit="years"),
    }
    assert answer(wbc, dog, age_days=age) == made[expected]


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (Days(-166), None),
        (FIRST, "old"),
        (Days(-107), "old"),
        # The old one's end is the new one's first day.
        (Days(-106), "new"),
        (Days(1296), "new"),
    ],
)
def test_days_in_use_include_the_first_and_exclude_the_end(add, wbc, dog, day, expected):
    made = {
        "old": add(valid_to=intervals.today() - datetime.timedelta(days=106)),
        "new": add(valid_from=intervals.today() - datetime.timedelta(days=106), low="6.0"),
    }
    assert answer(wbc, dog, on=resolved(day)) == made.get(expected)


def test_age_boundaries_property_style(add, wbc, dog):
    """Adjacent ranges in mixed units never both match and never leave a gap."""
    bounds = [
        (None, (8, "weeks")),
        ((8, "weeks"), (6, "months")),
        ((6, "months"), (1, "years")),
        ((1, "years"), (10, "years")),
        ((10, "years"), None),
    ]
    made = []
    for low, high in bounds:
        details = {}
        if low:
            details.update(age_from=low[0], age_from_unit=low[1])
        if high:
            details.update(age_under=high[0], age_under_unit=high[1])
        made.append(add(**details))
    edges = [age_in_days(*high) for _low, high in bounds[:-1]]
    probes = {Decimal(0)}
    for edge in edges:
        probes.update({edge - Decimal("0.000001"), edge, edge + Decimal("0.000001")})
    for age in sorted(probes):
        found = applicable_intervals(wbc, species=dog, age_days=age, on=intervals.today())
        assert len(found) == 1
        expected = sum(1 for edge in edges if age >= edge)
        assert found[0] == made[expected]


def test_float_ages_and_non_date_days_are_refused(add, wbc, dog):
    add()
    with pytest.raises(TypeError):
        answer(wbc, dog, age_days=1.5)
    with pytest.raises(TypeError):
        interval_for(wbc, species=dog, on=datetime.datetime(2026, 1, 2, 3, 4).isoformat())


# Equal matches


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({}, {}),
        ({"sex": IntervalSex.MALE}, {"sex": IntervalSex.MALE}),
        (
            {"age_under": 1, "age_under_unit": "years"},
            {"age_from": 6, "age_from_unit": "months", "age_under": 2, "age_under_unit": "years"},
        ),
        (
            {"age_from": 1, "age_from_unit": "years"},
            {"age_under": 13, "age_under_unit": "months"},
        ),
        ({}, {"valid_from": Days(200)}),
        (
            {"valid_to": Days(16)},
            {"valid_from": Days(15)},
        ),
    ],
)
def test_two_intervals_that_would_match_a_subject_equally_are_refused(add, first, second):
    add(**first)
    with pytest.raises(ValidationError, match="Another interval already applies"):
        add(**second)
    assert ReferenceInterval.objects.count() == 1


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({"sex": IntervalSex.MALE}, {"sex": IntervalSex.FEMALE}),
        ({"sex": IntervalSex.MALE}, {"sex": IntervalSex.MALE_CASTRATED}),
        ({}, {"sex": IntervalSex.MALE}),
        ({"age_under": 1, "age_under_unit": "years"}, {"age_from": 1, "age_from_unit": "years"}),
        ({"age_under": 12, "age_under_unit": "months"}, {"age_from": 1, "age_from_unit": "years"}),
        ({}, {"age_from": 1, "age_from_unit": "years"}),
        (
            {"valid_to": Days(16)},
            {"valid_from": Days(16)},
        ),
        # Ended on its first day: it never applied, so it matches nothing.
        ("withdrawn", {}),
    ],
)
def test_intervals_that_differ_in_specificity_or_never_meet_are_kept(add, keeper, first, second):
    if first == "withdrawn":
        start = intervals.today() + datetime.timedelta(days=5)
        interval = add(valid_from=start)
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=1, reason="x", valid_to=start
        )
    else:
        add(**first)
    add(**second)
    assert ReferenceInterval.objects.count() == 2


def test_another_species_or_component_never_conflicts(add, keeper, cat, blood_count, thousand):
    add()
    add(species=cat)
    other = add_component(
        actor=keeper,
        test_id=blood_count.pk,
        code="NEUT",
        name="Neutrophils",
        kind=ResultKind.NUMERIC,
        unit=thousand,
        decimals=2,
    )
    add(component=other)
    assert ReferenceInterval.objects.count() == 3


def test_moving_an_end_later_into_another_interval_is_refused(add, keeper):
    first = add(valid_to=intervals.today() + datetime.timedelta(days=16))
    add(valid_from=intervals.today() + datetime.timedelta(days=16))
    with pytest.raises(ValidationError, match="Another interval already applies"):
        update_interval(
            actor=keeper,
            interval_id=first.pk,
            expected_revision=1,
            reason="Extend",
            valid_to=intervals.today() + datetime.timedelta(days=47),
        )


# What is kept, and how


def test_limits_are_kept_as_typed_and_compare_exactly(add):
    interval = add(low="0.50", high="16.900")
    interval.refresh_from_db()
    assert str(interval.low) == "0.50" and str(interval.high) == "16.900"
    assert interval.low == Decimal("0.5")
    assert limits_label(interval) == "0.50 to 16.900 ×10³/µL"
    assert ReferenceInterval.objects.filter(low=Decimal("0.5")).count() == 1


def test_one_open_limit_is_allowed(add):
    assert limits_label(add(low=None, high="1.4")) == "Up to 1.4 ×10³/µL"
    assert limits_label(add(low="10", high=None, sex="male")) == "From 10 ×10³/µL"


def test_an_exponent_is_written_out(add):
    interval = add(low="1E+1", high="2E+1")
    interval.refresh_from_db()
    assert str(interval.low) == "10"


@pytest.mark.parametrize(
    ("details", "field"),
    [
        ({"low": None, "high": None}, "low"),
        ({"low": "10", "high": "9.99"}, "high"),
        ({"low": "1.1234567"}, "low"),
        ({"high": "1000000000000"}, "high"),
        ({"low": "abc"}, "low"),
        ({"low": "NaN"}, "low"),
        (
            {"age_from": 1, "age_from_unit": "years", "age_under": 12, "age_under_unit": "months"},
            "age_under",
        ),
        ({"age_from": 0, "age_from_unit": "days"}, "age_from"),
        ({"age_from": 2, "age_from_unit": ""}, "age_from_unit"),
        ({"age_from": "-1", "age_from_unit": "days"}, "age_from"),
        ({"age_from": "1.125", "age_from_unit": "days"}, "age_from"),
        ({"source": "  "}, "source"),
        ({"valid_to": FIRST}, "valid_to"),
    ],
)
def test_details_are_checked_field_by_field(add, details, field):
    with pytest.raises(ValidationError) as caught:
        add(**details)
    assert field in caught.value.message_dict
    assert not ReferenceInterval.objects.exists()


def test_age_is_kept_in_days_and_shown_as_typed(add):
    interval = add(age_from=6, age_from_unit="months", age_under="1.5", age_under_unit="years")
    interval.refresh_from_db()
    assert interval.age_from_days == Decimal("182.625")
    assert interval.age_under_days == Decimal("547.875")
    assert age_range_label(interval) == "6 months to under 1.5 years"
    assert age_range_label(add(age_from=1, age_from_unit="years", sex="male")) == "From 1 year"


def test_the_unit_is_the_components(add, thousand):
    assert add().unit == thousand


def test_a_text_component_takes_no_interval(add, blood_count):
    with pytest.raises(ValidationError, match="numeric components only"):
        add(component=blood_count.components.get(code="FILM"))


def test_a_species_the_test_is_not_offered_for_is_refused(add, db):
    horse = Species.objects.create(code="HORSE", common_name="Horse", group=TaxonomicGroup.EQUINE)
    with pytest.raises(ValidationError, match="not offered for horse"):
        add(species=horse)


def test_a_breed_of_another_species_is_refused(add, cat):
    persian = Breed.objects.create(species=cat, name="Persian")
    with pytest.raises(ValidationError, match="Choose a breed of Dog"):
        add(breed=persian)


def test_retired_species_breed_component_and_test_are_refused(add, keeper, dog, beagle, wbc):
    Breed.objects.filter(pk=beagle.pk).update(is_active=False)
    with pytest.raises(ValidationError, match="Beagle is retired"):
        add(breed=beagle)
    update_component(
        actor=keeper, component_id=wbc.pk, expected_revision=1, reason="Retire", is_active=False
    )
    with pytest.raises(ValidationError, match="component is retired"):
        add()
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    with pytest.raises(ValidationError, match="Dog is retired"):
        add()


def test_neutered_sexes_follow_the_species(add, dog):
    Species.objects.filter(pk=dog.pk).update(neutered_sex_values=False)
    with pytest.raises(ValidationError, match="does not use castrated and spayed"):
        add(sex=IntervalSex.FEMALE_SPAYED)
    add(sex=IntervalSex.FEMALE)


# Who may change, and the record of it


@pytest.mark.parametrize("role", NOT_KEEPERS)
def test_only_keepers_add_or_change_intervals(add, make_user, role, wbc, dog):
    interval = add()
    other = make_user(f"other-{role}", role)
    with pytest.raises(PermissionDenied):
        create_interval(
            unit_shown=UNCLAIMED,
            actor=other,
            component=wbc,
            species=dog,
            low=1,
            source="x",
            valid_from=FIRST(),
        )
    with pytest.raises(PermissionDenied):
        update_interval(
            actor=other, interval_id=interval.pk, expected_revision=1, reason="x", source="y"
        )


def test_adding_is_audited_with_the_limits_as_typed(add, keeper):
    interval = add(low="0.50")
    event = AuditEvent.objects.get(
        object_type="catalog.referenceinterval", object_id=str(interval.pk)
    )
    assert event.action == "referenceinterval.created" and event.actor == keeper
    assert event.after["low"] == "0.50" and event.after["is_demo"] is False


def test_correcting_the_source_keeps_the_first_and_the_reason(add, keeper):
    interval = add()
    update_interval(
        actor=keeper,
        interval_id=interval.pk,
        expected_revision=1,
        reason="Typo",
        source="Synthetic study 2026, 120 dogs",
    )
    interval.refresh_from_db()
    assert interval.revision == 2
    event = AuditEvent.objects.get(action="referenceinterval.updated")
    assert event.before["source"] == "Synthetic study 2026"
    assert event.after["source"] == "Synthetic study 2026, 120 dogs"
    assert event.reason == "Typo"


def test_an_update_needs_a_reason_a_change_and_the_current_revision(add, keeper):
    interval = add()
    with pytest.raises(ValidationError, match="reason"):
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=1, reason=" ", source="y"
        )
    with pytest.raises(ValidationError, match="Change at least one"):
        update_interval(
            actor=keeper,
            interval_id=interval.pk,
            expected_revision=1,
            reason="x",
            source=interval.source,
        )
    with pytest.raises(ValidationError, match="This interval changed"):
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=7, reason="x", source="y"
        )


def test_ending_today_stops_it_from_today_and_keeps_the_past(add, keeper, wbc, dog):
    interval = add()
    update_interval(
        actor=keeper,
        interval_id=interval.pk,
        expected_revision=1,
        reason="Replaced",
        valid_to=intervals.today(),
    )
    assert answer(wbc, dog, on=intervals.today()) is None
    assert answer(wbc, dog, on=intervals.today() - datetime.timedelta(days=1)) == interval
    replacement = add(valid_from=intervals.today(), low="6.0")
    assert answer(wbc, dog, on=intervals.today()) == replacement


def test_an_end_is_never_in_the_past_never_removed_and_fixed_once_reached(add, keeper):
    interval = add()
    past = intervals.today() - datetime.timedelta(days=1)
    with pytest.raises(ValidationError, match="today or later"):
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=1, reason="x", valid_to=past
        )
    later = intervals.today() + datetime.timedelta(days=30)
    update_interval(
        actor=keeper, interval_id=interval.pk, expected_revision=1, reason="x", valid_to=later
    )
    with pytest.raises(ValidationError, match="never removed"):
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=2, reason="x", valid_to=None
        )
    update_interval(
        actor=keeper,
        interval_id=interval.pk,
        expected_revision=2,
        reason="x",
        valid_to=intervals.today(),
    )
    with pytest.raises(ValidationError, match="has ended"):
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=3, reason="x", valid_to=later
        )


def test_a_scheduled_interval_can_be_withdrawn_on_its_first_day(add, keeper, wbc, dog):
    start = intervals.today() + datetime.timedelta(days=10)
    interval = add(valid_from=start)
    update_interval(
        actor=keeper, interval_id=interval.pk, expected_revision=1, reason="Wrong", valid_to=start
    )
    with pytest.raises(ValidationError, match="before the first day"):
        update_interval(
            actor=keeper,
            interval_id=add(valid_from=start, sex="male").pk,
            expected_revision=1,
            reason="x",
            valid_to=intervals.today(),
        )
    assert answer(wbc, dog, on=start) is None
    assert add(valid_from=start).valid_from == start  # the withdrawn one is no conflict


def test_what_an_interval_applies_to_is_not_an_update_field(add, keeper):
    interval = add()
    with pytest.raises(ValidationError, match="never change once saved"):
        update_interval(
            actor=keeper, interval_id=interval.pk, expected_revision=1, reason="x", low="1"
        )
    interval.refresh_from_db()
    assert interval.low == Decimal("5.5")


# The component's unit


def test_a_components_unit_does_not_change_while_an_interval_has_not_ended(add, keeper, wbc, db):
    other = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    interval = add()
    with pytest.raises(ValidationError, match="End them"):
        update_component(
            actor=keeper, component_id=wbc.pk, expected_revision=1, reason="x", unit=other
        )
    update_interval(
        actor=keeper,
        interval_id=interval.pk,
        expected_revision=1,
        reason="Unit",
        valid_to=intervals.today(),
    )
    # Ended on the laboratory's today. The database, with only the UTC date, refuses the unit
    # change while that end is later than its yesterday; the service then says when the unit can
    # change instead of the database refusing. When the laboratory's today is the UTC yesterday
    # (a western laboratory after midnight UTC), the end has been reached everywhere and the unit
    # changes. Both expectations come from the clocks as they are when this runs (R3-09).
    with connection.cursor() as cursor:
        cursor.execute("SELECT (now() AT TIME ZONE 'UTC')::date")
        utc_day = cursor.fetchone()[0]
    if intervals.today() > utc_day - datetime.timedelta(days=1):
        with pytest.raises(ValidationError, match="from tomorrow"):
            update_component(
                actor=keeper, component_id=wbc.pk, expected_revision=1, reason="x", unit=other
            )
        assert Component.objects.get(pk=wbc.pk).unit_id != other.pk
    else:
        update_component(
            actor=keeper, component_id=wbc.pk, expected_revision=1, reason="x", unit=other
        )
        assert Component.objects.get(pk=wbc.pk).unit_id == other.pk


def test_a_components_unit_changes_once_every_interval_ended_before_yesterday(add, keeper, wbc, db):
    other = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    ended = add(valid_to=intervals.today() - datetime.timedelta(days=2))
    update_component(
        actor=keeper, component_id=wbc.pk, expected_revision=1, reason="Unit", unit=other
    )
    assert add(valid_from=intervals.today()).unit == other
    ended.refresh_from_db()
    assert ended.unit.symbol == "×10³/µL"  # the ended one keeps the unit it was kept in


def test_other_component_changes_are_not_held_up_by_intervals(add, keeper, wbc):
    add()
    update_component(
        actor=keeper, component_id=wbc.pk, expected_revision=1, reason="x", name="Leukocytes"
    )
