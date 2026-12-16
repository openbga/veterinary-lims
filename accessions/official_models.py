"""Append-only administrative paperwork. Private form fields never go into audit payloads."""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN


class OfficialDeclaration(models.Model):
    """One animal's form for a specific revision of an intended test.

    A correction supersedes the last entry for this animal and test. Orders keep their
    original reference, even when a different revision becomes current.
    """

    subject = models.ForeignKey(
        "accessions.Subject", on_delete=models.PROTECT, related_name="official_forms"
    )
    test = models.ForeignKey("catalog.Test", on_delete=models.PROTECT, related_name="+")
    test_revision = models.ForeignKey(
        "catalog.TestRevision", on_delete=models.PROTECT, related_name="+"
    )
    number = models.PositiveIntegerField()
    previous = models.OneToOneField(
        "self", on_delete=models.PROTECT, null=True, related_name="replacement"
    )
    serial = models.CharField(max_length=60)
    drawn_on = models.DateField()
    animal_identifier = models.CharField(max_length=80, blank=True)
    description = models.CharField(max_length=240, blank=True)
    markings = models.CharField(max_length=240, blank=True)
    no_markings = models.BooleanField(default=False)
    home_premises = models.CharField(max_length=160, blank=True)
    accreditation = models.CharField(max_length=60, blank=True)
    accession_facts = models.JSONField()
    recorded_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    reason = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["subject", "test", "number"], name="official_declaration_once"
            ),
            models.CheckConstraint(
                condition=Q(serial__regex=NOT_BLANK_PATTERN), name="official_serial_given"
            ),
            models.CheckConstraint(
                condition=Q(no_markings=False) | Q(markings=""), name="official_markings_one_way"
            ),
            models.CheckConstraint(
                condition=Q(previous__isnull=True, number=1)
                | Q(previous__isnull=False, number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="official_correction_with_reason",
            ),
        ]

    @property
    def form(self):
        return self.test_revision.official_form

    @property
    def label(self):
        return f"{self.form['number']} · edition {self.form['edition']} · serial {self.serial}"


class OfficialOrder(models.Model):
    """The form actually ordered against. The database requires it for official orders only."""

    order = models.OneToOneField(
        "accessions.OrderedTest",
        on_delete=models.PROTECT,
        primary_key=True,
        related_name="official_order",
    )
    declaration = models.ForeignKey(
        OfficialDeclaration, on_delete=models.PROTECT, related_name="issued_orders"
    )
