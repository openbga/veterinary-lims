"""Accession-local external identities and ordered, append-only membership evidence."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop

from animals.models import KEY_MAX
from core.blank_text import NOT_BLANK_PATTERN

# Worded by the form that records a pool (accessions.pool_forms).
REFERENCE_FORMAT = gettext_noop(
    "Use up to 60 printable characters with at least one letter or digit."
)
REFERENCE_TAKEN = gettext_noop("This pool identifier is already on the accession.")


def original_receipt(specimen, subject):
    row = getattr(subject, "bulk_row", None)
    return row if row and row.specimen_id == specimen.pk else None


class Pool(models.Model):
    """An externally identified pool has one accession subject and one specimen."""

    subject = models.OneToOneField(
        "accessions.Subject", primary_key=True, on_delete=models.PROTECT, related_name="pool"
    )
    accession = models.ForeignKey(
        "accessions.Accession", on_delete=models.PROTECT, related_name="pools"
    )
    # Kept as written on the external record: any printable text.
    reference = models.CharField("External pool identifier", max_length=60)
    # The identifier as compared (animals.models.identifier_key: case, accents' composition,
    # spaces and punctuation ignored), so "P-07" and "p 07" are one pool on the accession.
    reference_key = models.CharField(max_length=KEY_MAX, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["accession", "reference_key"],
                name="pool_reference_per_accession",
                violation_error_message=REFERENCE_TAKEN,
            ),
            models.CheckConstraint(
                condition=~Q(reference_key="") & ~Q(reference__regex=r"[[:cntrl:]]"),
                name="pool_reference_format",
                violation_error_message=REFERENCE_FORMAT,
            ),
        ]


class PoolRevision(models.Model):
    """One complete membership list. The greatest revision number is the current list."""

    pool = models.ForeignKey(Pool, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    member_count = models.PositiveIntegerField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(fields=["pool", "number"], name="pool_revision_once"),
            models.CheckConstraint(condition=Q(member_count__gte=2), name="pool_multiple_members"),
            models.CheckConstraint(
                condition=Q(number=1, reason="") | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="pool_correction_reason",
            ),
        ]


class PoolMember(models.Model):
    """Keep the original subject even if a later list no longer refers to this specimen."""

    revision = models.ForeignKey(PoolRevision, on_delete=models.PROTECT, related_name="members")
    position = models.PositiveIntegerField()
    specimen = models.ForeignKey(
        "accessions.Specimen", on_delete=models.PROTECT, related_name="pool_memberships"
    )
    specimen_revision = models.PositiveIntegerField()
    subject = models.ForeignKey(
        "accessions.Subject", on_delete=models.PROTECT, related_name="pool_memberships"
    )

    @property
    def receipt_row(self):
        """Receipt metadata belongs to the exact original specimen and subject."""
        return original_receipt(self.specimen, self.subject)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["revision", "position"], name="pool_position_once"),
            models.UniqueConstraint(fields=["revision", "subject"], name="pool_subject_once"),
            models.UniqueConstraint(fields=["revision", "specimen"], name="pool_specimen_once"),
            models.CheckConstraint(condition=Q(position__gte=1), name="pool_position_positive"),
        ]
