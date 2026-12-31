"""The animal's sex and age as every record that describes an animal records them.

These are the product's fixed values, not the laboratory's settings: a later code map
(terminology) can point an external system's codes at them. Whether a species offers the
neutered values is the species' own setting (animals.models.Species.neutered_sex_values).
"""

from decimal import Decimal
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_noop


class Sex(models.TextChoices):
    MALE = "male", "Male"
    FEMALE = "female", "Female"
    MALE_CASTRATED = "male_castrated", "Castrated male"
    FEMALE_SPAYED = "female_spayed", "Spayed female"
    UNKNOWN = "unknown", "Unknown"


NEUTERED_SEXES = frozenset({Sex.MALE_CASTRATED, Sex.FEMALE_SPAYED})

# The fields of an animal (animals.Animal), a group (animals.AnimalGroup) and the subject an
# accession copies from them (accessions.Subject) that a numeric result's reference interval is
# chosen by (results.intervals.Inputs): the species, the sex, and the basis of the age (the date
# of birth, or the estimated age, its unit and the day it was given). A correction to one of them
# says so in the record's history (core.history). A group has only its species of these.
INTERVAL_BASIS_FIELDS = frozenset(
    {
        "species",
        "sex",
        "birth_date",
        "estimated_age_value",
        "estimated_age_unit",
        "estimated_age_given_on",
    }
)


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


# The identifier schemes a laboratory usually meets for each broad group of species, most usual
# first: what the New animal form lists first once a species is chosen (animals.forms). Every other
# scheme stays offered after them. Keys are animals.models.TaxonomicGroup values; a group not named
# here has no usual scheme.
USUAL_SCHEMES = {
    "canine": ("microchip", "tattoo"),
    "feline": ("microchip", "tattoo"),
    "lagomorph": ("microchip", "tattoo"),
    "mustelid": ("microchip", "tattoo"),
    "rodent": ("microchip",),
    "equine": ("microchip", "registration", "brand"),
    "bovine": ("ain", "ear_tag", "nues_tag", "brand"),
    "ovine": ("ain", "ear_tag", "nues_tag"),
    "caprine": ("ain", "ear_tag", "nues_tag"),
    "porcine": ("ear_tag", "tattoo"),
    "cervid": ("ain", "ear_tag", "microchip"),
    "camelid": ("ain", "ear_tag", "microchip"),
}


def usual_schemes(group):
    """The identifier schemes usual for species of taxonomic group `group`, most usual first."""
    return USUAL_SCHEMES.get(group or "", ())


def sex_choices(species):
    """The sex values offered for an animal of `species`, in display order: all five when the
    species uses the neutered values, else male, female and unknown."""
    return [
        (value, label)
        for value, label in Sex.choices
        if species.neutered_sex_values or value not in NEUTERED_SEXES
    ]


SEX_NOT_OFFERED = gettext_noop("Choose a sex offered for %(species)s: %(sexes)s.")


def check_sex(species, sex):
    """Refuse a sex value that `species` does not offer. The refusal reads in English; its params
    carry the `species` and the values `offered` too, for a page that words it in the person's
    language (animals.wording.worded_sex_refusal)."""
    offered = sex_choices(species)
    if sex not in {value for value, _label in offered}:
        params = {
            "species": species.common_name.lower(),
            "sexes": ", ".join(label.lower() for _value, label in offered),
            "species_name": species.common_name,
            "offered": [value for value, _label in offered],
        }
        raise ValidationError(
            {"sex": ValidationError(SEX_NOT_OFFERED, code="sex_not_offered", params=params)}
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


class Age(NamedTuple):
    """An animal's age on a day: `days` exactly (a Decimal), and whether it rests on an estimate
    rather than a date of birth."""

    days: Decimal
    estimated: bool

    def describe(self):
        """The age as a person reads it, rounded down: "9 days", "5 weeks", "7 months", "3 years",
        "about ..." when estimated."""
        text = describe_days(self.days)
        return f"about {text}" if self.estimated else text


def age_at(on, *, birth_date=None, estimated_value=None, estimated_unit="", estimated_on=None):
    """The age on day `on` of an animal born on `birth_date`, or estimated to be
    `estimated_value` `estimated_unit`s old on `estimated_on`: an Age, or None when neither is
    recorded or `on` comes before the birth (or before the estimated age began).

    The one rule every record that copies an age uses (an accession's age at collection, an
    interval's age range): a date of birth counts the days between; an estimate adds the days
    since it was given, or takes away the days before."""
    if birth_date is not None:
        days = (on - birth_date).days
        return Age(Decimal(days), False) if days >= 0 else None
    if estimated_value is None or not estimated_unit or estimated_on is None:
        return None
    days = age_in_days(estimated_value, estimated_unit) + (on - estimated_on).days
    return Age(days, True) if days >= 0 else None


def age_parts(days):
    """`days` (a Decimal or int, not negative) in the largest unit that reads naturally, rounded
    down, as (count, AgeUnit): days under two weeks, weeks under two months, months under two years,
    else years."""
    days = Decimal(days)
    if days < 14:
        unit = AgeUnit.DAYS
    elif days < 2 * DAYS_PER_UNIT[AgeUnit.MONTHS]:
        unit = AgeUnit.WEEKS
    elif days < 2 * DAYS_PER_UNIT[AgeUnit.YEARS]:
        unit = AgeUnit.MONTHS
    else:
        unit = AgeUnit.YEARS
    return int(days // DAYS_PER_UNIT[unit]), unit


def describe_days(days):
    """`days` in words, by age_parts: "9 days", "1 day", "5 weeks"."""
    count, unit = age_parts(days)
    label = unit.label.lower()
    return f"{count} {label[:-1] if count == 1 else label}"
