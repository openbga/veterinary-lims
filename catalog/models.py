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
from django.db.models import Q
from django.db.models.functions import Lower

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
