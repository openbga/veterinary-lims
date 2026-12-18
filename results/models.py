"""Results of ordered tests: one line per component of the order's frozen test revision.

A Result keeps the value as typed (`value_text`). A numeric line keeps its qualifier (`<` or `>`)
and exact Decimal (`value_decimal`). A titre keeps the reported dilution, qualifier, reciprocal
and interpretation under the ordered test's cutoffs for the copied species. A choice keeps the
chosen value (`choice`) and its label at entry. A text line keeps the text. A line not done
keeps the reason instead of a value. A numeric value keeps the
reference interval it was judged against when it was saved (`interval`, the catalog's
ReferenceInterval, and a copy of its revision, limits, unit and whether its limits are
demonstration values, which agrees with the interval when written: migration 0002), how it was
judged (`judgement`) and the flag (low, high or none), and the collection day and age in days the
interval was chosen for. The unit printed beside the value is a copy of the unit's symbol when it
was saved.

Every save of a line, the first included, writes a ResultRevision with the next number holding
every value field as it then was, who saved it and when, and from the second on the reason for the
change. Revisions are never changed or deleted, and a line's values always equal those of its
latest revision (migration 0002, checked when the transaction commits), so the history of a line is
complete without trusting any service. The comment on an order (OrderComment) is one text per
order; each change is audited with the text before and after.

Rules of the workflow (who enters, on which orders, the reason for a change, completing an order)
are results.services'. The database keeps identity, history and the consistency of these rows
(migration 0002).
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from animals.models import CODE_MAX
from catalog.models import DECIMALS_MAX, SUSCEPTIBILITY_KINDS, ResultKind
from core.blank_text import NOT_BLANK_PATTERN

# What a number may hold: as many digits before the point as a reference interval's limits, and
# at most a component's largest number of decimal places.
WHOLE_DIGITS = 12
DECIMAL_PLACES = DECIMALS_MAX
# A numeric value as typed, its qualifier included (a number of 12 + 6 digits with a sign, a point
# and a qualifier is 21 characters; the rest leaves room for spaces typed between).
NUMBER_TEXT_MAX = 40
# A text result, a reason for not doing a line or for a change, and the order's comment.
TEXT_MAX = 2000

# Text holding something that is not whitespace, the same on every server whatever its locale
# (core.blank_text; rule 28: never \s or \S in a database rule). makemigrations writes its value
# into a migration, which keeps it as written.
NOT_BLANK = NOT_BLANK_PATTERN

PERSON_NOTE = (
    "Do not repeat a person's name or contact details here; it is kept in the order's history."
)


class Qualifier(models.TextChoices):
    """A numeric result or titre can report an exact value or an upper or lower bound."""

    NONE = "", "Exact"
    BELOW = "<", "Less than"
    ABOVE = ">", "Greater than"


class TitreInterpretation(models.TextChoices):
    NEGATIVE = "negative", "Negative"
    SUSPECT = "suspect", "Suspect"
    POSITIVE = "positive", "Positive"
    NO_RULE = "no_rule", "No interpretation. No cutoffs for this species."
    AMBIGUOUS = "ambiguous", "No interpretation. The qualified value spans more than one outcome."


class Judgement(models.TextChoices):
    """How a line was compared with a reference interval when it was saved."""

    NOT_JUDGED = "not_judged", "Not compared"  # choice and text lines, and lines not done
    JUDGED = "judged", "Compared with the reference interval"
    NO_INTERVAL = "no_interval", "No reference interval matches"
    OTHER_UNIT = "other_unit", "The reference interval is in another unit: not compared"


class Flag(models.TextChoices):
    NONE = "", "Not flagged"
    LOW = "low", "Low"
    HIGH = "high", "High"


FLOAT_REFUSED = "A result's number is a Decimal read from its text, never a float."


class ExactDecimalField(models.DecimalField):
    """A PostgreSQL numeric with no fixed scale: a number keeps the decimal places it was typed
    with (0.50 stays 0.50) and compares equal to the same number written otherwise (0.5). The
    services read every number through results.values, which bounds it by max_digits and
    decimal_places."""

    def db_type(self, connection):
        return "numeric"

    def to_python(self, value):
        # full_clean() runs this before save(): a float is refused here as get_prep_value refuses
        # it, never converted first.
        if isinstance(value, float):
            raise ValidationError(FLOAT_REFUSED, code="float")
        return super().to_python(value)

    def get_prep_value(self, value):
        # A binary float writes another number than the one typed (0.1 is 0.1000000000000000055…):
        # refused on every path through the model, saves and lookups alike. The database also
        # checks a result's number against its text (results 0002).
        if isinstance(value, float):
            raise TypeError(FLOAT_REFUSED)
        return super().get_prep_value(value)


def _number(verbose):
    return ExactDecimalField(
        verbose,
        max_digits=WHOLE_DIGITS + DECIMAL_PLACES,
        decimal_places=DECIMAL_PLACES,
        null=True,
        blank=True,
        editable=False,
    )


class ValueFields(models.Model):
    """The fields a line holds and each of its revisions keeps as it was."""

    value_text = models.TextField(
        "Value as entered",
        blank=True,
        editable=False,
        help_text="The number with its qualifier as typed, the label of the value chosen, or the "
        "text. Empty for a line not done.",
    )
    qualifier = models.CharField(
        max_length=1, choices=Qualifier.choices, blank=True, default="", editable=False
    )
    value_decimal = _number("Number")
    # The ordered formula and copies of both inputs, each linked by (result, revision).
    # A manual numeric value and every other result kind leave this empty.
    calculation = models.JSONField(blank=True, null=True, editable=False)
    # Existing numbered records and their supplied local labels, frozen at entry.
    findings = models.JSONField(blank=True, null=True, editable=False)
    # Section text, ordered diagnoses and the print choice. Only diagnoses enter value_text.
    narrative = models.JSONField(blank=True, null=True, editable=False)
    # Antimicrobial susceptibility: the isolate's identification, species and body site, and per
    # drug its measured value, interpretation and a copy of the breakpoint used, frozen at entry
    # (results.susceptibility). value_text holds a one-line summary.
    susceptibility = models.JSONField(blank=True, null=True, editable=False)
    # Separate from numeric results, which require a reference interval decision. Only a
    # reported titre carries these facts. The order retains the series and cutoff labels.
    titre_reciprocal = ExactDecimalField(
        max_digits=WHOLE_DIGITS, decimal_places=0, null=True, blank=True, editable=False
    )
    titre_species = models.CharField(
        max_length=CODE_MAX, blank=True, default="", db_default="", editable=False
    )
    titre_interpretation = models.CharField(
        max_length=12,
        choices=TitreInterpretation.choices,
        blank=True,
        default="",
        db_default="",
        editable=False,
    )
    titre_is_demo = models.BooleanField(default=False, db_default=False, editable=False)
    choice = models.ForeignKey(
        "catalog.ChoiceValue",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    not_done_reason = models.TextField("Why it was not done", blank=True, editable=False)
    # The unit the number is in: the component's unit in the order's test revision, and its
    # symbol as it read when the value was saved.
    unit = models.ForeignKey(
        "catalog.Unit",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
    )
    unit_symbol = models.CharField(max_length=40, blank=True, editable=False)
    # What the number was judged against: the subject's collection day and age in days at it,
    # and the interval found for them (its revision, limits, unit and demonstration mark).
    collected_on = models.DateField(
        "Collection day judged on", null=True, blank=True, editable=False
    )
    age_days = models.DecimalField(
        "Age in days judged on",
        max_digits=14,
        decimal_places=6,
        null=True,
        blank=True,
        editable=False,
    )
    judgement = models.CharField(
        max_length=20,
        choices=Judgement.choices,
        default=Judgement.NOT_JUDGED,
        editable=False,
    )
    interval = models.ForeignKey(
        "catalog.ReferenceInterval",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
        help_text="The reference interval the number was judged against (its copy follows).",
    )
    interval_revision = models.PositiveIntegerField(null=True, blank=True, editable=False)
    interval_low = _number("Low limit")
    interval_high = _number("High limit")
    critical_low = _number("Critical low limit")
    critical_high = _number("Critical high limit")
    critical_flag = models.CharField(
        max_length=10, choices=Flag.choices, blank=True, default="", db_default="", editable=False
    )
    interval_unit_symbol = models.CharField(max_length=40, blank=True, editable=False)
    interval_is_demo = models.BooleanField(default=False, editable=False)
    flag = models.CharField(
        max_length=10, choices=Flag.choices, blank=True, default="", editable=False
    )
    # Invented by the demonstration seed: every page that shows the value says so.
    is_demo = models.BooleanField("Demonstration value", default=False, editable=False)

    class Meta:
        abstract = True

    @property
    def is_not_done(self):
        return bool(self.not_done_reason)

    @property
    def has_interval(self):
        return self.judgement in (Judgement.JUDGED, Judgement.OTHER_UNIT)


def value_rules(prefix):
    """The database's CHECK constraints on a line's values, named with `prefix` (result or
    resultrevision): a value or a reason for not doing it, never both; a value of the line's kind;
    a qualifier only on a number or titre. Only numbers keep an interval and only a number
    compared with one can have a flag."""
    not_blank = Q(not_done_reason__regex=NOT_BLANK)
    no_titre = Q(
        titre_reciprocal__isnull=True,
        titre_species="",
        titre_interpretation="",
        titre_is_demo=False,
    )
    no_interval = Q(
        interval_revision__isnull=True,
        interval_low__isnull=True,
        interval_high__isnull=True,
        interval_unit_symbol="",
        interval_is_demo=False,
    )
    return [
        models.CheckConstraint(
            condition=(
                not_blank
                & Q(value_text="", value_decimal__isnull=True, choice__isnull=True, qualifier="")
            )
            | (Q(not_done_reason="") & Q(value_text__regex=NOT_BLANK)),
            name=f"{prefix}_value_or_not_done",
            violation_error_message="A line holds a value or the reason it was not done.",
        ),
        models.CheckConstraint(
            condition=(
                Q(kind=ResultKind.NUMERIC, choice__isnull=True)
                & (Q(value_decimal__isnull=False) | not_blank)
            )
            | (
                Q(kind=ResultKind.CHOICE, value_decimal__isnull=True, qualifier="")
                & (Q(choice__isnull=False) | not_blank)
            )
            | Q(
                kind__in=(
                    ResultKind.TEXT,
                    ResultKind.CULTURE,
                    ResultKind.NARRATIVE,
                    *SUSCEPTIBILITY_KINDS,
                ),
                choice__isnull=True,
                value_decimal__isnull=True,
                qualifier="",
            )
            | Q(kind=ResultKind.TITRE, choice__isnull=True, value_decimal__isnull=True),
            name=f"{prefix}_value_of_its_kind",
            violation_error_message="Enter a value of this line's result kind.",
        ),
        models.CheckConstraint(
            condition=Q(kind=ResultKind.NARRATIVE, not_done_reason="", narrative__isnull=False)
            | (Q(narrative__isnull=True) & (~Q(kind=ResultKind.NARRATIVE) | not_blank)),
            name=f"{prefix}_narrative_sections",
            violation_error_message="Only a reported narrative keeps narrative sections.",
        ),
        models.CheckConstraint(
            condition=(
                Q(kind=ResultKind.CULTURE, value_text="Growth", findings__isnull=False)
                | (
                    Q(findings__isnull=True)
                    & (~Q(kind=ResultKind.CULTURE) | Q(value_text="No growth") | not_blank)
                )
            ),
            name=f"{prefix}_findings_for_growth",
            violation_error_message="Only a growth finding has numbered references.",
        ),
        models.CheckConstraint(
            condition=Q(
                kind__in=SUSCEPTIBILITY_KINDS, not_done_reason="", susceptibility__isnull=False
            )
            | (Q(susceptibility__isnull=True) & (~Q(kind__in=SUSCEPTIBILITY_KINDS) | not_blank)),
            name=f"{prefix}_susceptibility_rows",
            violation_error_message="Only a reported susceptibility keeps its drugs.",
        ),
        models.CheckConstraint(
            condition=(
                Q(
                    kind=ResultKind.TITRE,
                    not_done_reason="",
                    titre_reciprocal__isnull=False,
                    titre_reciprocal__gt=0,
                    titre_species__regex=NOT_BLANK,
                    titre_interpretation__in=TitreInterpretation.values,
                )
                | ((~Q(kind=ResultKind.TITRE) | not_blank) & no_titre)
            ),
            name=f"{prefix}_titre_details",
            violation_error_message=(
                "Only a reported titre keeps a reciprocal, species and interpretation."
            ),
        ),
        models.CheckConstraint(
            condition=Q(qualifier__in=Qualifier.values),
            name=f"{prefix}_qualifier_value",
            violation_error_message="A qualifier is < or >.",
        ),
        models.CheckConstraint(
            condition=Q(unit__isnull=True, unit_symbol="")
            | Q(value_decimal__isnull=False, unit__isnull=False, unit_symbol__regex=NOT_BLANK),
            name=f"{prefix}_unit_with_number",
            violation_error_message="A unit is kept with a number, with its symbol.",
        ),
        models.CheckConstraint(
            condition=(
                Q(judgement=Judgement.NOT_JUDGED, value_decimal__isnull=True)
                & no_interval
                & Q(collected_on__isnull=True, age_days__isnull=True)
            )
            | (
                Q(judgement=Judgement.NO_INTERVAL, value_decimal__isnull=False)
                & no_interval
                & Q(collected_on__isnull=False)
            )
            | (
                Q(
                    judgement__in=(Judgement.JUDGED, Judgement.OTHER_UNIT),
                    value_decimal__isnull=False,
                    interval_revision__isnull=False,
                    collected_on__isnull=False,
                )
                & (Q(interval_low__isnull=False) | Q(interval_high__isnull=False))
            ),
            name=f"{prefix}_judged_with_interval",
            violation_error_message="A number is judged against the interval kept with it, or "
            "says that none matched; any other line is not judged.",
        ),
        models.CheckConstraint(
            condition=Q(flag="") | Q(flag__in=(Flag.LOW, Flag.HIGH), judgement=Judgement.JUDGED),
            name=f"{prefix}_flag_when_judged",
            violation_error_message="Only a number compared with a reference interval is flagged.",
        ),
        models.CheckConstraint(
            condition=Q(kind__in=ResultKind.values),
            name=f"{prefix}_kind_value",
            violation_error_message="Choose a supported result kind.",
        ),
        models.CheckConstraint(
            condition=Q(interval__isnull=True, interval_revision__isnull=True)
            | Q(interval__isnull=False, interval_revision__isnull=False),
            name=f"{prefix}_interval_with_its_copy",
            violation_error_message="The interval a number was judged against is kept with its "
            "copy, and a copy only with its interval.",
        ),
    ]


class Result(ValueFields):
    """One line of an order's results: the order's test revision lists its component."""

    order = models.ForeignKey(
        "accessions.OrderedTest", on_delete=models.PROTECT, related_name="results", editable=False
    )
    component = models.ForeignKey(
        "catalog.Component", on_delete=models.PROTECT, related_name="+", editable=False
    )
    # The component's kind in the order's test revision (it never changes).
    kind = models.CharField(max_length=20, choices=ResultKind.choices, editable=False)
    revision = models.PositiveIntegerField(default=1, editable=False)
    entered_at = models.DateTimeField(default=timezone.now, editable=False)
    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )
    changed_at = models.DateTimeField(default=timezone.now, editable=False)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        verbose_name = "result"
        ordering = ["order", "pk"]
        indexes = [
            models.Index(
                fields=["changed_at", "id"],
                condition=~Q(critical_flag=""),
                name="result_critical_marked",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "component"],
                name="result_one_per_component",
                violation_error_message="This line of the order already has a result.",
            ),
            models.CheckConstraint(condition=Q(revision__gte=1), name="result_revision_positive"),
            *value_rules("result"),
        ]

    @property
    def ordered_component(self):
        from .call_selectors import component_of

        return component_of(self)

    def __str__(self):
        return f"{self.order_id}/{self.component_id}"


class ResultRevision(ValueFields):
    """A line's values as one save left them: number 1 is the first entry, each later one a
    change with its reason. Never changed or deleted (migration 0002)."""

    result = models.ForeignKey(
        Result, on_delete=models.PROTECT, related_name="revisions", editable=False
    )
    number = models.PositiveIntegerField(editable=False)
    kind = models.CharField(max_length=20, choices=ResultKind.choices, editable=False)
    reason = models.TextField(
        "Reason for the change",
        blank=True,
        editable=False,
        help_text=f"Required for every change after the first entry. {PERSON_NOTE}",
    )
    changed_at = models.DateTimeField(default=timezone.now, editable=False)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        verbose_name = "result revision"
        ordering = ["result", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["result", "number"], name="resultrevision_result_number"
            ),
            models.CheckConstraint(
                condition=(Q(number=1) & Q(reason=""))
                | (Q(number__gt=1) & Q(reason__regex=NOT_BLANK)),
                name="resultrevision_reason_for_change",
                violation_error_message="The first entry gives no reason; every change gives one.",
            ),
            *value_rules("resultrevision"),
        ]

    def __str__(self):
        return f"{self.result_id} revision {self.number}"


class OrderComment(models.Model):
    """The comment on an order, written on its own page with its own revision
    (results.services.save_comment), never by results entry; its text is stored with LF line
    endings. One per order; each change is audited with the text before and after."""

    order = models.OneToOneField(
        "accessions.OrderedTest",
        on_delete=models.PROTECT,
        related_name="comment",
        editable=False,
    )
    text = models.TextField(blank=True, editable=False)
    revision = models.PositiveIntegerField(default=1, editable=False)
    written_at = models.DateTimeField(default=timezone.now, editable=False)
    written_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        verbose_name = "order comment"
        constraints = [
            models.CheckConstraint(
                condition=Q(revision__gte=1), name="ordercomment_revision_positive"
            ),
        ]

    def __str__(self):
        return f"Comment on {self.order_id}"


# Independent review of results and each completion of an order (the independent review item).
from .call_models import CallLine, CallMethod, ResultCall  # noqa: E402, F401
from .case_models import CaseApproval, CaseDisposition, CaseSummary, NecropsyCase  # noqa: E402, F401
from .narrative_models import NarrativeSnippet  # noqa: E402, F401
from .order_image_models import OrderFile, OrderFileRevision  # noqa: E402, F401
from .pathology_models import CaseAssignment, PreliminaryReportDeadline  # noqa: E402, F401
from .review_models import Decision, OrderCompletion, Review  # noqa: E402, F401
