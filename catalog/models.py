"""The laboratory's sections, specimen types and units: the lists its tests, specimens and results
point at.

Each record keeps a short local code that never changes once saved, so that a later code map can
point an external terminology at it (a NAHLN specimen type for SPM-4, a UCUM unit) and the records
that name it keep meaning the same thing. The code format is the species' (animals.models). A
record is retired instead of deleted: it stays on the records that use it and is not offered for
new ones (catalog.selectors). Staff pages are in catalog.views; every change goes through
catalog.services, which audits it. The database refuses a change of a code and any deletion
(migration 0002).
"""

import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone

from animals.models import CODE_MAX, CODE_PATTERN, code_format

CODE_HELP = (
    "The laboratory's short code. Letters are saved as capitals. It never changes once saved."
)
# UCUM §3 (The Unified Code for Units of Measure, version 2.2, 2024-06-17): a UCUM expression is
# built from 7-bit ASCII characters 33 to 126 only, and white space is not part of it. This is a
# check of the characters, not of the expression: the product ships no UCUM table (open decision
# 8), so the laboratory answers for the code it types.
UCUM_PATTERN = r"^[!-~]+$"
UCUM_MAX = 40
UCUM_CHARACTERS = "A UCUM code uses only ASCII letters, digits and signs, with no spaces."
ucum_characters = RegexValidator(UCUM_PATTERN, UCUM_CHARACTERS)
# Characters refused in a symbol: controls (Unicode category Cc: tab, line feed), format
# characters (Cf: zero-width space U+200B, soft hyphen U+00AD, direction marks) and line and
# paragraph separators (Zl U+2028, Zp U+2029, where a printed report would break the line). Other
# characters are kept as typed; this is not a promise that every character left prints.
UNPRINTED_CATEGORIES = ("Cc", "Cf", "Zl", "Zp")


def printable_symbol(value):
    """Refuse a symbol holding a control, formatting or line-separator character
    (UNPRINTED_CATEGORIES); every other character, micro signs and superscripts included, is kept
    as typed."""
    found = sorted(
        {
            f"U+{ord(char):04X}"
            for char in value
            if unicodedata.category(char) in UNPRINTED_CATEGORIES
        }
    )
    if found:
        raise ValidationError(
            "Remove the characters that do not print from the symbol (%(found)s): control, "
            "formatting and line-separator characters such as a tab, a zero-width space, a soft "
            "hyphen or a line separator.",
            code="unprinted",
            params={"found": ", ".join(found)},
        )


class Coolant(models.TextChoices):
    """What a specimen of the type travels on to the laboratory."""

    AMBIENT = "ambient", "None (ambient temperature)"
    COLD_PACKS = "cold_packs", "Cold packs"
    DRY_ICE = "dry_ice", "Dry ice"


class Section(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text=f"{CODE_HELP} For example CLINPATH or SEROLOGY.",
        error_messages={"unique": "Another section already uses this code."},
    )
    name = models.CharField(max_length=80, help_text="The name staff and submitters use.")
    lead = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="led_sections",
        verbose_name="Lead supervisor",
        help_text="Optional. A Laboratory supervisor or Administrator who leads the section.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                condition=Q(is_active=True),
                name="section_active_name",
                violation_error_message="Another active section already has this name.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="section_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
        ]

    def __str__(self):
        return self.name


class SpecimenType(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text=f"{CODE_HELP} For example SERUM or WB-EDTA.",
        error_messages={"unique": "Another specimen type already uses this code."},
    )
    name = models.CharField(
        max_length=80, help_text="The name submitters and staff use, for example Serum."
    )
    container = models.CharField(
        "Container or tube",
        max_length=80,
        blank=True,
        help_text="Optional. What the specimen arrives in, for example Red-top tube or "
        "Formalin jar.",
    )
    coolant = models.CharField(
        "Coolant",
        max_length=20,
        choices=Coolant.choices,
        help_text="What the specimen travels on to the laboratory.",
    )
    divisible = models.BooleanField(
        "Can be divided",
        default=False,
        help_text="A specimen of this type can be divided into parts for several tests.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                condition=Q(is_active=True),
                name="specimentype_active_name",
                violation_error_message="Another active specimen type already has this name.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="specimentype_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=Q(coolant__in=Coolant.values),
                name="specimentype_coolant",
                violation_error_message="Choose a coolant from the list.",
            ),
        ]

    def __str__(self):
        return self.name


