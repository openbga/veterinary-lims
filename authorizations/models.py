"""Personal grants and their withdrawal history. Every row is append-only."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

DEFAULT_NOTICE = 30
MAX_NOTICE = 3652058  # Maximum distance between Python calendar dates.


class Action(models.TextChoices):
    ENTRY = "entry", "Enter results"
    REVIEW = "review", "Review results"
    BOTH = "both", "Enter and review"
    CERTIFICATION = "certification", "Proficiency certification"


class Recorded(models.Model):
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        abstract = True


class Authorization(Recorded):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=16, choices=Action)
    section = models.ForeignKey(
        "catalog.Section", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    test = models.ForeignKey(
        "catalog.Test", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    starts_on = models.DateField("First day")
    ends_on = models.DateField("Last day", null=True, blank=True)
    reference = models.CharField("Evidence reference", max_length=200)

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="authorization_action", condition=Q(action__in=Action.values)
            ),
            models.CheckConstraint(
                name="authorization_one_scope",
                condition=Q(test__isnull=True, section__isnull=False)
                | Q(test__isnull=False, section__isnull=True),
            ),
            models.CheckConstraint(
                name="authorization_certificate_test_end",
                condition=~Q(action=Action.CERTIFICATION)
                | Q(test__isnull=False, ends_on__isnull=False),
            ),
            models.CheckConstraint(
                name="authorization_dates",
                condition=Q(ends_on__isnull=True) | Q(ends_on__gte=F("starts_on")),
            ),
            models.CheckConstraint(
                name="authorization_reference",
                condition=Q(reference__regex=NOT_BLANK_PATTERN),
            ),
        ]
        indexes = [models.Index(fields=["ends_on"], name="authorization_end_idx")]


class Withdrawal(Recorded):
    authorization = models.OneToOneField(
        Authorization, on_delete=models.PROTECT, related_name="withdrawal"
    )
    reason = models.TextField(max_length=2000)

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="authorization_withdrawal_reason", condition=Q(reason__regex=NOT_BLANK_PATTERN)
            ),
        ]


class Notice(Recorded):
    """The latest revision sets the laboratory's notice period. No rows means 30 days."""

    revision = models.PositiveIntegerField(primary_key=True, editable=False)
    days = models.PositiveIntegerField("Notice period in days")

    class Meta:
        constraints = [
            models.CheckConstraint(
                name="authorization_notice_range",
                condition=Q(revision__gte=1, days__lte=MAX_NOTICE),
            ),
        ]
