"""Permanent receipt evidence for many animals. Each reference belongs to one accession."""

from django.db import models
from django.db.models import Q

from animals.models import KEY_MAX


class BulkReceipt(models.Model):
    accession = models.OneToOneField(
        "accessions.Accession", primary_key=True, on_delete=models.PROTECT, related_name="bulk"
    )
    nonce = models.UUIDField(unique=True, editable=False)
    source_sha256 = models.CharField(max_length=64, editable=False)
    row_count = models.PositiveSmallIntegerField(editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(row_count__gte=1), name="bulk_animals_present"),
            models.CheckConstraint(
                condition=Q(source_sha256__regex="^[0-9a-f]{64}$"), name="bulk_source_digest"
            ),
        ]


class BulkRow(models.Model):
    """Which subject and original specimen a row created, even after later corrections."""

    receipt = models.ForeignKey(BulkReceipt, on_delete=models.PROTECT, related_name="rows")
    subject = models.OneToOneField(
        "accessions.Subject", on_delete=models.PROTECT, related_name="bulk_row"
    )
    specimen = models.OneToOneField(
        "accessions.Specimen", on_delete=models.PROTECT, related_name="bulk_row"
    )
    is_tube = models.BooleanField()
    reference = models.CharField(max_length=60)
    reference_key = models.CharField(max_length=KEY_MAX, editable=False)

    @property
    def label(self):
        return f"Tube {self.reference}" if self.is_tube else self.reference

    class Meta:
        ordering = ["subject__sequence"]
        constraints = [
            models.UniqueConstraint(
                fields=["receipt", "reference_key"], name="bulk_reference_once"
            ),
            models.CheckConstraint(
                condition=~Q(reference_key="") & ~Q(reference=""), name="bulk_reference_given"
            ),
        ]


def has_bulk_register():
    """Historical writers and reads can run before 0053. Never cache across migrations."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass(%s)", [BulkRow._meta.db_table])
        return cursor.fetchone()[0] is not None


def references_at_receipt(accession_id):
    if not has_bulk_register():
        return {}
    return {
        row.subject.sequence: {
            "reference": row.reference,
            "tube": row.is_tube,
            "specimen": row.specimen.display_code,
        }
        for row in BulkRow.objects.filter(receipt_id=accession_id).select_related(
            "subject", "specimen"
        )
    }
