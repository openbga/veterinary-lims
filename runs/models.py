"""Runs: the open orders of one test gathered for a set-up day, and for a plate test its wells.

A run (Run) names one catalog test, the day it is set up, the instrument as text and the operator.
Its layout is a list of numbered positions or a plate of wells. Plate wells are numbered down each
column, so position 1 is A1, position 2 is B1 and the ninth position of an 8 × 12 plate is A2.

A position (Position) holds one order of the run's test or one control, named as text (the
control materials and their ranges come with run acceptance). Removing an order or a control from
a run keeps the position as recorded, with who removed it, when and why; the position's number
becomes free for something else. An order is on at most one run at a time.

The run's revision grows with each change to it, so a form drawn against one revision is refused
after another change. Every change goes through runs.services, which audits it; the database's
own rules are in migration 0001.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN
from core.numbering import Counter

INSTRUMENT_MAX = 120
CONTROL_MAX = 80
REASON_MAX = 2000
# Positions on a run without a plate. A plate holds as many as it has wells.
LIST_MAX = 384


class Layout(models.TextChoices):
    LIST = "list", "No plate: numbered positions"
    PLATE_24 = "plate_24", "24-well plate (4 × 6)"
    PLATE_48 = "plate_48", "48-well plate (6 × 8)"
    PLATE_96 = "plate_96", "96-well plate (8 × 12)"
    PLATE_384 = "plate_384", "384-well plate (16 × 24)"


# Rows and columns of each plate.
SHAPES = {
    Layout.PLATE_24: (4, 6),
    Layout.PLATE_48: (6, 8),
    Layout.PLATE_96: (8, 12),
    Layout.PLATE_384: (16, 24),
}
ROW_LETTERS = "ABCDEFGHIJKLMNOP"


def capacity(layout):
    if layout in SHAPES:
        rows, columns = SHAPES[layout]
        return rows * columns
    return LIST_MAX


def well(layout, number):
    """The well of position `number` on a plate, down each column; "" without a plate."""
    if layout not in SHAPES:
        return ""
    rows, _ = SHAPES[layout]
    column, row = divmod(number - 1, rows)
    return f"{ROW_LETTERS[row]}{column + 1}"


def position_of(layout, text):
    """The position a person typed, as a well (B3) on a plate or a number without one, or None."""
    text = (text or "").strip().upper()
    if layout in SHAPES:
        rows, columns = SHAPES[layout]
        letter, digits = text[:1], text[1:]
        if not letter or letter not in ROW_LETTERS[:rows] or not digits.isdecimal():
            return None
        if digits.startswith("0") or not 1 <= int(digits) <= columns:
            return None
        return (int(digits) - 1) * rows + ROW_LETTERS.index(letter) + 1
    if not text.isdecimal() or text.startswith("0") or not 1 <= int(text) <= LIST_MAX:
        return None
    return int(text)


class RunCounter(Counter):
    """The last run number given in each year (core.numbering): `key` is the four-digit year."""


class Run(models.Model):
    number = models.CharField(max_length=20, unique=True, editable=False)
    test = models.ForeignKey("catalog.Test", on_delete=models.PROTECT, related_name="+")
    set_up_on = models.DateField("Set-up day")
    instrument = models.CharField(
        max_length=INSTRUMENT_MAX,
        help_text="The instrument or bench as staff name it, such as its asset tag.",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    layout = models.CharField(max_length=12, choices=Layout.choices, default=Layout.LIST)
    revision = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )

    class Meta:
        ordering = ["-set_up_on", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(instrument__regex=NOT_BLANK_PATTERN),
                name="runs_run_instrument",
                violation_error_message="Name the instrument.",
            ),
            models.CheckConstraint(
                condition=Q(layout__in=Layout.values),
                name="runs_run_layout",
                violation_error_message="Choose a layout from the list.",
            ),
        ]

    def __str__(self):
        return self.number

    @property
    def is_plate(self):
        return self.layout in SHAPES

    @property
    def capacity(self):
        return capacity(self.layout)


class Position(models.Model):
    run = models.ForeignKey(Run, on_delete=models.PROTECT, related_name="positions")
    number = models.PositiveSmallIntegerField()
    order = models.ForeignKey(
        "accessions.OrderedTest",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="run_positions",
    )
    control = models.CharField(max_length=CONTROL_MAX, blank=True)
    added_at = models.DateTimeField(default=timezone.now)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    removed_at = models.DateTimeField(null=True, blank=True)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
    )
    removed_reason = models.TextField(max_length=REASON_MAX, blank=True)

    class Meta:
        ordering = ["run", "number", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "number"],
                condition=Q(removed_at__isnull=True),
                name="runs_position_one_per_place",
                violation_error_message="Another order or control already uses this position.",
            ),
            models.UniqueConstraint(
                fields=["order"],
                condition=Q(removed_at__isnull=True),
                name="runs_position_one_run_per_order",
                violation_error_message="This order is already on a run.",
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1),
                name="runs_position_number",
            ),
            models.CheckConstraint(
                condition=Q(order__isnull=False, control="")
                | Q(order__isnull=True, control__regex=NOT_BLANK_PATTERN),
                name="runs_position_order_or_control",
                violation_error_message="A position holds one order or one named control.",
            ),
            models.CheckConstraint(
                condition=Q(removed_at__isnull=True, removed_by__isnull=True, removed_reason="")
                | Q(
                    removed_at__isnull=False,
                    removed_by__isnull=False,
                    removed_reason__regex=NOT_BLANK_PATTERN,
                ),
                name="runs_position_removed_with_reason",
                violation_error_message="A removal records who removed it, when and why.",
            ),
        ]

    def __str__(self):
        return f"{self.run_id}/{self.number}"

    @property
    def well(self):
        return well(self.run.layout, self.number)

    @property
    def place(self):
        return self.well or str(self.number)

    @property
    def is_removed(self):
        return self.removed_at is not None
