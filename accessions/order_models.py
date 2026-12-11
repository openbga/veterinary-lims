"""Tests ordered on an accession's specimens.

An order (OrderedTest) is one catalog test asked for on one specimen. It keeps the test's revision
that was current when it was ordered (catalog.TestRevision), so results and reports keep what was
ordered whatever the catalog says later; how urgent it is (routine or STAT); who asked for it (the
submitter on the form, or the laboratory); and, when the test was ordered although the catalog does
not offer it for the animal's species or does not accept the specimen's type, the reason given, for
a supervisor to read later; and, when it was ordered as part of a panel, the panel's revision then
current (catalog.PanelRevision), so the order shows which panel it came from. It is cancelled with
a reason, never deleted.

Its status moves ordered, in progress, complete, reviewed; or cancelled. Ordering sets ordered and
cancelling sets cancelled; result entry and independent review set the others. A specimen has at
most one order of a test that is not cancelled (a partial unique index).

Every change goes through accessions.orders, which audits it and makes the accession's status
follow its orders; the database's own rules are in migration 0006.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

from .models import PERSON_NOTE, Priority

NARRATIVE_MAX = 2000


class OrderStatus(models.TextChoices):
    """Where an order stands. This item sets ordered and cancelled; entering results sets in
    progress and complete, and independent review sets reviewed."""

    ORDERED = "ordered", "Ordered"
    IN_PROGRESS = "in_progress", "In progress"
    COMPLETE = "complete", "Complete"
    REVIEWED = "reviewed", "Reviewed"
    CANCELLED = "cancelled", "Cancelled"


# Orders a section still has to work: they are on its worklist.
OPEN_STATUSES = (OrderStatus.ORDERED, OrderStatus.IN_PROGRESS)
# Orders with results entered: an accession with one is in progress (docs/product.md, Life cycle
# of an accession).
RESULTED_STATUSES = (OrderStatus.IN_PROGRESS, OrderStatus.COMPLETE, OrderStatus.REVIEWED)
# Orders that may still be cancelled: none of their results is entered yet.
CANCELLABLE_STATUSES = (OrderStatus.ORDERED,)


class RequestedBy(models.TextChoices):
    """Who asked for the test."""

    SUBMITTER = "submitter", "The submitter, on the submission form"
    LABORATORY = "laboratory", "The laboratory"


class OrderedTest(models.Model):
    accession = models.ForeignKey(
        "accessions.Accession", on_delete=models.PROTECT, related_name="orders", editable=False
    )
    specimen = models.ForeignKey(
        "accessions.Specimen", on_delete=models.PROTECT, related_name="orders"
    )
    test = models.ForeignKey("catalog.Test", on_delete=models.PROTECT, related_name="+")
    test_revision = models.ForeignKey(
        "catalog.TestRevision",
        on_delete=models.PROTECT,
        related_name="+",
        editable=False,
        verbose_name="test revision ordered",
    )
    # The panel the order came from, as it stood when it was ordered (catalog.PanelRevision), or
    # None for a test ordered on its own. Fixed once saved (migration 0032).
    panel_revision = models.ForeignKey(
        "catalog.PanelRevision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
        verbose_name="panel ordered",
    )
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.ROUTINE)
    requested_by = models.CharField(
        "Asked for by", max_length=20, choices=RequestedBy.choices, default=RequestedBy.SUBMITTER
    )
    outside_rule = models.BooleanField(
        "Ordered outside the catalog's rule",
        default=False,
        editable=False,
        help_text="The catalog did not offer the test for the animal's species, or the test does "
        "not accept the specimen's type, when it was ordered.",
    )
    outside_reason = models.TextField(
        "Reason for ordering outside the catalog's rule",
        max_length=NARRATIVE_MAX,
        blank=True,
        editable=False,
        help_text=f"Why the test is run although the catalog does not offer it here. {PERSON_NOTE}",
    )
    status = models.CharField(
        max_length=20, choices=OrderStatus.choices, default=OrderStatus.ORDERED, editable=False
    )
    cancel_reason = models.TextField("Reason for cancelling", blank=True, editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    revision = models.PositiveIntegerField(default=1)
    ordered_at = models.DateTimeField(default=timezone.now, editable=False)
    ordered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        verbose_name = "ordered test"
        ordering = ["accession", "specimen", "pk"]
        indexes = [
            models.Index(
                fields=["status", "accession"],
                name="orderedtest_open_idx",
                condition=Q(status__in=("ordered", "in_progress")),
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["specimen", "test"],
                condition=~Q(status="cancelled"),
                name="orderedtest_one_open_per_specimen",
                violation_error_message="This test is already ordered on this specimen.",
            ),
            models.CheckConstraint(
                condition=Q(status__in=OrderStatus.values),
                name="orderedtest_status_value",
                violation_error_message="Choose a status from the list.",
            ),
            models.CheckConstraint(
                condition=Q(priority__in=Priority.values),
                name="orderedtest_priority_value",
                violation_error_message="Choose routine or STAT.",
            ),
            models.CheckConstraint(
                condition=Q(requested_by__in=RequestedBy.values),
                name="orderedtest_requested_by_value",
                violation_error_message="Choose who asked for the test.",
            ),
            models.CheckConstraint(
                condition=Q(outside_rule=True, outside_reason__regex=NOT_BLANK_PATTERN)
                | Q(outside_rule=False, outside_reason=""),
                name="orderedtest_outside_with_reason",
                violation_error_message="A test ordered outside the catalog's rule records why; "
                "one inside it records no reason.",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        status="cancelled",
                        cancelled_at__isnull=False,
                        cancelled_by__isnull=False,
                    )
                    & Q(cancel_reason__regex=NOT_BLANK_PATTERN)
                )
                | (
                    ~Q(status="cancelled")
                    & Q(cancelled_at__isnull=True, cancelled_by__isnull=True, cancel_reason="")
                ),
                name="orderedtest_cancelled_with_reason",
                violation_error_message="A cancelled order records who cancelled it, when and why.",
            ),
        ]

    def __str__(self):
        return f"{self.specimen_id}/{self.test_id}"

    @property
    def is_open(self):
        return self.status in OPEN_STATUSES

    @property
    def is_cancelled(self):
        return self.status == OrderStatus.CANCELLED

    @property
    def is_cancellable(self):
        return self.status in CANCELLABLE_STATUSES

    @property
    def is_stat(self):
        return self.priority == Priority.STAT

    @property
    def test_code(self):
        """The test's code as the revision ordered froze it."""
        return self.test_revision.content["test"]["code"]

    @property
    def panel_code(self):
        """The code of the panel the order came from, as its revision froze it, or ""."""
        return self.panel_revision.code if self.panel_revision_id else ""

    @property
    def panel_name(self):
        """The name of the panel the order came from, as its revision froze it, or ""."""
        return self.panel_revision.name if self.panel_revision_id else ""

    @property
    def test_name(self):
        """The test's name as the revision ordered froze it."""
        return self.test_revision.content["test"]["name"]