class Unit(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text=f"{CODE_HELP} For example MMOL-L.",
        error_messages={"unique": "Another unit already uses this code."},
    )
    # Stored exactly as typed, apart from spaces before and after: capitals, micro signs and
    # superscripts are what a report prints. Unique as stored, so mg and Mg are two units.
    symbol = models.CharField(
        max_length=40,
        unique=True,
        validators=[printable_symbol],
        help_text="Printed on reports exactly as written here, for example mmol/L or ×10³/µL.",
        error_messages={"unique": "Another unit already has this symbol."},
    )
    ucum_code = models.CharField(
        "UCUM code",
        max_length=UCUM_MAX,
        blank=True,
        validators=[ucum_characters],
        help_text="Optional. The unit's code in the Unified Code for Units of Measure, for "
        "results sent in messages. Letters keep their case.",
    )
    description = models.CharField(
        max_length=120, blank=True, help_text="Optional, for example Millimoles per litre."
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["symbol", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="unit_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=~Q(symbol=""),
                name="unit_symbol_given",
                violation_error_message="Give the symbol printed on reports.",
            ),
            models.CheckConstraint(
                condition=Q(ucum_code="") | Q(ucum_code__regex=UCUM_PATTERN),
                name="unit_ucum_code_characters",
                violation_error_message=UCUM_CHARACTERS,
            ),
        ]

    def __str__(self):
        return self.symbol


# The test catalog: orderable tests, the components each reports, the choice lists a choice
# component reads from, and the revisions that keep each test as it was. A test and its components
# are the stable records: an interval or a result points at a component, and an order at a test and
# the revision in force when it was ordered. Every saved change to what a test is (its own details
# or its components) freezes a new TestRevision (catalog.revisions), so a revision never changes
# after it is made and an order or a result reads what it was made against without asking whether
# the test is in use. Changes go through catalog.lab_tests and catalog.choice_lists, which audit
# them; the database refuses a change of a code, a component's test, kind or list, a choice value's
# list, any deletion and any change to a revision (migration 0004).

DECIMALS_MAX = 6


class ResultKind(models.TextChoices):
    """What a component's result is."""

    NUMERIC = "numeric", "Numeric"
    CHOICE = "choice", "Choice from a list"
    TEXT = "text", "Text"
    TITRE = "titre", "Titre"
    CULTURE = "culture", "Culture"
    NARRATIVE = "narrative", "Narrative"
    MIC = "mic", "Susceptibility: MIC (µg/mL)"
    ZONE = "zone", "Susceptibility: zone diameter (mm)"


# Antimicrobial susceptibility: a line per drug of the component's list (its panel), each with a
# measured value and an interpretation worked from the laboratory's breakpoints
# (catalog.breakpoints). The kind says what is measured.
SUSCEPTIBILITY_KINDS = (ResultKind.MIC, ResultKind.ZONE)
SUSCEPTIBILITY_UNITS = {ResultKind.MIC: "µg/mL", ResultKind.ZONE: "mm"}


class ChoiceList(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text=f"{CODE_HELP} For example POS-NEG.",
        error_messages={"unique": "Another choice list already uses this code."},
    )
    name = models.CharField(
        max_length=80, help_text="The name staff see when they choose the list for a component."
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                condition=Q(is_active=True),
                name="choicelist_active_name",
                violation_error_message="Another active choice list already has this name.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="choicelist_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
        ]

    def __str__(self):
        return self.name


class ChoiceValue(models.Model):
    choice_list = models.ForeignKey(ChoiceList, on_delete=models.PROTECT, related_name="values")
    code = models.CharField(
        max_length=CODE_MAX,
        validators=[code_format],
        help_text="A short code, unique within the list. Letters are saved as capitals. It never "
        "changes once saved.",
    )
    # Stored as typed, apart from spaces before and after: it is what a report prints.
    label = models.CharField(
        max_length=80, help_text="Printed on reports exactly as written, for example Positive."
    )
    order = models.PositiveSmallIntegerField(
        "Order", help_text="Where the value is offered in the list: lower numbers first."
    )
    abnormal = models.BooleanField(
        "Abnormal finding",
        default=False,
        help_text="This value reports an abnormal finding, such as Positive.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["choice_list", "order", "code", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["choice_list", "code"],
                name="choicevalue_list_code",
                violation_error_message="Another value of this list already uses this code.",
            ),
            models.UniqueConstraint(
                F("choice_list"),
                Lower("label"),
                condition=Q(is_active=True),
                name="choicevalue_active_label",
                violation_error_message="Another active value of this list has this label.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="choicevalue_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=~Q(label=""),
                name="choicevalue_label_given",
                violation_error_message="Give the label printed on reports.",
            ),
        ]

    def __str__(self):
        return self.label


