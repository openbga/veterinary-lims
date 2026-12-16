"""Permanent accession designations and signed, append-only histories per specimen."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

PARTY_MAX = 160
SEAL_MAX = 120
REASON_MAX = 1000


class LegalCase(models.Model):
    # The existing accession identifies the case. It keeps its own status and release history.
    accession = models.OneToOneField(
        "accessions.Accession", primary_key=True, on_delete=models.PROTECT, related_name="+"
    )
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    marked_name = models.TextField()
    marked_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        default_permissions = ()
        constraints = [
            models.CheckConstraint(
                condition=Q(marked_name__regex=NOT_BLANK_PATTERN), name="custody_marker_named"
            )
        ]


class CustodyEvent(models.Model):
    """An entry is numbered in signing order. A correction has a new number, retains the
    position of the transfer it corrects, and names the exact entry it replaces."""

    id = models.BigAutoField(primary_key=True)
    case = models.ForeignKey(LegalCase, on_delete=models.PROTECT, related_name="events")
    specimen = models.ForeignKey("accessions.Specimen", on_delete=models.PROTECT, related_name="+")
    number = models.PositiveIntegerField()
    transfer = models.PositiveIntegerField()
    corrects = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="correction"
    )
    handed_by = models.CharField(max_length=PARTY_MAX)
    handed_to = models.CharField(max_length=PARTY_MAX)
    occurred_at = models.DateTimeField()
    seal = models.CharField(max_length=SEAL_MAX)
    reason = models.CharField(max_length=REASON_MAX, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    signature = models.OneToOneField("core.SignOff", on_delete=models.PROTECT, related_name="+")

    class Meta:
        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=("specimen", "number"), name="custody_entry_number"),
            models.UniqueConstraint(
                fields=("specimen", "transfer"),
                condition=Q(corrects__isnull=True),
                name="custody_transfer_number",
            ),
            models.CheckConstraint(
                condition=Q(transfer__gt=0, number__gte=F("transfer")), name="custody_positive"
            ),
            models.CheckConstraint(
                condition=Q(corrects__isnull=True, reason="")
                | Q(corrects__isnull=False, reason__regex=NOT_BLANK_PATTERN),
                name="custody_correction_reason",
            ),
            models.CheckConstraint(
                condition=Q(
                    handed_by__regex=NOT_BLANK_PATTERN,
                    handed_to__regex=NOT_BLANK_PATTERN,
                    seal__regex=NOT_BLANK_PATTERN,
                )
                & ~Q(handed_by=F("handed_to")),
                name="custody_parties_and_seal",
            ),
        ]
