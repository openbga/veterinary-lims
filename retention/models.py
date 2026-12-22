"""Administrative history on existing specimens. Each change is a new row."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core.blank_text import NOT_BLANK_PATTERN


class Entry(models.Model):
    recorded_at = models.DateTimeField(editable=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )
    reason = models.CharField(max_length=1000, blank=True)

    class Meta:
        abstract = True


class RetentionClass(Entry):
    """One version of a test's local class. No test has a default class."""

    test = models.ForeignKey(
        "catalog.Test", on_delete=models.PROTECT, related_name="retention_classes"
    )
    number = models.PositiveIntegerField()
    name = models.CharField(max_length=80)
    days = models.PositiveIntegerField()
    positive_days = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["test", "number"], name="retention_class_version"),
            models.CheckConstraint(
                condition=Q(
                    number__gt=0,
                    days__gt=0,
                    name__regex=NOT_BLANK_PATTERN,
                    reason__regex=NOT_BLANK_PATTERN,
                )
                & (Q(positive_days__isnull=True) | Q(positive_days__gt=F("days"))),
                name="retention_class_complete",
            ),
        ]

    @property
    def periods(self):
        standard = f"Standard {self.days} days"
        return (
            f"{standard} · Positive {self.positive_days} days" if self.positive_days else standard
        )

    def __str__(self):
        return f"{self.name} (v{self.number})"


class Schedule(Entry):
    """A supervisor's dated review, with one AppliedClass per reported order."""

    specimen = models.ForeignKey("accessions.Specimen", on_delete=models.PROTECT)
    specimen_revision = models.PositiveIntegerField()
    accession_revision = models.PositiveIntegerField()
    report = models.ForeignKey("reports.ReportVersion", on_delete=models.PROTECT)
    zone = models.CharField(max_length=100)
    released_on = models.DateField()
    due_on = models.DateField()

    class Meta:
        indexes = [models.Index(fields=["specimen", "-id"], name="retention_last_schedule")]
        constraints = [
            models.CheckConstraint(
                condition=Q(due_on__gt=F("released_on"), reason__regex=NOT_BLANK_PATTERN),
                name="retention_schedule_complete",
            ),
        ]


class AppliedClass(models.Model):
    """The report row and class are immutable. Null means the class has just one period."""

    schedule = models.ForeignKey(Schedule, on_delete=models.PROTECT, related_name="bindings")
    reported_order = models.ForeignKey("reports.ReportedOrder", on_delete=models.PROTECT)
    policy = models.ForeignKey(RetentionClass, on_delete=models.PROTECT)
    positive = models.BooleanField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["schedule", "reported_order"], name="retention_one_class"
            ),
        ]

    @property
    def days(self):
        return self.policy.positive_days if self.positive else self.policy.days


class Kind(models.TextChoices):
    LOCATION = "location", "Location recorded"
    CORRECTION = "correction", "Location corrected"
    DISPOSAL = "disposal", "Disposal recorded"
    WITHDRAWAL = "withdrawal", "Disposal entry withdrawn"


LOCATIONS = (Kind.LOCATION, Kind.CORRECTION)


class Event(Entry):
    """The account and time of entry are independent of a past event's local date and time."""

    specimen = models.ForeignKey("accessions.Specimen", on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    occurred_at = models.DateTimeField(null=True, blank=True)
    location = models.CharField(max_length=80, blank=True)
    schedule = models.ForeignKey(Schedule, null=True, blank=True, on_delete=models.PROTECT)
    corrects = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT)

    @property
    def audit_action(self):
        """The audit action that records this event (core.history.ACTION_KINDS)."""
        return f"retention.{self.kind}"

    class Meta:
        indexes = [models.Index(fields=["specimen", "-id"], name="retention_last_event")]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind=Kind.WITHDRAWAL, occurred_at__isnull=True)
                    | Q(
                        kind__in=(*LOCATIONS, Kind.DISPOSAL),
                        occurred_at__isnull=False,
                        occurred_at__lte=F("recorded_at"),
                    )
                )
                & (
                    Q(kind__in=LOCATIONS, location__regex=NOT_BLANK_PATTERN)
                    | Q(kind__in=(Kind.DISPOSAL, Kind.WITHDRAWAL), location="")
                )
                & (
                    Q(kind=Kind.DISPOSAL, schedule__isnull=False)
                    | (~Q(kind=Kind.DISPOSAL) & Q(schedule__isnull=True))
                )
                & (
                    Q(
                        kind__in=(Kind.CORRECTION, Kind.WITHDRAWAL),
                        corrects__isnull=False,
                        reason__regex=NOT_BLANK_PATTERN,
                    )
                    | Q(kind__in=(Kind.LOCATION, Kind.DISPOSAL), corrects__isnull=True, reason="")
                ),
                name="retention_event_complete",
            ),
        ]
