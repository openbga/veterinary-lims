"""Code maps: the laboratory's own records linked to codes in external code systems.

A CodeMap says that, from its first day (`valid_from`) until its end (`valid_to`, the first day it
no longer applies; none while it has no end), the laboratory's record of a kind (`local_kind`)
with a code (`local_code`, terminology.local_codes) is written as `code` in a code system
(`system`), with the system's display text and the release the code comes from. A map points at
the local record by its code, not by a key, so it can be loaded before or after the record and it
survives the record's retirement.

At most one map of a record and a system is in use on any day. terminology.services refuses an
overlap holding the map key's lock, and the database repeats the check under the same lock
(migration 0001). A map is never deleted: it is ended. Its code, display text, release and note
can be corrected with a reason; what it maps (kind, local code, system) and its first day never
change. Every change is audited in its transaction.

The product ships no terminology content: every code here is entered by the laboratory under its
own licences. The demonstration's maps use invented codes in an invented system and carry
`is_demo`, which the pages show wherever a map appears.
"""

import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone

from core.blank_text import NOT_BLANK_PATTERN

LOCAL_CODE_MAX = 41  # two codes of animals.models.CODE_MAX joined by local_codes.SEPARATOR
SYSTEM_MAX = 120
CODE_MAX = 100
DISPLAY_MAX = 255
RELEASE_MAX = 80
NOTE_MAX = 1000

# Characters refused in a map's text: controls (Cc: tab, line feed), format characters (Cf:
# zero-width space, soft hyphen, direction marks) and line and paragraph separators (Zl, Zp).
UNPRINTED_CATEGORIES = ("Cc", "Cf", "Zl", "Zp")


def printed_text(value):
    """Refuse text holding a control, formatting or line-separator character. Every other
    character is kept as typed: a code's case and punctuation are the code system's."""
    found = sorted(
        {
            f"U+{ord(char):04X}"
            for char in value
            if unicodedata.category(char) in UNPRINTED_CATEGORIES
        }
    )
    if found:
        raise ValidationError(
            "Remove the characters that do not print (%(found)s): control, formatting and "
            "line-separator characters such as a tab, a line break or a zero-width space.",
            code="unprinted",
            params={"found": ", ".join(found)},
        )


class LocalKind(models.TextChoices):
    """The kinds of the laboratory's records a code map points at. Organisms arrive with their
    own item: a map of one can be kept now, by code, but no list offers organisms yet."""

    SPECIES = "species", "Species"
    BREED = "breed", "Breed"
    SPECIMEN_TYPE = "specimen_type", "Specimen type"
    TEST = "test", "Test"
    COMPONENT = "component", "Test component"
    UNIT = "unit", "Unit"
    ORGANISM = "organism", "Organism"
    CHOICE_VALUE = "choice_value", "Result choice"


# Kinds identified within the record they belong to (terminology.local_codes): a breed within its
# species, a component within its test, a result choice within its list.
COMPOUND_KINDS = (LocalKind.BREED, LocalKind.COMPONENT, LocalKind.CHOICE_VALUE)


class CodeMap(models.Model):
    local_kind = models.CharField(
        "Kind of record",
        max_length=20,
        choices=LocalKind.choices,
        help_text="Which of the laboratory's lists the record is on.",
    )
    local_code = models.CharField(
        "Local code",
        max_length=LOCAL_CODE_MAX,
        help_text="The laboratory's code of the record. A breed, a test component and a result "
        "choice are written with the code they belong to first: DOG/BEAGLE, CBC/WBC, "
        "POS-NEG/POS.",
    )
    system = models.CharField(
        "Code system",
        max_length=SYSTEM_MAX,
        validators=[printed_text],
        help_text="The external code system, for example LOINC, SNOMED CT, UCUM, a NAHLN value "
        "set or another system the laboratory names. Capitals are ignored when systems are "
        "compared.",
    )
    code = models.CharField(
        max_length=CODE_MAX,
        validators=[printed_text],
        help_text="The code in that system, exactly as the system writes it.",
    )
    display = models.CharField(
        "Display text",
        max_length=DISPLAY_MAX,
        blank=True,
        validators=[printed_text],
        help_text="Optional. The system's display text for the code, as its release writes it.",
    )
    system_release = models.CharField(
        "Release",
        max_length=RELEASE_MAX,
        blank=True,
        validators=[printed_text],
        help_text="Optional. The release or version of the system the code comes from.",
    )
    valid_from = models.DateField(
        "In use from", help_text="The first day the map applies. It never changes once saved."
    )
    valid_to = models.DateField(
        "Ends on",
        null=True,
        blank=True,
        help_text="Optional. The first day the map no longer applies. Leave empty while it has "
        "no end.",
    )
    note = models.TextField(
        max_length=NOTE_MAX,
        blank=True,
        help_text="Optional. Why this code was chosen, or a reference the laboratory keeps. Do "
        "not put a person's contact details here.",
    )
    # Set only by the demonstration seed: the map's code and system are invented.
    is_demo = models.BooleanField("Demonstration value", default=False, editable=False)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", editable=False
    )

    class Meta:
        ordering = ["local_kind", "local_code", "system", "valid_from", "pk"]
        constraints = [
            models.UniqueConstraint(
                F("local_kind"),
                F("local_code"),
                Lower("system"),
                F("valid_from"),
                name="codemap_key_first_day",
                violation_error_message="This record already has a map in this system from "
                "that day.",
            ),
            models.CheckConstraint(
                condition=Q(local_kind__in=LocalKind.values),
                name="codemap_local_kind",
                violation_error_message="Choose a kind of record from the list.",
            ),
            models.CheckConstraint(
                condition=Q(local_code__regex=r"^[A-Z0-9][A-Z0-9_-]*(/[A-Z0-9][A-Z0-9_-]*)?$"),
                name="codemap_local_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores "
                "in the local code, with one slash between two codes.",
            ),
            models.CheckConstraint(
                condition=Q(local_kind__in=COMPOUND_KINDS, local_code__contains="/")
                | (~Q(local_kind__in=COMPOUND_KINDS) & ~Q(local_code__contains="/")),
                name="codemap_local_code_parts",
                violation_error_message="A breed, a test component and a result choice are "
                "written with the code they belong to first and a slash; other records with "
                "their code alone.",
            ),
            models.CheckConstraint(
                # Rule 28: blank by core.blank_text, the same on every server, not ''.
                condition=Q(system__regex=NOT_BLANK_PATTERN) & Q(code__regex=NOT_BLANK_PATTERN),
                name="codemap_system_and_code_given",
                violation_error_message="Give the code system and the code.",
            ),
            models.CheckConstraint(
                condition=Q(valid_to__isnull=True) | Q(valid_to__gte=F("valid_from")),
                name="codemap_ends_after_start",
                violation_error_message="The end cannot be before the first day in use.",
            ),
        ]

    def __str__(self):
        return f"{self.local_code} → {self.system} {self.code}"