class Test(models.Model):
    __test__ = False  # a laboratory test, not a test case: pytest does not collect it

    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text=f"{CODE_HELP} For example CBC or T4.",
        error_messages={"unique": "Another test already uses this code."},
    )
    name = models.CharField(
        max_length=120, help_text="The name submitters order by, for example Complete blood count."
    )
    section = models.ForeignKey(
        Section,
        on_delete=models.PROTECT,
        related_name="tests",
        help_text="The section that performs the test and whose worklist it appears on.",
    )
    species = models.ManyToManyField(
        "animals.Species",
        blank=True,
        related_name="catalog_tests",
        verbose_name="Offered for species",
        help_text="Leave empty to offer the test for every species.",
    )
    specimen_types = models.ManyToManyField(
        SpecimenType,
        related_name="tests",
        verbose_name="Specimen types accepted",
        help_text="The specimen types the test can be run on.",
    )
    turnaround = models.CharField(
        "Turnaround target",
        max_length=80,
        blank=True,
        help_text="Optional. In business days, as submitters read it, for example 1 to 2 "
        "business days.",
    )
    submitter_note = models.TextField(
        "Note for submitters",
        max_length=1000,
        blank=True,
        help_text="Optional. Collection or shipping instructions submitters read with the test. "
        "Do not put a person's contact details here.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    # The revision new orders are made against: the newest. Set in the transaction that freezes
    # it (catalog.revisions.freeze); the database keeps it a revision of this test that never
    # goes back to an earlier one.
    current_revision = models.ForeignKey(
        "TestRevision",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        editable=False,
    )

    @property
    def official_form(self):
        """The requirements in force, or None for an ordinary test."""
        if self.current_revision_id is None:
            return None
        return self.current_revision.official_form

    @property
    def current_revision_number(self):
        """A saved revision starts at one. An imported test may still lack its first revision."""
        return self.current_revision.number if self.current_revision_id is not None else 0

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                Lower("name"),
                condition=Q(is_active=True),
                name="test_active_name",
                violation_error_message="Another active test already has this name.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="test_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
        ]

    @property
    def pool_member_limit(self):
        """The limit for new orders. An existing order always uses its own revision."""
        if self.current_revision_id is None:
            return None
        return self.current_revision.pool_member_limit

    def __str__(self):
        return self.name


class TestRevision(models.Model):
    """A test and its active components as they were after one saved change, frozen as JSON
    (catalog.revisions.content: schema `vl.test-revision/1`). Append-only: the database refuses
    any change or deletion."""

    __test__ = False

    test = models.ForeignKey(Test, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    content = models.JSONField()
    reason = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    # The method the test was performed under when the revision was written: its approved method
    # then (catalog.method_models), or none. Written with the revision and never changed, so an
    # order made against the revision says under which method its results were produced.
    method = models.ForeignKey(
        "catalog.Method",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="test_revisions",
        editable=False,
    )

    @property
    def official_form(self):
        return self.content["test"].get("official_form")

    class Meta:
        ordering = ["test", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["test", "number"], name="testrevision_test_number"),
            models.CheckConstraint(condition=Q(number__gte=1), name="testrevision_number"),
        ]

    @property
    def pool_member_limit(self):
        # Older revisions and tests without a laboratory-supplied limit omit this key.
        return self.content.get("test", {}).get("pool_member_limit")

    def __str__(self):
        return f"{self.content.get('test', {}).get('code', '')} revision {self.number}"


