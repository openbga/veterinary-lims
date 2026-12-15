"""Independent end-to-end checks of the interval and flag kept on a numeric result."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import product
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from accessions.specimens import add_specimen
from accessions.tests.order_fixtures import place
from animals.models import Animal
from animals.services import update_animal
from catalog.intervals import UnitWritten, create_interval, update_interval
from catalog.lab_tests import update_component, update_test
from catalog.models import Component
from catalog.services import update_unit
from results.models import Result
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db

DAY = date(2024, 11, 3)
ONE_DAY = timedelta(days=1)


@pytest.fixture
def keep_interval(sup, panel, dog):
    component = Component.objects.get(test=panel, code="ALB")

    def keep(*, low=None, high=None, species=dog, **details):
        return create_interval(
            actor=sup,
            component=component,
            species=species,
            source="Synthetic verification interval",
            valid_from=details.pop("valid_from", DAY - 30 * ONE_DAY),
            unit_shown=UnitWritten("g/L"),
            low=low,
            high=high,
            **details,
        )

    return keep


def test_saved_interval_across_subjects(
    tech, cs, sup, clinic, panel, dog, cattle, beagle, serum, receive, keep_interval
):
    """The expected row follows the lab's actual fixtures: breed, then week, then sex.
    A cattle subject has no current interval, although it has two archived/future ones."""
    update_test(
        actor=sup,
        test_id=panel.pk,
        expected_revision=panel.revision,
        reason="Offer the synthetic panel for both species.",
        species=[dog, cattle],
    )
    general = keep_interval(low="-2.50")
    male = keep_interval(low="1.0", sex="male")
    female = keep_interval(high="-1.0", sex="female")
    week = keep_interval(
        low="0.0", high="0.0", age_from=7, age_from_unit="days", age_under=14, age_under_unit="days"
    )
    breed = keep_interval(low="4.20", breed=beagle, is_demo=True)
    keep_interval(species=cattle, high="5", valid_to=DAY)
    keep_interval(species=cattle, high="6", valid_from=DAY + ONE_DAY)

    cases = []
    for sex, age in product(
        ("male", "male_castrated", "female", "female_spayed", "unknown"),
        (None, 6, 7, 13, 14),
    ):
        if age in (7, 13):
            chosen, flag = week, ""
        elif sex in ("male", "male_castrated"):
            chosen, flag = male, "low"
        elif sex in ("female", "female_spayed"):
            chosen, flag = female, "high"
        else:
            chosen, flag = general, ""
        cases.append((dog, sex, None, age, chosen, flag))
    cases += [
        (dog, "male_castrated", beagle, 7, breed, "low"),
        (dog, "female_spayed", beagle, 14, breed, "low"),
        (cattle, "female", None, 7, None, ""),
    ]
    animals = [
        Animal.objects.create(
            client=clinic,
            number=f"AN-{810000 + index}",
            species=species,
            sex=sex,
            breed=original_breed,
            birth_date=None if age is None else DAY - age * ONE_DAY,
        )
        for index, (species, sex, original_breed, age, _, _) in enumerate(cases)
    ]
    # A specimen can have a different date from the accession. At receipt, a subject
    # seven days old on the specimen's date was already fourteen on the accession's.
    accession = receive(animals=animals, collected_on=DAY + 7 * ONE_DAY)
    # Change all four facts on one animal after receipt. The original beagle interval
    # must still win at age seven, with the sex and species originally received.
    changed_animal = animals[-3]
    update_animal(
        actor=cs,
        animal_id=changed_animal.pk,
        expected_revision=changed_animal.revision,
        reason="Correct the live synthetic animal record after receipt.",
        species=cattle,
        breed=None,
        sex="female",
        birth_date=DAY - 2 * ONE_DAY,
    )
    subjects = {subject.animal_id: subject for subject in accession.subjects.all()}
    for animal, (species, sex, original_breed, age, chosen, flag) in zip(
        animals, cases, strict=True
    ):
        sample = add_specimen(
            actor=cs,
            accession_id=accession.pk,
            subject=subjects[animal.pk].pk,
            specimen_type=serum.pk,
            type_shown=serum.name,
            coolant_state="cold",
            decision="accepted",
            collected_shown=accession.collected_on,
            collected_on=DAY,
        )
        order = place(tech, sample, panel)[0]
        enter(tech, order, {"ALB": "0.0"})
        result = Result.objects.get(order=order)
        expected = (
            chosen and chosen.pk,
            chosen and chosen.revision,
            "judged" if chosen else "no_interval",
            flag,
            bool(chosen and chosen.is_demo),
            chosen and chosen.low,
            chosen and chosen.high,
            "g/L" if chosen else "",
            DAY,
            age,
        )
        for row in (result, result.revisions.get()):
            actual = (
                row.interval_id,
                row.interval_revision,
                row.judgement,
                row.flag,
                row.interval_is_demo,
                row.interval_low,
                row.interval_high,
                row.interval_unit_symbol,
                row.collected_on,
                row.age_days,
            )
            assert actual == expected, (species, sex, original_breed, age)


@pytest.mark.parametrize(
    ("instant", "age", "expected_limit"),
    [
        (datetime(2024, 11, 3, 3, 59, 59, tzinfo=UTC), 6, "6"),
        (datetime(2024, 11, 3, 4, 0, 0, tzinfo=UTC), 7, "7"),
    ],
)
def test_lab_midnight_collection_day(
    instant, age, expected_limit, settings, rex, receive, cs, tech, panel, serum, keep_interval
):
    settings.TIME_ZONE = "America/New_York"
    collection = instant.astimezone(ZoneInfo("America/New_York")).date()
    rex.birth_date = date(2024, 10, 27)
    rex.save(update_fields=["birth_date"])
    ending = keep_interval(high="6", valid_to=DAY)
    starting = keep_interval(high="7", valid_from=DAY, age_from=7, age_from_unit="days")
    # The accession explicitly records a local date. Exercise the accession date fallback
    # on both sides of midnight, with a worker whose activated zone is already a day ahead.
    with timezone.override("Pacific/Auckland"):
        accession = receive(animals=[rex], received_at=instant, collected_on=collection)
        sample = add_specimen(
            actor=cs,
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            specimen_type=serum.pk,
            type_shown=serum.name,
            coolant_state="cold",
            decision="accepted",
        )
        order = place(tech, sample, panel)[0]
        enter(tech, order, {"ALB": "> 6"})
    result = Result.objects.get(order=order)
    expected = ending if age == 6 else starting
    assert (
        result.collected_on,
        result.age_days,
        result.interval_id,
        result.interval_high,
        result.flag,
    ) == (collection, age, expected.pk, Decimal(expected_limit), "high" if age == 6 else "")


def flag_from_possible_values(amount, qualifier, low, high):
    """Independent set oracle. Each adjacent test endpoint has a witness between it and
    the next one, with witnesses beyond both extremes of every tested interval."""
    witnesses = (Decimal(i) / 20 for i in range(-40, 41))
    permitted = [
        value
        for value in witnesses
        if (
            value < amount
            if qualifier == "<"
            else value > amount
            if qualifier == ">"
            else value == amount
        )
    ]
    assert permitted
    if low is not None and max(permitted) < low:
        return "low"
    if high is not None and min(permitted) > high:
        return "high"
    return ""


@pytest.mark.parametrize(
    ("low", "high"), [("0.0", None), (None, "1.0"), ("0.0", "1.0"), ("0.0", "0.0")]
)
def test_saved_flags_against_possible_values(order, tech, keep_interval, low, high):
    interval = keep_interval(low=low, high=high)
    expected = []
    for text, qualifier in product(("-0.1", "-0.0", "0.1", "0.9", "1.0", "1.1"), ("", "<", ">")):
        entered = f"{qualifier}{text}"
        flag = flag_from_possible_values(
            Decimal(text),
            qualifier,
            None if low is None else Decimal(low),
            None if high is None else Decimal(high),
        )
        enter(
            tech,
            order,
            {"ALB": entered},
            reason="Read the next synthetic observation." if expected else "",
        )
        expected.append((entered, flag, interval.pk, "judged"))
        current = Result.objects.get(order=order)
        assert (
            current.value_text,
            current.flag,
            current.interval_id,
            current.judgement,
        ) == expected[-1]
    assert (
        list(
            current.revisions.order_by("number").values_list(
                "value_text",
                "flag",
                "interval_id",
                "judgement",
            )
        )
        == expected
    )


def test_reasoned_correction_reselects_and_preserves_preceding_decision(
    order, tech, sup, keep_interval, beagle, grams
):
    general = keep_interval(high="4.00")
    enter(tech, order, {"ALB": "5.0"})

    updated = update_interval(
        actor=sup,
        interval_id=general.pk,
        expected_revision=general.revision,
        source="Corrected synthetic source",
        reason="Correct the catalogue citation.",
    )
    component = Component.objects.get(test=order.test, code="ALB")
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Rename the component for future orders.",
        name="Revised synthetic albumin",
    )
    specific = keep_interval(low="8.00", breed=beagle, is_demo=True)
    update_unit(
        actor=sup,
        unit_id=grams.pk,
        expected_revision=grams.revision,
        reason="Use the revised unit wording.",
        symbol="g/l",
    )
    assert updated.revision == general.revision + 1
    before = (
        "5.0",
        "high",
        general.pk,
        general.revision,
        None,
        "4.00",
        "g/L",
        "g/L",
        False,
    )
    after = (
        "6.0",
        "low",
        specific.pk,
        specific.revision,
        "8.00",
        None,
        "g/l",
        "g/l",
        True,
    )

    def decision(row):
        return (
            row.value_text,
            row.flag,
            row.interval_id,
            row.interval_revision,
            None if row.interval_low is None else format(row.interval_low, "f"),
            None if row.interval_high is None else format(row.interval_high, "f"),
            row.interval_unit_symbol,
            row.unit_symbol,
            row.interval_is_demo,
        )

    result = Result.objects.get(order=order)
    assert decision(result) == decision(result.revisions.get()) == before
    reason = "Corrected value from a second synthetic measurement."
    enter(tech, order, {"ALB": "6.0"}, reason=reason)
    result.refresh_from_db()
    first, second = result.revisions.order_by("number")
    assert (decision(first), first.reason) == (before, "")
    assert (decision(second), second.reason) == (after, reason)
    assert decision(result) == after


def test_estimated_age_uses_exact_fractional_days_on_each_specimen(
    tech, cs, dog, clinic, serum, panel, receive, keep_interval
):
    general = keep_interval(high="4")
    exact = keep_interval(
        low="8",
        age_from="16.21",
        age_from_unit="days",
        age_under="16.22",
        age_under_unit="days",
    )
    # An estimated half-month is 15.21875 days. Moving one collection day later
    # fits the narrow interval; rounding the starting age to hours or days loses it.
    animal = Animal.objects.create(
        number="AN-812801",
        client=clinic,
        species=dog,
        sex="unknown",
        estimated_age_value=Decimal("0.50"),
        estimated_age_unit="months",
        estimated_age_given_on=DAY - ONE_DAY,
    )
    accession = receive(animals=[animal], collected_on=DAY + ONE_DAY)
    subject = accession.subjects.get()
    for collected, age, expected, flag in (
        (DAY - 20 * ONE_DAY, None, general, "high"),
        (DAY - ONE_DAY, Decimal("15.21875"), general, "high"),
        (DAY, Decimal("16.21875"), exact, "low"),
    ):
        sample = add_specimen(
            actor=cs,
            accession_id=accession.pk,
            subject=subject.pk,
            specimen_type=serum.pk,
            type_shown=serum.name,
            coolant_state="cold",
            decision="accepted",
            collected_on=collected,
            collected_shown=accession.collected_on,
        )
        order = place(tech, sample, panel)[0]
        enter(tech, order, {"ALB": "6"})
        result = Result.objects.get(order=order)
        for row in (result, result.revisions.get()):
            assert (row.collected_on, row.age_days, row.interval_id, row.flag) == (
                collected,
                age,
                expected.pk,
                flag,
            )


@pytest.mark.parametrize("code", ["ALB", "RATIO"])
def test_amendment_after_unit_change_with_one_unitless_side(
    code, tech, sup, panel, add, dog, beagle, grams
):
    sample = add(decision="accepted", collected_on=DAY)
    order = place(tech, sample, panel)[0]
    component = Component.objects.get(test=panel, code=code)
    old_unit, new_unit = (grams, None) if code == "ALB" else (None, grams)
    old_wording = old_unit.symbol if old_unit else ""
    new_wording = new_unit.symbol if new_unit else ""
    historical = create_interval(
        actor=sup,
        component=component,
        species=dog,
        high="2.00",
        source="Synthetic original",
        valid_from=DAY - ONE_DAY,
        valid_to=DAY + ONE_DAY,
        unit_shown=UnitWritten(old_wording or None),
    )
    enter(tech, order, {code: "3"})
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Change reporting units on future orders.",
        unit=new_unit,
    )
    specific = create_interval(
        actor=sup,
        component=component,
        species=dog,
        breed=beagle,
        low="9.00",
        source="Synthetic breed-specific interval",
        valid_from=DAY,
        is_demo=True,
        unit_shown=UnitWritten(new_wording or None),
    )
    enter(tech, order, {code: "< 4"}, reason="Rechecked the original sample in its original unit.")
    result = Result.objects.get(order=order)
    first, second = result.revisions.order_by("number")
    assert (
        first.judgement,
        first.flag,
        first.unit_id,
        first.interval_id,
        first.interval_unit_symbol,
    ) == (
        "judged",
        "high",
        old_unit and old_unit.pk,
        historical.pk,
        old_wording,
    )
    for row in (result, second):
        assert (
            row.judgement,
            row.flag,
            row.unit_id,
            row.unit_symbol,
            row.interval_id,
            row.interval_unit_symbol,
            row.interval_is_demo,
            format(row.interval_low, "f"),
        ) == (
            "other_unit",
            "",
            old_unit and old_unit.pk,
            old_wording,
            specific.pk,
            new_wording,
            True,
            "9.00",
        )
