"""Independent review of an order's results, and each time an order is marked complete.

An OrderCompletion is written each time results.services.complete_order marks an order complete:
who and when, numbered from 1 for the order. The latest one says since when a complete order has
waited for review (the review queue and the dashboard's oldest time). The turnaround app keeps
only the first completion, for its targets; this keeps every one, since an order returned to the
entrant is completed again.

A Review is one decision of a holder of the capability Can review and release results
(results.permissions.REVIEW_CAPABILITY) on a complete order, numbered from 1 for the order:
accepted, which makes the order reviewed and locks its results, or returned to the entrant with a
reason, which puts it back in progress until it is marked complete again. It names the order's
revision it was decided on, and who decided and when. Someone who entered or changed any value of
the order (a ResultRevision's author, the first entries included) never reviews it.

Both are kept as written, never changed or deleted. The database holds these rules and the lock of
a reviewed order (migration 0004): who may review (the capability), the reasons and the
comparisons with what the page showed are results.reviews'.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

REVIEW_PERSON_NOTE = (
    "Do not repeat a person's name or contact details here; it is kept in the order's history."
)


class Decision(models.TextChoices):
    """What a review decided."""

    ACCEPTED = "accepted", "Accepted"
    RETURNED = "returned", "Returned to the entrant"


class Review(models.Model):
    """One review of a complete order: accepted, or returned to the entrant with a reason."""

    order = models.ForeignKey(
        "accessions.OrderedTest", on_delete=models.PROTECT, related_name="reviews", editable=False
    )
    number = models.PositiveIntegerField(editable=False)
    decision = models.CharField(max_length=20, choices=Decision.choices, editable=False)
    reason = models.TextField(
        "Reason for returning",
        blank=True,
        editable=False,
        help_text=f"Required to return the order to the entrant. {REVIEW_PERSON_NOTE}",
    )
    # The order's revision the decision was taken on: the results, comment and status the
    # reviewer saw (results.reviews compares it under the order's lock).
    order_revision = models.PositiveIntegerField(editable=False)
    # The exact selected revisions in print order, or NULL for no images (also old reviews).
    image_manifest = models.JSONField(null=True, editable=False)
    sign_off = models.OneToOneField(
        "core.SignOff",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    reviewed_at = models.DateTimeField(default=timezone.now, editable=False)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        verbose_name = "review"
        ordering = ["order", "number"]
        constraints = [
            models.UniqueConstraint(fields=["order", "number"], name="review_order_number"),
            models.CheckConstraint(
                condition=Q(number__gte=1, order_revision__gte=1), name="review_numbers_positive"
            ),
            models.CheckConstraint(
                condition=Q(decision__in=Decision.values),
                name="review_decision_value",
                violation_error_message="A review accepts the order or returns it.",
            ),
            models.CheckConstraint(
                condition=Q(decision=Decision.ACCEPTED, reason="")
                | Q(decision=Decision.RETURNED, reason__regex=NOT_BLANK_PATTERN),
                name="review_reason_for_return",
                violation_error_message="A returned order says why; an accepted one gives no "
                "reason.",
            ),
        ]
        indexes = [
            models.Index(fields=["reviewed_by", "order"], name="review_reviewer_idx"),
        ]

    def __str__(self):
        return f"Review {self.number} of {self.order_id}"

    @property
    def is_accepted(self):
        return self.decision == Decision.ACCEPTED


class OrderCompletion(models.Model):
    """An order marked complete (results.services.complete_order): who and when."""

    order = models.ForeignKey(
        "accessions.OrderedTest",
        on_delete=models.PROTECT,
        related_name="completions",
        editable=False,
    )
    number = models.PositiveIntegerField(editable=False)
    completed_at = models.DateTimeField(default=timezone.now, editable=False)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        verbose_name = "order completion"
        ordering = ["order", "number"]
        constraints = [
            models.UniqueConstraint(fields=["order", "number"], name="ordercompletion_number"),
            models.CheckConstraint(
                condition=Q(number__gte=1), name="ordercompletion_number_positive"
            ),
        ]

    def __str__(self):
        return f"Completion {self.number} of {self.order_id}"
