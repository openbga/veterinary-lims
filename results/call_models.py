"""A call names precisely the result revisions given, even after later corrections."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN


class CallMethod(models.TextChoices):
    PHONE = "phone", "Telephone"
    IN_PERSON = "in_person", "In person"


class ResultCall(models.Model):
    """The original caller stays on each correction. The recorder takes responsibility for it."""

    accession = models.ForeignKey(
        "accessions.Accession", on_delete=models.PROTECT, related_name="result_calls"
    )
    caller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    called_at = models.DateTimeField()
    recipient = models.CharField(max_length=200)
    method = models.CharField(max_length=10, choices=CallMethod.choices)
    read_back = models.BooleanField()
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    recorded_at = models.DateTimeField(default=timezone.now)
    replaces = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="replacement"
    )
    reason = models.TextField(blank=True)
    # Zero only on a withdrawal. The database checks the count at commit and keeps the
    # call and its links immutable, so even a later insert cannot change what was said.
    line_count = models.PositiveIntegerField()

    class Meta:
        ordering = ("recorded_at", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(method__in=CallMethod.values, recipient__regex=NOT_BLANK_PATTERN),
                name="resultcall_method_and_recipient",
            ),
            models.CheckConstraint(
                condition=Q(called_at__lte=F("recorded_at")), name="resultcall_time"
            ),
            models.CheckConstraint(
                condition=Q(
                    replaces__isnull=True,
                    reason="",
                    line_count__gt=0,
                    caller=F("recorded_by"),
                )
                | Q(replaces__isnull=False, reason__regex=NOT_BLANK_PATTERN),
                name="resultcall_correction",
            ),
        ]

    @property
    def withdrawn(self):
        return self.line_count == 0


class CallLine(models.Model):
    """An immutable link from a call to a value on the same accession."""

    call = models.ForeignKey(ResultCall, on_delete=models.PROTECT, related_name="lines")
    revision = models.ForeignKey(
        "results.ResultRevision", on_delete=models.PROTECT, related_name="call_lines"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["call", "revision"], name="callline_once"),
        ]
