"""One append-only history for each order sent out. A returned report belongs to
exactly one entry in that history. The current register controls deadlines, while
the name on a result comes from its source and survives a rename or retirement.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_noop

from animals.models import CODE_MAX, CODE_PATTERN, code_format
from core.blank_text import NOT_BLANK_PATTERN

# Worded where the form shows it (referrals.views.laboratory_form).
CODE_TAKEN = gettext_noop("A referral laboratory already has that code.")


class Laboratory(models.Model):
    code = models.CharField(max_length=CODE_MAX, unique=True, validators=[code_format])
    name = models.CharField(max_length=160)
    deadline_days = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "referral laboratory"
        constraints = [
            models.CheckConstraint(condition=Q(code__regex=CODE_PATTERN), name="referral_lab_code"),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN), name="referral_lab_name"
            ),
            models.UniqueConstraint(
                Lower("name"),
                condition=Q(is_active=True),
                name="referral_active_name",
                violation_error_message=gettext_noop(
                    "An active referral laboratory already has that name."
                ),
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"

    def unique_error_message(self, model_class, unique_check):
        """One whole sentence: Django's own would put this model's English name into another
        language."""
        if unique_check == ("code",):
            return ValidationError(CODE_TAKEN, code="unique")
        return super().unique_error_message(model_class, unique_check)


class Referral(models.Model):
    """A new referral, its shipment, the return of a report or a reasoned correction."""

    order = models.ForeignKey(
        "accessions.OrderedTest", related_name="referral_history", on_delete=models.PROTECT
    )
    number = models.PositiveIntegerField()
    referred_at = models.DateTimeField()
    laboratory = models.ForeignKey(Laboratory, on_delete=models.PROTECT)
    laboratory_name = models.CharField(max_length=160)
    shipped_on = models.DateField(blank=True, null=True)
    tracking_number = models.CharField(max_length=120, blank=True)
    received_on = models.DateField(blank=True, null=True)
    outside_accession = models.CharField(max_length=120, blank=True)
    confirmed = models.BooleanField(default=False)
    reason = models.TextField(max_length=2000, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(fields=["order", "number"], name="referral_order_revision"),
            models.CheckConstraint(
                condition=Q(shipped_on__isnull=True, tracking_number="")
                | Q(shipped_on__isnull=False, tracking_number__regex=NOT_BLANK_PATTERN),
                name="referral_shipment",
            ),
            models.CheckConstraint(
                condition=Q(received_on__isnull=True, outside_accession="", confirmed=False)
                | Q(
                    shipped_on__isnull=False,
                    received_on__isnull=False,
                    received_on__gte=F("shipped_on"),
                    outside_accession__regex=NOT_BLANK_PATTERN,
                    confirmed=True,
                ),
                name="referral_receipt",
            ),
        ]

    def __str__(self):
        return f"Referral {self.order_id}, revision {self.number}"


class ResultSource(models.Model):
    """The exact report behind one saved line, including an amendment."""

    revision = models.OneToOneField(
        "results.ResultRevision", on_delete=models.PROTECT, primary_key=True, related_name="+"
    )
    source = models.ForeignKey(Referral, on_delete=models.PROTECT)


class ReviewSource(models.Model):
    review = models.OneToOneField(
        "results.Review", on_delete=models.PROTECT, primary_key=True, related_name="+"
    )
    source = models.ForeignKey(Referral, on_delete=models.PROTECT)