class Component(models.Model):
    """One line a test's result reports. Its test, code, kind and choice list never change once
    saved, so it is the same component in every revision of its test."""

    test = models.ForeignKey(Test, on_delete=models.PROTECT, related_name="components")
    code = models.CharField(
        max_length=CODE_MAX,
        validators=[code_format],
        help_text="A short code, unique within the test, for example WBC. Letters are saved as "
        "capitals. It never changes once saved.",
    )
    name = models.CharField(
        max_length=80, help_text="Printed on reports, for example White blood cells."
    )
    kind = models.CharField(
        "Result kind",
        max_length=20,
        choices=ResultKind.choices,
        help_text="What the result is. It never changes once saved.",
    )
    unit = models.ForeignKey(
        Unit,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="components",
        help_text="Numeric results only. Optional, for a value with no unit such as a ratio.",
    )
    decimals = models.PositiveSmallIntegerField(
        "Decimal places",
        null=True,
        blank=True,
        help_text=f"Numeric results only: the decimal places reported, 0 to {DECIMALS_MAX}.",
    )
    choice_list = models.ForeignKey(
        ChoiceList,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="components",
        help_text="Choice results: the list the result is chosen from. Susceptibility results: "
        "the drugs of the panel. It never changes once saved.",
    )
    amount_list = models.ForeignKey(
        ChoiceList,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="amount_components",
        help_text="Local codes for the amount on a supplied finding.",
    )
    identification_list = models.ForeignKey(
        ChoiceList,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="identification_components",
        help_text="Local codes for the supplied identification. Choose a separate list.",
    )
    titre = models.JSONField("Titre settings", blank=True, null=True)
    calculation = models.JSONField("Calculation", blank=True, null=True)
    order = models.PositiveSmallIntegerField(
        "Print order", help_text="Where the line is printed: lower numbers first."
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["test", "order", "code", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["test", "code"],
                name="component_test_code",
                violation_error_message="Another component of this test already uses this code.",
            ),
            models.UniqueConstraint(
                F("test"),
                Lower("name"),
                condition=Q(is_active=True),
                name="component_active_name",
                violation_error_message="Another active component of this test has this name.",
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="component_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
            models.CheckConstraint(
                condition=Q(
                    kind=ResultKind.NUMERIC,
                    titre__isnull=True,
                    choice_list__isnull=True,
                    decimals__isnull=False,
                    decimals__lte=DECIMALS_MAX,
                )
                | Q(
                    kind=ResultKind.CHOICE,
                    titre__isnull=True,
                    choice_list__isnull=False,
                    unit__isnull=True,
                    decimals__isnull=True,
                )
                | Q(
                    kind__in=(ResultKind.TEXT, ResultKind.CULTURE, ResultKind.NARRATIVE),
                    titre__isnull=True,
                    choice_list__isnull=True,
                    unit__isnull=True,
                    decimals__isnull=True,
                )
                | Q(
                    kind=ResultKind.TITRE,
                    titre__isnull=False,
                    choice_list__isnull=True,
                    unit__isnull=True,
                    decimals__isnull=True,
                )
                | Q(
                    kind__in=SUSCEPTIBILITY_KINDS,
                    titre__isnull=True,
                    choice_list__isnull=False,
                    unit__isnull=True,
                    decimals__isnull=True,
                ),
                name="component_kind_details",
                violation_error_message="Check the details for this result kind.",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        kind=ResultKind.CULTURE,
                        amount_list__isnull=False,
                        identification_list__isnull=False,
                    )
                    & ~Q(amount_list=F("identification_list"))
                )
                | (
                    ~Q(kind=ResultKind.CULTURE)
                    & Q(amount_list__isnull=True, identification_list__isnull=True)
                ),
                name="component_culture_lists",
                violation_error_message=(
                    "A culture result needs separate amount and identification lists."
                ),
            ),
        ]

    def __str__(self):
        return self.name


# Reference intervals, kept beside the catalog's own records (catalog.interval_models).
# Antimicrobial susceptibility breakpoints and organism groups (catalog.breakpoint_models).
from .breakpoint_models import Breakpoint, OrganismGroup  # noqa: E402, F401
from .interval_models import ReferenceInterval  # noqa: E402, F401

# The method register.
from .method_models import Method, MethodCorrection, MethodEvidence  # noqa: E402, F401

# Panels of tests ordered together (catalog.panel_models).
from .panel_models import Panel, PanelRevision  # noqa: E402, F401
