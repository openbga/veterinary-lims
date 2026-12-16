"""Attributable case assignment and preliminary report deadline history."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

REASON_MAX = 1000
MAX_PRELIMINARY_HOURS = 8760


class CaseAssignment(models.Model):
    order = models.ForeignKey(
        "accessions.OrderedTest", on_delete=models.PROTECT, related_name="case_assignments"
    )
    number = models.PositiveIntegerField()
    pathologist = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)
    reason = models.CharField(max_length=REASON_MAX, blank=True)

    class Meta:
        ordering = ("order", "-number")
        constraints = [
            models.UniqueConstraint(fields=("order", "number"), name="case_assignment_version"),
            models.CheckConstraint(
                condition=Q(number=1, pathologist__isnull=False, reason="")
                | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="case_assignment_reason",
            ),
        ]


class PreliminaryReportDeadline(models.Model):
    number = models.PositiveIntegerField(unique=True)
    hours = models.PositiveSmallIntegerField(null=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)
    reason = models.CharField(max_length=REASON_MAX, blank=True)

    class Meta:
        ordering = ("-number",)
        constraints = [
            models.CheckConstraint(
                condition=Q(number=1, hours__isnull=False, reason="")
                | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="preliminary_deadline_reason",
            ),
            models.CheckConstraint(
                condition=Q(hours__isnull=True) | Q(hours__range=(1, MAX_PRELIMINARY_HOURS)),
                name="preliminary_deadline_hours",
            ),
        ]
