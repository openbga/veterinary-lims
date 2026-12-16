"""Append-only portal declarations and their separate, one-time receipts."""

from django.conf import settings
from django.db import models

from core.blank_text import NOT_BLANK_PATTERN
from core.numbering import Counter


class RequestCounter(Counter):
    """One series of public request numbers for the laboratory."""


class Submission(models.Model):
    number = models.CharField(max_length=24, unique=True)
    token = models.UUIDField(unique=True)
    submitted_at = models.DateTimeField()
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    client = models.ForeignKey("clients.Client", on_delete=models.PROTECT)
    site = models.ForeignKey("clients.ClientSite", null=True, on_delete=models.PROTECT)
    # List labels, like the rest of the original copy, never follow later name changes.
    organization = models.CharField(max_length=255)
    sender = models.CharField(max_length=305)
    site_name = models.CharField(max_length=255, blank=True)
    reference = models.CharField(max_length=60, blank=True)
    declaration = models.JSONField()
    requisition = models.BinaryField()

    class Meta:
        ordering = ("-submitted_at", "-pk")
        indexes = [
            models.Index(fields=("client", "site", "submitted_at")),
            models.Index(fields=("submitted_by", "submitted_at")),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(number__regex=r"^RQ-[0-9]{6,}$"),
                name="submission_number_format",
            ),
        ]

    def __str__(self):
        return self.number


class Receipt(models.Model):
    submission = models.OneToOneField(Submission, on_delete=models.PROTECT)
    accession = models.OneToOneField("accessions.Accession", on_delete=models.PROTECT)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    receiver = models.CharField(max_length=305)
    received_at = models.DateTimeField()
    actual = models.JSONField()
    differences = models.JSONField()
    reason = models.TextField(blank=True, max_length=1000)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(differences=[]) | models.Q(reason__regex=NOT_BLANK_PATTERN),
                name="submission_difference_reason",
            )
        ]
