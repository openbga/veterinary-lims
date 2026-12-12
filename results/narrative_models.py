"""Personal, append-only text snippets. The owner writes every version."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN


class NarrativeSnippet(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    series = models.UUIDField(default=uuid.uuid4, editable=False)
    number = models.PositiveIntegerField(default=1, editable=False)
    title = models.CharField(max_length=80)
    text = models.TextField()
    retired = models.BooleanField(default=False)
    reason = models.TextField(blank=True)
    recorded_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ("title", "pk")
        constraints = [
            models.UniqueConstraint(fields=["series", "number"], name="narrative_snippet_version"),
            models.CheckConstraint(
                condition=Q(title__regex=NOT_BLANK_PATTERN, text__regex=NOT_BLANK_PATTERN),
                name="narrative_snippet_text",
            ),
            models.CheckConstraint(
                condition=Q(number=1, reason="", retired=False)
                | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="narrative_snippet_change_reason",
            ),
        ]
