"""Specimen labels: the laboratory's label size and the record of every print.

The label size (LabelSettings) is the stock the laboratory's label printer holds, width by height
in millimetres, landscape: one row (id 1), made the first time a supervisor saves it. Until then
labels are 2 x 1 inches (50.8 x 25.4 mm), a common tube label in United States laboratories.

A print (LabelPrint) records who printed labels for which specimens of one accession, when, at
what size and how many copies of each; its items (PrintedSpecimen) name each specimen and the
identifier printed. The PDF is drawn on request, from the specimens as the print read them under
its locks, and is not kept
(labels.render); the print record and its audit event say what was asked for. A first print and a
reprint are the same record: how many times a specimen's labels were printed is counted from them.

The print record names specimens and accessions without a foreign key constraint to them (the
print service holds them FOR SHARE while it decides, labels.services; a constraint would add its
own FOR KEY SHARE checks on every insert): the database rules of migration 0002 check, by reading,
that each named specimen exists, belongs to the print's accession and carries the identifier
printed, and that a print's specimens are the number it names, fixed when it is recorded. A
specimen and an accession are never deleted and keep their identifiers (accessions' own rules), so
that reading stays true. Every row here is
kept: a print is never changed or deleted, and the label size row keeps its id.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

SETTINGS_ID = 1
# The default label: 2 x 1 inches.
DEFAULT_WIDTH = Decimal("50.8")
DEFAULT_HEIGHT = Decimal("25.4")
# The stock a label may be, in millimetres (labels.layout checks that the codes fit, too).
WIDTH_RANGE = (Decimal(30), Decimal(150))
HEIGHT_RANGE = (Decimal(15), Decimal(100))
MAX_COPIES = 10
MAX_LABELS = 200  # labels in one print: specimens times copies


class LabelSettings(models.Model):
    """The laboratory's label size: one row (id 1)."""

    width_mm = models.DecimalField(
        "Width (mm)",
        max_digits=4,
        decimal_places=1,
        help_text="The label's width in millimetres, across the printer, for example 50.8 for "
        "2 inches.",
    )
    height_mm = models.DecimalField(
        "Height (mm)",
        max_digits=4,
        decimal_places=1,
        help_text="The label's height in millimetres, for example 25.4 for 1 inch. A label is "
        "landscape: no higher than it is wide.",
    )
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        verbose_name = "label size"
        constraints = [
            models.CheckConstraint(condition=Q(id=SETTINGS_ID), name="labelsettings_single_row"),
            models.CheckConstraint(
                condition=Q(
                    width_mm__gte=WIDTH_RANGE[0],
                    width_mm__lte=WIDTH_RANGE[1],
                    height_mm__gte=HEIGHT_RANGE[0],
                    height_mm__lte=HEIGHT_RANGE[1],
                ),
                name="labelsettings_size_range",
                violation_error_message="A label is from 30 to 150 mm wide and from 15 to 100 mm "
                "high.",
            ),
            models.CheckConstraint(
                condition=Q(height_mm__lte=models.F("width_mm")),
                name="labelsettings_landscape",
                violation_error_message="A label is landscape: no higher than it is wide.",
            ),
        ]

    def __str__(self):
        return f"Label size {self.width_mm.normalize():f} × {self.height_mm.normalize():f} mm"


class LabelPrint(models.Model):
    """Labels printed for specimens of one accession: who, when, at what size and how many copies
    of each specimen's label."""

    accession = models.ForeignKey(
        "accessions.Accession",
        on_delete=models.DO_NOTHING,
        db_constraint=False,  # checked by migration 0002's rule, without locking the accession
        related_name="+",
    )
    printed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )
    printed_at = models.DateTimeField(default=timezone.now, editable=False)
    copies = models.PositiveSmallIntegerField(
        "Copies of each label", default=1, help_text=f"From 1 to {MAX_COPIES}."
    )
    specimen_count = models.PositiveSmallIntegerField(
        "Specimens",
        editable=False,
        help_text="How many specimens the print names: its printed specimens are these, fixed when "
        "it is recorded (migration 0002's rules).",
    )
    width_mm = models.DecimalField(max_digits=4, decimal_places=1, editable=False)
    height_mm = models.DecimalField(max_digits=4, decimal_places=1, editable=False)

    class Meta:
        ordering = ["-printed_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(copies__gte=1, copies__lte=MAX_COPIES),
                name="labelprint_copies_range",
                violation_error_message=f"Print from 1 to {MAX_COPIES} copies of each label.",
            ),
            models.CheckConstraint(
                condition=Q(specimen_count__gte=1, specimen_count__lte=MAX_LABELS),
                name="labelprint_specimen_count_range",
            ),
            models.CheckConstraint(
                condition=Q(
                    width_mm__gte=WIDTH_RANGE[0],
                    width_mm__lte=WIDTH_RANGE[1],
                    height_mm__gte=HEIGHT_RANGE[0],
                    height_mm__lte=HEIGHT_RANGE[1],
                )
                & Q(height_mm__lte=models.F("width_mm")),
                name="labelprint_size_range",
            ),
        ]

    def __str__(self):
        return f"Labels printed {self.printed_at:%Y-%m-%d %H:%M}"

    @property
    def size_text(self):
        return f"{self.width_mm.normalize():f} × {self.height_mm.normalize():f} mm"


class PrintedSpecimen(models.Model):
    """One specimen of a print, and the identifier printed on its labels."""

    label_print = models.ForeignKey(LabelPrint, on_delete=models.PROTECT, related_name="items")
    position = models.PositiveSmallIntegerField(help_text="Its place in the print, from 1.")
    specimen = models.ForeignKey(
        "accessions.Specimen",
        on_delete=models.DO_NOTHING,
        db_constraint=False,  # checked by migration 0002's rule, without locking the specimen
        related_name="+",
    )
    code = models.CharField("Specimen identifier", max_length=40)

    class Meta:
        ordering = ["label_print", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["label_print", "specimen"], name="printedspecimen_once_per_print"
            ),
            models.UniqueConstraint(
                fields=["label_print", "position"], name="printedspecimen_position"
            ),
            models.CheckConstraint(
                condition=Q(position__gte=1), name="printedspecimen_position_positive"
            ),
        ]

    def __str__(self):
        return self.code
