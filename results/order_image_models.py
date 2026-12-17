"""Originals belong to the order. A print copy never changes, even after withdrawal."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

CAPTION_MAX = 240


class OrderFile(models.Model):
    """One inspected attachment. Only images have a metadata-free print copy."""

    attachment = models.OneToOneField(
        "attachments.Attachment", primary_key=True, on_delete=models.PROTECT, related_name="+"
    )
    order = models.ForeignKey(
        "accessions.OrderedTest", on_delete=models.PROTECT, related_name="order_files"
    )
    rendition = models.BinaryField(null=True)
    sha256 = models.CharField(max_length=64, blank=True, editable=False)
    width = models.PositiveSmallIntegerField(default=0, editable=False)
    height = models.PositiveSmallIntegerField(default=0, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(rendition__isnull=True, width=0, height=0, sha256="")
                | Q(
                    rendition__isnull=False,
                    width__range=(1, 1200),
                    height__range=(1, 1200),
                    sha256__regex="^[0-9a-f]{64}$",
                ),
                name="order_file_rendition",
            )
        ]

    @property
    def is_image(self):
        return bool(self.sha256)


class OrderFileRevision(models.Model):
    """The initial caption and selection, each change, and the single withdrawal."""

    file = models.ForeignKey(OrderFile, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField(editable=False)
    order_revision = models.PositiveIntegerField(editable=False)
    caption = models.CharField(max_length=CAPTION_MAX, blank=True, editable=False)
    selected = models.BooleanField(default=False, editable=False)
    withdrawn = models.BooleanField(default=False, editable=False)
    reason = models.TextField(blank=True, editable=False)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    changed_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ("file_id", "number")
        constraints = [
            models.UniqueConstraint(fields=("file", "number"), name="order_file_revision"),
            models.CheckConstraint(
                condition=Q(number=1, withdrawn=False)
                | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="order_file_change_reason",
            ),
            models.CheckConstraint(
                condition=Q(caption__regex=NOT_BLANK_PATTERN) | Q(caption="", selected=False),
                name="order_file_selection_caption",
            ),
            models.CheckConstraint(
                condition=Q(selected=False) | Q(withdrawn=False), name="order_file_active_selection"
            ),
        ]
