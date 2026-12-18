"""A hold has either a catalog test or a fixed selection of one accession's orders."""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from core.blank_text import NOT_BLANK_PATTERN

REASON_MAX = 1000
REFERENCE_MAX = 160


class Hold(models.Model):
    test = models.ForeignKey("catalog.Test", null=True, on_delete=models.PROTECT, related_name="+")
    accession = models.ForeignKey(
        "accessions.Accession", null=True, on_delete=models.PROTECT, related_name="+"
    )
    order_count = models.PositiveIntegerField()
    starts_on = models.DateField()
    ends_on = models.DateField()
    zone = models.CharField(max_length=100)
    reason = models.CharField(max_length=REASON_MAX)
    reference = models.CharField(max_length=REFERENCE_MAX, blank=True)
    placed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    placed_at = models.DateTimeField()

    class Meta:
        ordering = ("-pk",)
        constraints = [
            models.CheckConstraint(
                condition=Q(test__isnull=False, accession__isnull=True, order_count=0)
                | Q(test__isnull=True, accession__isnull=False, order_count__gt=0),
                name="hold_one_scope",
            ),
            models.CheckConstraint(condition=Q(ends_on__gte=F("starts_on")), name="hold_days"),
            models.CheckConstraint(
                condition=Q(reason__regex=NOT_BLANK_PATTERN), name="hold_reason"
            ),
        ]
        indexes = [models.Index(fields=("ends_on", "starts_on"))]

    def __str__(self):
        return f"Hold {self.pk}"

    @property
    def scope(self):
        return self.test.code if self.test_id else self.accession.number


class HeldOrder(models.Model):
    hold = models.ForeignKey(Hold, on_delete=models.PROTECT, related_name="selection")
    order = models.ForeignKey("accessions.OrderedTest", on_delete=models.PROTECT, related_name="+")

    class Meta:
        constraints = [models.UniqueConstraint(fields=("hold", "order"), name="held_order_once")]


class Lift(models.Model):
    hold = models.OneToOneField(Hold, on_delete=models.PROTECT, related_name="lift")
    reason = models.CharField(max_length=REASON_MAX)
    lifted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    lifted_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(reason__regex=NOT_BLANK_PATTERN), name="lift_reason")
        ]
