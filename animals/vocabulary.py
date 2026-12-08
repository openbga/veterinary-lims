"""The animal's sex and age as every record that describes an animal records them.

These are the product's fixed values, not the laboratory's settings: a later code map
(terminology) can point an external system's codes at them. Whether a species offers the
neutered values is the species' own setting (animals.models.Species.neutered_sex_values).
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models


class Sex(models.TextChoices):
    MALE = "male", "Male"
    FEMALE = "female", "Female"
    MALE_CASTRATED = "male_castrated", "Castrated male"
    FEMALE_SPAYED = "female_spayed", "Spayed female"
    UNKNOWN = "unknown", "Unknown"


NEUTERED_SEXES = frozenset({Sex.MALE_CASTRATED, Sex.FEMALE_SPAYED})


class AgeUnit(models.TextChoices):
    DAYS = "days", "Days"
    WEEKS = "weeks", "Weeks"
    MONTHS = "months", "Months"
    YEARS = "years", "Years"


# Days in one unit, for comparing an age given in any unit with limits kept in days (reference
# intervals): an average month and year, so that an age of 1 year and one of 12 months agree.
DAYS_PER_UNIT = {
    AgeUnit.DAYS: Decimal(1),
    AgeUnit.WEEKS: Decimal(7),
    AgeUnit.MONTHS: Decimal("30.4375"),
    AgeUnit.YEARS: Decimal("365.25"),
}


def sex_choices(species):
    """The sex values offered for an animal of `species`, in display order: all five when the
    species uses the neutered values, else male, female and unknown."""
    return [
        (value, label)
        for value, label in Sex.choices
        if species.neutered_sex_values or value not in NEUTERED_SEXES
    ]


def check_sex(species, sex):
    """Refuse a sex value that `species` does not offer."""
    if sex not in {value for value, _label in sex_choices(species)}:
        raise ValidationError(
            {
                "sex": f"Choose a sex offered for {species.common_name.lower()}: "
                f"{', '.join(label.lower() for _value, label in sex_choices(species))}."
            }
        )


def age_in_days(value, unit):
    """An age of `value` `unit`s as days, exactly (a Decimal; nothing is rounded). `value` is a
    Decimal, an int or the text of one, never a float, and not negative."""
    if isinstance(value, float):
        raise TypeError("Give an age as a Decimal, an int or text, never a float.")
    if unit not in DAYS_PER_UNIT:
        raise ValueError(f"Unknown age unit {unit!r}.")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError("An age is a number of zero or more.")
    return amount * DAYS_PER_UNIT[unit]
