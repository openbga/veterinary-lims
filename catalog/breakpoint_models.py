"""Antimicrobial susceptibility breakpoints and the organism groups they are kept for.

The product ships none: breakpoint tables such as CLSI VET01S are licensed, so the laboratory
enters the rows it uses, each with the document and edition it comes from. The demonstration's are
invented and marked `is_demo`, which every page that shows one says.

An organism group names the identifications it covers (values of the laboratory's identification
lists). A breakpoint is kept for a measure (MIC or zone diameter), a species, an organism group, a
drug (a value of the laboratory's drug list) and, optionally, a body site, given as the type of the
received specimen the isolate came from. A breakpoint never changes once saved: a wrong or
superseded row is ended with a reason and another added (catalog.breakpoints; the database refuses
the rest: migration 0020). Which row applies and how a value is interpreted are in
catalog.breakpoints.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone

from animals.models import CODE_MAX, CODE_PATTERN, code_format
from core.blank_text import NOT_BLANK_PATTERN

from .interval_models import LIMIT_DECIMALS, LIMIT_WHOLE_DIGITS, ExactDecimalField

DOCUMENT_MAX = 120
EDITION_MAX = 60


class Measure(models.TextChoices):
    """What a breakpoint's limits are in: the values of catalog.models.ResultKind's
    susceptibility kinds, so a component's kind compares with them directly."""

    MIC = "mic", "MIC (µg/mL)"
    ZONE = "zone", "Zone diameter (mm)"


class Interpretation(models.TextChoices):
    SUSCEPTIBLE = "susceptible", "Susceptible"
    INTERMEDIATE = "intermediate", "Intermediate"
    SDD = "sdd", "Susceptible-dose dependent"
    RESISTANT = "resistant", "Resistant"
    NONE = "none", "No interpretation"


class Middle(models.TextChoices):
    """The category of a value between the susceptible and resistant limits."""

    NONE = "", "None: no interpretation"
    INTERMEDIATE = Interpretation.INTERMEDIATE.value, Interpretation.INTERMEDIATE.label
    SDD = Interpretation.SDD.value, Interpretation.SDD.label


def _limit(verbose, **kwargs):
    return ExactDecimalField(
        verbose,
        max_digits=LIMIT_WHOLE_DIGITS + LIMIT_DECIMALS,
        decimal_places=LIMIT_DECIMALS,
        **kwargs,
    )


class OrganismGroup(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text="A short code, for example ENTEROBACTERALES. Letters are saved as capitals. It "
        "never changes once saved.",
        error_messages={"unique": "Another organism group already uses this code."},
    )
    name = models.CharField(
        max_length=80, help_text="Printed with each interpretation, for example Enterobacterales."
    )
    members = models.ManyToManyField(
        "catalog.ChoiceValue",
        related_name="organism_groups",
        blank=True,
        help_text="The identifications this group covers, from the laboratory's identification "
        "lists.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )

    class Meta:
        ordering = ["name", "code", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="organismgroup_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN), name="organismgroup_name"
            ),
        ]

    def __str__(self):
        return self.name


class Breakpoint(models.Model):
    measure = models.CharField(max_length=10, choices=Measure.choices)
    species = models.ForeignKey(
        "animals.Species", on_delete=models.PROTECT, related_name="breakpoints"
    )
    organism_group = models.ForeignKey(
        OrganismGroup, on_delete=models.PROTECT, related_name="breakpoints"
    )
    drug = models.ForeignKey(
        "catalog.ChoiceValue",
        on_delete=models.PROTECT,
        related_name="breakpoints",
        help_text="A value of the laboratory's drug list.",
    )
    body_site = models.ForeignKey(
        "catalog.SpecimenType",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="breakpoints",
        verbose_name="body site",
        help_text="Optional. The type of the received specimen the isolate came from, such as "
        "urine. Empty applies to every site; a row for the isolate's site is used first.",
    )
    susceptible = _limit(
        "Susceptible limit",
        help_text="MIC: susceptible at or below this value. Zone: susceptible at or above it.",
    )
    resistant = _limit(
        "Resistant limit",
        null=True,
        blank=True,
        help_text="MIC: resistant at or above this value. Zone: resistant at or below it. "
        "Optional when the document gives only a susceptible limit.",
    )
    middle = models.CharField(
        "Between the limits",
        max_length=20,
        choices=Middle.choices,
        blank=True,
        default="",
        help_text="The category of a value between the two limits.",
    )
    document = models.CharField(
        max_length=DOCUMENT_MAX,
        help_text="The document the row comes from, for example CLSI VET01S.",
    )
    edition = models.CharField(
        max_length=EDITION_MAX, help_text="Its edition, for example 7th edition (2024)."
    )
    is_demo = models.BooleanField("Demonstration values", default=False, editable=False)
    is_active = models.BooleanField(default=True, editable=False)
    end_reason = models.TextField(blank=True, editable=False)
    ended_at = models.DateTimeField(null=True, blank=True, editable=False)
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
    )
    revision = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )

    class Meta:
        ordering = ["drug__label", "species__common_name", "organism_group__name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["measure", "species", "organism_group", "drug", "body_site"],
                condition=Q(is_active=True),
                nulls_distinct=False,
                name="breakpoint_one_in_use",
                violation_error_message="A breakpoint in use already covers this measure, "
                "species, organism group, drug and body site. End it first.",
            ),
            models.CheckConstraint(
                condition=Q(measure__in=Measure.values), name="breakpoint_measure"
            ),
            models.CheckConstraint(
                condition=Q(susceptible__gte=0) & (Q(resistant__isnull=True) | Q(resistant__gte=0)),
                name="breakpoint_limits_positive",
                violation_error_message="Limits cannot be negative.",
            ),
            models.CheckConstraint(
                condition=Q(resistant__isnull=True)
                | Q(measure=Measure.MIC, resistant__gt=models.F("susceptible"))
                | Q(measure=Measure.ZONE, resistant__lt=models.F("susceptible")),
                name="breakpoint_limits_order",
                violation_error_message="For an MIC the resistant limit is above the susceptible "
                "limit; for a zone diameter it is below.",
            ),
            models.CheckConstraint(
                condition=Q(middle="") | Q(resistant__isnull=False, middle__in=Middle.values),
                name="breakpoint_middle",
                violation_error_message="A category between the limits needs a resistant limit.",
            ),
            models.CheckConstraint(
                condition=Q(document__regex=NOT_BLANK_PATTERN, edition__regex=NOT_BLANK_PATTERN),
                name="breakpoint_source",
                violation_error_message="Give the document and its edition.",
            ),
            models.CheckConstraint(
                condition=Q(is_active=True, end_reason="", ended_at__isnull=True, ended_by=None)
                | Q(
                    is_active=False,
                    end_reason__regex=NOT_BLANK_PATTERN,
                    ended_at__isnull=False,
                    ended_by__isnull=False,
                ),
                name="breakpoint_end_record",
                violation_error_message="An ended breakpoint keeps who ended it, when and why.",
            ),
        ]

    def __str__(self):
        return f"{self.drug.label} · {self.species} · {self.organism_group}"
