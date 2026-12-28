"""Runs: the open orders of one test gathered for a set-up day, and for a plate test its wells.

A run (Run) names one catalog test, the day it is set up, the instrument as text and the operator.
Its layout is a list of numbered positions or a plate of wells. Plate wells are numbered down each
column, so position 1 is A1, position 2 is B1 and the ninth position of an 8 × 12 plate is A2.

A position (Position) holds one order of the run's test or one control, named as text and, when
the laboratory has set it up, naming a control material of the test (ControlMaterial) with the
ranges the laboratory sets for its lines (ControlRange). Removing an order or a control from a run
keeps the position as recorded, with who removed it, when and why; the position's number becomes
free for something else. An order is on at most one run at a time.

The values measured on a control (ControlReading) are kept as recorded, each with the range it was
judged against and whether it fell within it. A correction is a further reading with a reason.

Someone other than the run's operator accepts or rejects the run once (Run.decision), with a
reason when rejected; a decided run no longer changes (runs.acceptance).

The run's revision grows with each change to it, so a form drawn against one revision is refused
after another change. Every change goes through runs.services, runs.acceptance and
runs.materials, which audit it; the database's own rules are in migrations 0001 and 0002.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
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


class Decision(models.TextChoices):
    ACCEPTED = "accepted", "Accepted"
    REJECTED = "rejected", "Rejected"


class Outcome(models.TextChoices):
    WITHIN = "within", "Within range"
    OUTSIDE = "outside", "Outside range"
    NOT_EVALUATED = "not_evaluated", "No range set"


# A control value: as many whole digits and decimal places as a result's (results.models).
VALUE_DIGITS = 18
VALUE_PLACES = 6


def plain(value):
    """An exact Decimal without the trailing zeros storage adds (4.200000 -> 4.2)."""
    return format(value.normalize(), "f")


def range_text(low, high):
    """A range in words: "4.2 to 6.8", "at least 4.2", "at most 6.8" or "" without limits."""
    if low is not None and high is not None:
        return f"{plain(low)} to {plain(high)}"
    if low is not None:
        return f"at least {plain(low)}"
    if high is not None:
        return f"at most {plain(high)}"
    return ""


TONES = {"within": "success", "outside": "danger", "not_evaluated": "neutral"}


def judge(value, low, high):
    """Where `value` falls against the limits (either may be None): an Outcome."""
    if low is None and high is None:
        return Outcome.NOT_EVALUATED
    if (low is not None and value < low) or (high is not None and value > high):
        return Outcome.OUTSIDE
    return Outcome.WITHIN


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
    # Defaulted in the database too, so an insert that does not name the decision (the release
    # before, while it still serves during an upgrade) leaves the run undecided.
    decision = models.CharField(
        max_length=10,
        choices=Decision.choices,
        blank=True,
        default="",
        db_default="",
        editable=False,
    )
    decided_at = models.DateTimeField(null=True, blank=True, editable=False)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
    )
    decision_reason = models.TextField(
        max_length=REASON_MAX, blank=True, default="", db_default="", editable=False
    )

    class Meta:
        ordering = ["-set_up_on", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(
                    decision="",
                    decided_at__isnull=True,
                    decided_by__isnull=True,
                    decision_reason="",
                )
                | Q(
                    decision=Decision.ACCEPTED,
                    decided_at__isnull=False,
                    decided_by__isnull=False,
                    decision_reason="",
                )
                | Q(
                    decision=Decision.REJECTED,
                    decided_at__isnull=False,
                    decided_by__isnull=False,
                    decision_reason__regex=NOT_BLANK_PATTERN,
                ),
                name="runs_run_decision",
                violation_error_message="A decision records who decided, when and, for a "
                "rejection, why.",
            ),
            models.CheckConstraint(
                condition=Q(decided_by__isnull=True) | ~Q(decided_by=models.F("operator")),
                name="runs_run_decided_by_another",
                violation_error_message="Someone other than the run's operator decides it.",
            ),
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

    @property
    def is_decided(self):
        return bool(self.decision)


class ControlMaterial(models.Model):
    """A control material the laboratory runs beside the orders of one test, with a range for
    each numeric line it sets (ControlRange). Its test never changes; it is retired, not deleted."""

    test = models.ForeignKey("catalog.Test", on_delete=models.PROTECT, related_name="+")
    name = models.CharField(
        max_length=CONTROL_MAX,
        help_text="As staff name it on the bench, such as Chemistry control level 1.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                "test",
                Lower("name"),
                name="runs_controlmaterial_name",
                violation_error_message="Another control material of this test has this name.",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN),
                name="runs_controlmaterial_named",
                violation_error_message="Name the control material.",
            ),
        ]

    def __str__(self):
        return self.name


class ControlRange(models.Model):
    """The laboratory's range for one numeric line of a control material: a lowest value, a
    highest value or both, each counted as within."""

    material = models.ForeignKey(ControlMaterial, on_delete=models.PROTECT, related_name="ranges")
    component = models.ForeignKey("catalog.Component", on_delete=models.PROTECT, related_name="+")
    low = models.DecimalField(
        max_digits=VALUE_DIGITS, decimal_places=VALUE_PLACES, null=True, blank=True
    )
    high = models.DecimalField(
        max_digits=VALUE_DIGITS, decimal_places=VALUE_PLACES, null=True, blank=True
    )

    class Meta:
        ordering = ["material", "component__order", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["material", "component"],
                name="runs_controlrange_one_per_line",
                violation_error_message="This line already has a range for the material.",
            ),
            models.CheckConstraint(
                condition=Q(low__isnull=False) | Q(high__isnull=False),
                name="runs_controlrange_has_limit",
                violation_error_message="Enter a lowest value, a highest value or both.",
            ),
            models.CheckConstraint(
                condition=Q(low__isnull=True) | Q(high__isnull=True) | Q(low__lte=models.F("high")),
                name="runs_controlrange_ordered",
                violation_error_message="The lowest value cannot exceed the highest.",
            ),
        ]

    @property
    def text(self):
        return range_text(self.low, self.high)

    @property
    def lowest(self):
        """The lowest value as the Control materials list words it, "" without one: the unit
        follows the last value of a range, so here only when there is no highest."""
        if self.low is None:
            return ""
        return plain(self.low) if self.high is not None else self._with_unit(self.low)

    @property
    def highest(self):
        """The highest value with the line's unit, "" without one."""
        return "" if self.high is None else self._with_unit(self.high)

    def _with_unit(self, value):
        unit = self.component.unit
        return f"{plain(value)} {unit.symbol}" if unit else plain(value)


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
    material = models.ForeignKey(
        ControlMaterial, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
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
                condition=Q(material__isnull=True) | Q(order__isnull=True),
                name="runs_position_material_on_control",
                violation_error_message="Only a control names a control material.",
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


# A reading's value below its copied lowest value or above its copied highest.
OUTSIDE_LIMITS = Q(low__isnull=False, value__lt=models.F("low")) | Q(
    high__isnull=False, value__gt=models.F("high")
)


class ControlReading(models.Model):
    """A value measured on a control for one numeric line, judged against the material's range as
    it was then (copied here). The latest reading of a position's line is its current value; a
    later one is a correction and records why."""

    position = models.ForeignKey(Position, on_delete=models.PROTECT, related_name="readings")
    component = models.ForeignKey("catalog.Component", on_delete=models.PROTECT, related_name="+")
    number = models.PositiveSmallIntegerField(default=1)
    value = models.DecimalField(max_digits=VALUE_DIGITS, decimal_places=VALUE_PLACES)
    # The value in plain digits with the trailing zeros typed (4.20); `value` is the same number.
    value_text = models.CharField(max_length=40)
    low = models.DecimalField(
        max_digits=VALUE_DIGITS, decimal_places=VALUE_PLACES, null=True, blank=True
    )
    high = models.DecimalField(
        max_digits=VALUE_DIGITS, decimal_places=VALUE_PLACES, null=True, blank=True
    )
    outcome = models.CharField(max_length=14, choices=Outcome.choices)
    reason = models.TextField(max_length=REASON_MAX, blank=True)
    recorded_at = models.DateTimeField(default=timezone.now)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        ordering = ["position", "component", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["position", "component", "number"],
                name="runs_controlreading_numbered",
            ),
            models.CheckConstraint(condition=Q(number__gte=1), name="runs_controlreading_number"),
            models.CheckConstraint(
                condition=Q(number=1, reason="") | Q(number__gt=1, reason__regex=NOT_BLANK_PATTERN),
                name="runs_controlreading_reason",
                violation_error_message="A correction of a control value records why.",
            ),
            models.CheckConstraint(
                condition=Q(low__isnull=True, high__isnull=True, outcome=Outcome.NOT_EVALUATED)
                | (
                    (Q(low__isnull=False) | Q(high__isnull=False))
                    & (
                        (OUTSIDE_LIMITS & Q(outcome=Outcome.OUTSIDE))
                        | (~OUTSIDE_LIMITS & Q(outcome=Outcome.WITHIN))
                    )
                ),
                name="runs_controlreading_outcome",
            ),
        ]

    def __str__(self):
        return f"{self.position_id}/{self.component_id}#{self.number}"

    @property
    def range_text(self):
        return range_text(self.low, self.high)

    def judged_against(self, limit):
        """Whether the range this reading kept is `limit` (the material's ControlRange for the
        line as it is now, or None for no range): recorded again now, the value would be judged
        against the same limits."""
        low, high = (limit.low, limit.high) if limit else (None, None)
        return (self.low, self.high) == (low, high)

    @property
    def tone(self):
        return TONES[self.outcome]

    @property
    def shown_value(self):
        return self.value_text
