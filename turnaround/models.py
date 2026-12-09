"""Laboratory business calendar, numeric targets and the first recorded order completion."""

from django.db import models
from django.db.models import Q

from core.blank_text import NOT_BLANK_PATTERN

MONDAY_TO_FRIDAY = 0b0011111
MAX_BUSINESS_DAYS = 32767


class WorkingWeek(models.Model):
    # The default calendar needs no configuration record on a new installation.
    id = models.SmallIntegerField(primary_key=True, default=1)
    mask = models.PositiveSmallIntegerField(default=MONDAY_TO_FRIDAY)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(id=1, mask__range=(1, 127), revision__gte=1),
                name="turnaround_valid_week",
            )
        ]

    @property
    def weekdays(self):
        return tuple(day for day in range(7) if self.mask & (1 << day))


class Holiday(models.Model):
    day = models.DateField()
    name = models.CharField(max_length=120)
    active = models.BooleanField(default=True)
    is_demo = models.BooleanField(default=False, editable=False)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["day", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["day"],
                condition=Q(active=True),
                name="turnaround_one_holiday_per_day",
                violation_error_message="An active holiday already uses this date.",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN, revision__gte=1),
                name="turnaround_valid_holiday",
            ),
        ]

    def __str__(self):
        return self.name


class Target(models.Model):
    # The catalog keeps the code for good, including after a test is retired.
    test = models.OneToOneField(
        "catalog.Test", to_field="code", on_delete=models.PROTECT, related_name="turnaround_target"
    )
    business_days = models.PositiveSmallIntegerField(null=True, blank=True)
    is_demo = models.BooleanField(default=False, editable=False)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["test_id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(business_days__lte=MAX_BUSINESS_DAYS, revision__gte=1),
                name="turnaround_valid_target",
            )
        ]


class Completion(models.Model):
    """Recorded in the status transition's transaction. Older completions have no known time."""

    order = models.OneToOneField(
        "accessions.OrderedTest",
        primary_key=True,
        on_delete=models.PROTECT,
        related_name="turnaround_completion",
    )
    completed_at = models.DateTimeField(null=True, editable=False)
