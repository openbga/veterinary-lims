"""A target is one immutable revision. A dispatch requests its own local receipt.

An export holds the two files once, regardless of the number of dispatches. The only
mutable fields are a waiting dispatch's retry state. Audit events keep every transition.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from animals.models import CODE_MAX, CODE_PATTERN, code_format
from core.blank_text import NOT_BLANK_PATTERN
from terminology.models import SYSTEM_MAX, printed_text


class Target(models.Model):
    code = models.CharField(max_length=CODE_MAX, validators=[code_format])
    revision = models.PositiveIntegerField(default=1)
    enabled = models.BooleanField(default=False)
    system = models.CharField(max_length=SYSTEM_MAX, validators=[printed_text])
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        default_permissions = ()
        ordering = ["code", "-revision"]
        constraints = [
            models.UniqueConstraint(fields=["code", "revision"], name="export_target_revision"),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN, system__regex=NOT_BLANK_PATTERN),
                name="export_target_code_and_system",
            ),
        ]

    def __str__(self):
        return f"{self.code} · revision {self.revision}"


class Kind(models.TextChoices):
    REPORT_JSON = "report_json", "Report JSON"


class Export(models.Model):
    """The exact projection of the release and its separate map snapshot."""

    version = models.ForeignKey("reports.ReportVersion", on_delete=models.PROTECT)
    target = models.ForeignKey(Target, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24, choices=Kind.choices, default=Kind.REPORT_JSON)
    schema = models.CharField(max_length=60)
    payload = models.BinaryField()
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    maps = models.BinaryField()
    maps_sha256 = models.CharField(max_length=64)

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(
                fields=["version", "target", "kind"], name="export_once_per_revision"
            ),
            models.CheckConstraint(condition=Q(kind__in=Kind.values), name="export_kind"),
        ]


class State(models.TextChoices):
    WAITING = "waiting", "Waiting"
    HANDED_OFF = "handed_off", "Handed off locally"
    FAILED = "failed", "Failed"
    STOPPED = "stopped", "Stopped"


class StopReason(models.TextChoices):
    DISABLED = "disabled", "Target disabled"
    REVISED = "revised", "Target revision changed"
    DEMONSTRATION = "demonstration", "Demonstration records cannot be handed off"
    INTEGRITY = "integrity", "File verification failed"


class Dispatch(models.Model):
    export = models.ForeignKey(Export, on_delete=models.PROTECT, related_name="dispatches")
    previous = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="resend"
    )
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    requested_at = models.DateTimeField(default=timezone.now)
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=State.choices, default=State.WAITING)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=80, blank=True)
    stopped = models.CharField(max_length=24, choices=StopReason.choices, blank=True)

    class Meta:
        default_permissions = ()
        ordering = ["-requested_at", "-pk"]
        indexes = [
            models.Index(
                fields=["next_attempt_at", "id"],
                condition=Q(status="waiting"),
                name="export_due",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["export"], condition=Q(previous=None), name="export_one_original"
            ),
            models.CheckConstraint(
                condition=Q(previous=None, reason="")
                | Q(previous__isnull=False, reason__regex=NOT_BLANK_PATTERN),
                name="export_resend_reason",
            ),
            models.CheckConstraint(
                condition=Q(status=State.WAITING, next_attempt_at__isnull=False)
                | Q(
                    status__in=[State.HANDED_OFF, State.FAILED, State.STOPPED],
                    next_attempt_at__isnull=True,
                ),
                name="export_dispatch_due",
            ),
            models.CheckConstraint(
                condition=Q(status=State.STOPPED, stopped__in=StopReason.values)
                | (~Q(status=State.STOPPED) & Q(stopped="")),
                name="export_dispatch_stopped",
            ),
        ]

    def __str__(self):
        return f"Dispatch {self.pk}"


class Handoff(models.Model):
    """The protected local receipt. The dispatch owns the reference to the immutable files."""

    dispatch = models.OneToOneField(Dispatch, on_delete=models.PROTECT, related_name="receipt")
    handed_off_at = models.DateTimeField()
    handed_off_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        default_permissions = ()
