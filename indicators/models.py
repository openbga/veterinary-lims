"""A count and the records behind it are kept together. The overview reads only totals."""

from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import models
from django.db.models import Q

from core.blank_text import NOT_BLANK_PATTERN

from .months import following


class MonthlyRevision(models.Model):
    month = models.DateField()
    number = models.PositiveIntegerField()
    counted_at = models.DateTimeField()
    zone = models.CharField(max_length=100)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.TextField(blank=True)
    totals = models.JSONField()

    @property
    def counted_on(self):
        """The laboratory day of the count. An open order due before it was counted late."""
        return self.counted_at.astimezone(ZoneInfo(self.zone)).date()

    @property
    def kind(self):
        if self.number > 1:
            return "Recount"
        if self.counted_on > following(self.month):
            return "Catch-up"
        return "Month close"

    class Meta:
        ordering = ["-month", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["month", "number"], name="indicator_revision_once"),
            models.CheckConstraint(
                condition=Q(month__day=1)
                & (Q(number=1, reason="") | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN)),
                name="indicator_revision_month_reason",
            ),
        ]


class Member(models.Model):
    """One source row, even if several measures use it. Evidence holds the labels and
    timestamps as read, never client, animal or result details. All filters run in SQL."""

    revision = models.ForeignKey(MonthlyRevision, on_delete=models.PROTECT, related_name="members")
    family = models.CharField(max_length=16)
    record_id = models.PositiveBigIntegerField()
    outcome = models.CharField(max_length=16)
    section_code = models.CharField(max_length=64)
    reason_code = models.CharField(max_length=64)
    cancelled = models.BooleanField()
    evidence = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["revision", "family", "record_id"], name="indicator_member_once"
            ),
        ]
