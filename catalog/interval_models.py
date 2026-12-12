"""Reference intervals: the limits a numeric component's result is compared with, for a species and,
optionally, a sex, an age range and a breed, in use from one day until it is ended.

The product ships none (roadmap open decision 2): they are the laboratory's own, and the
demonstration's are invented and marked `is_demo`, which every page that shows one prints as
"Demonstration values".

An interval is a stable record a result can name. What it applies to (its component, species,
sex, age range and breed), its limits, its unit, its first day and whether it is a demonstration
value never change once saved: a wrong interval is ended and another added. Only the source text
can be corrected, and the interval can be ended; nothing deletes one, so ending is the only way an
interval stops applying (catalog.intervals; the database refuses the rest: migration 0006).

The matching rule, the order of specificity and the refusal of two intervals that would match the
same subject equally are in catalog.intervals.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from animals.vocabulary import AgeUnit, Sex
from core.blank_text import NOT_BLANK_PATTERN

# A limit's digits: up to 12 before the decimal point and 6 after it.
LIMIT_WHOLE_DIGITS = 12
LIMIT_DECIMALS = 6
AGE_DECIMALS = 2
AGE_WHOLE_DIGITS = 6  # what a form's age field holds: 8 digits, 2 after the point


class IntervalSex(models.TextChoices):
    """The sex an interval is kept for. Male and Female cover the castrated and spayed animals
    too; Castrated male and Spayed female cover only those (catalog.intervals.sex_matches). The
    values are animals.vocabulary.Sex's, so a subject's sex compares with them directly."""

    MALE = Sex.MALE.value, "Male, intact or castrated"
    FEMALE = Sex.FEMALE.value, "Female, intact or spayed"
    MALE_CASTRATED = Sex.MALE_CASTRATED.value, "Castrated male"
    FEMALE_SPAYED = Sex.FEMALE_SPAYED.value, "Spayed female"


class ExactDecimalField(models.DecimalField):
    """A PostgreSQL numeric with no fixed scale, so a limit keeps the decimal places it was typed
    with: 0.50 stays 0.50 and prints so, and compares equal to 0.5. max_digits and decimal_places
    are what a form accepts; the database checks the same bounds (migration 0006)."""

    def db_type(self, connection):
        return "numeric"


class ReferenceInterval(models.Model):
    component = models.ForeignKey(
        "catalog.Component",
        on_delete=models.PROTECT,
        related_name="reference_intervals",
        help_text="The numeric component whose results the interval is compared with.",
    )
    species = models.ForeignKey(
        "animals.Species",
        on_delete=models.PROTECT,
        related_name="reference_intervals",
        help_text="The species the interval is for.",
    )
    sex = models.CharField(
        max_length=20,
        blank=True,
        choices=IntervalSex.choices,
        help_text="Optional. Leave empty for every sex.",
    )
    # The age range in days: from `age_from_days` (inclusive) to under `age_under_days`
    # (exclusive), either open; both empty when the interval is for every age. The unit each limit
    # was typed in is kept to show it the same way (6 months is kept as 182.625 days).
    age_from_days = models.DecimalField(
        "Age from (days)", max_digits=14, decimal_places=6, null=True, blank=True
    )
    age_from_unit = models.CharField(max_length=10, blank=True, choices=AgeUnit.choices)
    age_under_days = models.DecimalField(
        "Age under (days)", max_digits=14, decimal_places=6, null=True, blank=True
    )
    age_under_unit = models.CharField(max_length=10, blank=True, choices=AgeUnit.choices)
    breed = models.ForeignKey(
        "animals.Breed",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reference_intervals",
        help_text="Optional. Leave empty for every breed.",
    )
    low = ExactDecimalField(
        "Low limit",
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        null=True,
        blank=True,
        help_text="Optional when a high limit is given. Kept as typed, for example 0.50.",
    )
    high = ExactDecimalField(
        "High limit",
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        null=True,
        blank=True,
        help_text="Optional when a low limit is given. Kept as typed.",
    )
    critical_low = ExactDecimalField(
        "Critical low limit",
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        null=True,
        blank=True,
    )
    critical_high = ExactDecimalField(
        "Critical high limit",
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        null=True,
        blank=True,
    )
    # The component's unit when the interval was saved: a component's unit does not change while
    # one of its intervals has no end (migration 0006), so the limits and the results agree.
    unit = models.ForeignKey(
        "catalog.Unit",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reference_intervals",
    )
    source = models.CharField(
        max_length=200,
        help_text="Where the limits come from, as the laboratory writes it: its own study, a "
        "manufacturer's insert or a publication.",
    )
    valid_from = models.DateField(
        "In use from", help_text="The first day results are compared with this interval."
    )
    # Exclusive: the first day the interval no longer applies. Equal to valid_from for an
    # interval ended before it was ever in use.
    valid_to = models.DateField(
        "Ends on",
        null=True,
        blank=True,
        help_text="Optional. The first day the interval no longer applies.",
    )
    is_demo = models.BooleanField("Demonstration values", default=False, editable=False)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["component", "species", "-valid_from", "pk"]
        indexes = [
            models.Index(fields=["component", "species"], name="refinterval_component_species")
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(low__isnull=False) | Q(high__isnull=False),
                name="refinterval_has_limit",
                violation_error_message="Give a low limit, a high limit or both.",
            ),
            models.CheckConstraint(
                condition=Q(low__isnull=True) | Q(high__isnull=True) | Q(low__lte=models.F("high")),
                name="refinterval_low_not_above_high",
                violation_error_message="The low limit cannot be above the high limit.",
            ),
            models.CheckConstraint(
                condition=Q(critical_low__lte=models.F("critical_high")),
                name="refinterval_critical_order",
                violation_error_message=(
                    "The critical low limit cannot exceed the critical high limit."
                ),
            ),
            models.CheckConstraint(
                condition=Q(sex="") | Q(sex__in=IntervalSex.values),
                name="refinterval_sex",
                violation_error_message="Choose a sex from the list.",
            ),
            models.CheckConstraint(
                condition=(
                    Q(age_from_days__isnull=True, age_from_unit="")
                    # isnull=False keeps a unit without an age from passing as SQL's unknown.
                    | Q(
                        age_from_days__isnull=False,
                        age_from_days__gte=0,
                        age_from_unit__in=AgeUnit.values,
                    )
                ),
                name="refinterval_age_from",
                violation_error_message="Give the lower age with its unit, or neither.",
            ),
            models.CheckConstraint(
                condition=(
                    Q(age_under_days__isnull=True, age_under_unit="")
                    | Q(
                        age_under_days__isnull=False,
                        age_under_days__gt=0,
                        age_under_unit__in=AgeUnit.values,
                    )
                ),
                name="refinterval_age_under",
                violation_error_message="Give the upper age with its unit, or neither.",
            ),
            models.CheckConstraint(
                condition=Q(age_from_days__isnull=True)
                | Q(age_under_days__isnull=True)
                | Q(age_from_days__lt=models.F("age_under_days")),
                name="refinterval_age_order",
                violation_error_message="The upper age must be above the lower age.",
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=models.F("valid_from")),
                name="refinterval_dates",
                violation_error_message="The end cannot be before the first day in use.",
            ),
            models.CheckConstraint(
                condition=Q(source__regex=NOT_BLANK_PATTERN),
                name="refinterval_source_given",
                violation_error_message="Say where the limits come from.",
            ),
        ]

    def __str__(self):
        return f"{self.component} · {self.species}"

    # What pages show of an interval, as catalog.intervals words it.

    @property
    def limits_display(self):
        from .intervals import limits_label

        return limits_label(self)

    @property
    def critical_display(self):
        from .intervals import critical_label

        return critical_label(
            self.critical_low, self.critical_high, self.unit.symbol if self.unit_id else ""
        )

    @property
    def sex_display(self):
        from .intervals import sex_label

        return sex_label(self)

    @property
    def age_display(self):
        from .intervals import age_range_label

        return age_range_label(self)

    @property
    def breed_display(self):
        from .intervals import EVERY_BREED

        return self.breed.name if self.breed_id else EVERY_BREED

    @property
    def subject_display(self):
        from .intervals import subject_label

        return subject_label(self)

    @property
    def state(self):
        """("in_use" | "scheduled" | "ended", label) today."""
        from .intervals import status

        return status(self)

    @property
    def state_label(self):
        return self.state[1]

    @property
    def state_tone(self):
        return {"in_use": "success", "scheduled": "info"}.get(self.state[0], "neutral")

    @property
    def has_ended(self):
        return self.state[0] == "ended"
