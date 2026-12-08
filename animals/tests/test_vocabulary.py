"""The sex values a species offers and ages in days."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from animals.models import Species
from animals.vocabulary import AgeUnit, Sex, age_in_days, check_sex, sex_choices


def species(neutered):
    return Species(code="X", common_name="Example", group="other", neutered_sex_values=neutered)


def test_a_species_with_neutered_values_offers_all_five_in_order():
    assert [value for value, _ in sex_choices(species(True))] == [
        "male",
        "female",
        "male_castrated",
        "female_spayed",
        "unknown",
    ]


def test_a_species_without_neutered_values_offers_male_female_and_unknown():
    assert [label for _, label in sex_choices(species(False))] == ["Male", "Female", "Unknown"]


def test_check_sex_refuses_a_value_the_species_does_not_offer():
    check_sex(species(True), Sex.FEMALE_SPAYED)
    check_sex(species(False), Sex.UNKNOWN)
    with pytest.raises(ValidationError) as refused:
        check_sex(species(False), Sex.MALE_CASTRATED)
    assert "male, female, unknown" in refused.value.message_dict["sex"][0]
    with pytest.raises(ValidationError):
        check_sex(species(True), "gelding")


@pytest.mark.parametrize(
    ("value", "unit", "days"),
    [
        (10, AgeUnit.DAYS, Decimal(10)),
        ("2", AgeUnit.WEEKS, Decimal(14)),
        (Decimal("6"), AgeUnit.MONTHS, Decimal("182.625")),
        ("1.5", AgeUnit.YEARS, Decimal("547.875")),
        (0, AgeUnit.YEARS, Decimal(0)),
    ],
)
def test_age_in_days_is_exact(value, unit, days):
    assert age_in_days(value, unit) == days


def test_twelve_months_and_one_year_are_the_same_age():
    assert age_in_days(12, AgeUnit.MONTHS) == age_in_days(1, AgeUnit.YEARS) == Decimal("365.25")


@pytest.mark.parametrize("value", [-1, "-0.5", "NaN", "Infinity"])
def test_age_in_days_refuses_a_negative_or_unreal_age(value):
    with pytest.raises(ValueError):
        age_in_days(value, AgeUnit.DAYS)


def test_age_in_days_refuses_floats_and_unknown_units():
    with pytest.raises(TypeError):
        age_in_days(1.5, AgeUnit.YEARS)
    with pytest.raises(ValueError):
        age_in_days(1, "fortnights")
