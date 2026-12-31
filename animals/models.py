"""The laboratory's species and their breeds, and the animals kept under its client organizations.

A species keeps a short local code that never changes once saved, so that a later code map can
point an external terminology at it and the records that name it keep meaning the same thing. A
species or breed is retired instead of deleted: it stays on the records that use it and is not
offered for new ones (animals.selectors). Staff pages are in animals.views; every change goes
through animals.services, which audits it. The database refuses a change of a species' code, of
a breed's species, and of a breed's code once one is given (migration 0002).

An animal (Animal) belongs to one client organization for good and carries any number of
identifiers (AnimalIdentifier); it takes its number from AnimalNumberCounter (core.numbering).
Its changes go through animals.services too; the database rules are in migration 0004.
"""

import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower, Trim
from django.utils import timezone
from django.utils.translation import gettext_noop

from core.blank_text import NOT_BLANK_PATTERN
from core.numbering import Counter

from .vocabulary import AgeUnit, Sex, age_at

CODE_PATTERN = r"^[A-Z0-9][A-Z0-9_-]*$"
CODE_MAX = 20
code_format = RegexValidator(
    CODE_PATTERN,
    gettext_noop(  # worded where the form is translated (core.language)
        "Use capital letters, digits, hyphens and underscores, starting with a letter or digit."
    ),
)


class TaxonomicGroup(models.TextChoices):
    """The broad group a species belongs to, for finding and grouping species. Not a taxonomy:
    the laboratory chooses the group that suits its work."""

    CANINE = "canine", "Canine"
    FELINE = "feline", "Feline"
    EQUINE = "equine", "Equine"
    BOVINE = "bovine", "Bovine"
    OVINE = "ovine", "Ovine"
    CAPRINE = "caprine", "Caprine"
    PORCINE = "porcine", "Porcine"
    CAMELID = "camelid", "Camelid"
    CERVID = "cervid", "Cervid"
    AVIAN = "avian", "Avian"
    LAGOMORPH = "lagomorph", "Lagomorph"
    RODENT = "rodent", "Rodent"
    MUSTELID = "mustelid", "Mustelid"
    OTHER_MAMMAL = "other_mammal", "Other mammal"
    REPTILE = "reptile", "Reptile"
    AMPHIBIAN = "amphibian", "Amphibian"
    FISH = "fish", "Fish"
    INVERTEBRATE = "invertebrate", "Invertebrate"
    OTHER = "other", "Other"


class Species(models.Model):
    code = models.CharField(
        max_length=CODE_MAX,
        unique=True,
        validators=[code_format],
        help_text="The laboratory's short code, for example DOG or CATTLE. Letters are saved as "
        "capitals. It never changes once saved.",
        error_messages={"unique": gettext_noop("Another species already uses this code.")},
    )
    common_name = models.CharField(max_length=80, help_text="The name staff and clients use.")
    scientific_name = models.CharField(
        max_length=120, blank=True, help_text="Optional, for example Canis lupus familiaris."
    )
    group = models.CharField(
        "Taxonomic group",
        max_length=20,
        choices=TaxonomicGroup.choices,
        help_text="The broad group the laboratory files this species under.",
    )
    neutered_sex_values = models.BooleanField(
        "Uses castrated and spayed",
        default=True,
        help_text="Offer Castrated male and Spayed female as an animal's sex, besides Male, "
        "Female and Unknown.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["common_name", "pk"]
        verbose_name = "species"
        verbose_name_plural = "species"
        constraints = [
            models.UniqueConstraint(
                Lower("common_name"),
                condition=Q(is_active=True),
                name="species_active_common_name",
                violation_error_message=gettext_noop(
                    "Another active species already has this common name."
                ),
            ),
            models.CheckConstraint(
                condition=Q(code__regex=CODE_PATTERN),
                name="species_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
        ]

    def __str__(self):
        return self.common_name


class Breed(models.Model):
    species = models.ForeignKey(Species, on_delete=models.PROTECT, related_name="breeds")
    name = models.CharField("Breed name", max_length=80)
    code = models.CharField(
        max_length=CODE_MAX,
        blank=True,
        validators=[code_format],
        help_text="Optional short code, unique within the species. Letters are saved as "
        "capitals. Once given it never changes.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["species", "name", "pk"]
        constraints = [
            models.UniqueConstraint(
                F("species"),
                Lower("name"),
                name="breed_species_name",
                violation_error_message=gettext_noop(
                    "This species already has a breed of this name."
                ),
            ),
            models.UniqueConstraint(
                fields=["species", "code"],
                condition=~Q(code=""),
                name="breed_species_code",
                violation_error_message=gettext_noop(
                    "Another breed of this species already uses this code."
                ),
            ),
            models.CheckConstraint(
                condition=Q(code="") | Q(code__regex=CODE_PATTERN),
                name="breed_code_format",
                violation_error_message="Use capital letters, digits, hyphens and underscores in "
                "the code.",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.species})"


# Organization kinds whose animals are their clients' patients: an animal kept under one of them
# may carry its owner's name as text. Under any other kind the organization is the owner.
PRACTICE_TYPES = frozenset(
    {"companion_practice", "mixed_practice", "equine_practice", "specialty_hospital"}
)
NUMBER_PATTERN = r"^AN-[0-9]{6,}$"
# The models' refusals marked here are worded where a form is translated (core.language).
BREED_TWICE = gettext_noop("Choose a breed from the list or write one, not both.")


class AnimalNumberCounter(Counter):
    """The last animal number given (core.numbering): one series for the installation."""


class Animal(models.Model):
    """One animal the laboratory receives specimens from, kept under the client organization
    whose patient or stock it is. Numbered once (AN-000123) and never renumbered; it stays with
    that organization; deactivated, never deleted (migration 0004)."""

    number = models.CharField(max_length=20, unique=True, editable=False)
    client = models.ForeignKey(
        "clients.Client",
        on_delete=models.PROTECT,
        related_name="animals",
        verbose_name="client organization",
    )
    name = models.CharField(
        "Animal name",
        max_length=80,
        blank=True,
        help_text="The name the client uses. Leave blank for an animal known by its identifiers.",
    )
    species = models.ForeignKey(Species, on_delete=models.PROTECT, related_name="animals")
    breed = models.ForeignKey(
        Breed, on_delete=models.PROTECT, null=True, blank=True, related_name="animals"
    )
    breed_text = models.CharField(
        "Breed as written",
        max_length=80,
        blank=True,
        help_text="For a breed not on the species' list, or a cross, as the submitter wrote it.",
    )
    sex = models.CharField(max_length=20, choices=Sex.choices, default=Sex.UNKNOWN)
    birth_date = models.DateField("Date of birth", null=True, blank=True)
    estimated_age_value = models.DecimalField(
        "Estimated age",
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="When the date of birth is not known.",
    )
    estimated_age_unit = models.CharField(
        "Age unit", max_length=10, choices=AgeUnit.choices, blank=True
    )
    estimated_age_given_on = models.DateField(
        "Age given on",
        null=True,
        blank=True,
        help_text="The day the estimate was true, so the age can be worked out on later days.",
    )
    markings = models.TextField(
        "Colour and markings",
        max_length=500,
        blank=True,
        help_text="As the submitter describes them, for example Black and tan, white blaze.",
    )
    owner_name = models.CharField(
        "Owner's name",
        max_length=160,
        blank=True,
        help_text="For a practice's patient. Not shown in the change history.",
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        editable=False,
        related_name="+",
    )

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(number__regex=NUMBER_PATTERN),
                name="animal_number_format",
                violation_error_message="An animal number is AN- and at least six digits.",
            ),
            models.CheckConstraint(
                condition=Q(sex__in=Sex.values),
                name="animal_sex_value",
                violation_error_message="Choose a sex from the list.",
            ),
            models.CheckConstraint(
                condition=Q(birth_date__isnull=True) | Q(estimated_age_value__isnull=True),
                name="animal_age_one_way",
                violation_error_message=gettext_noop(
                    "Give a date of birth or an estimated age, not both."
                ),
            ),
            models.CheckConstraint(
                condition=Q(
                    estimated_age_value__isnull=True,
                    estimated_age_unit="",
                    estimated_age_given_on__isnull=True,
                )
                | Q(
                    estimated_age_value__isnull=False,
                    estimated_age_value__gte=0,
                    estimated_age_unit__in=AgeUnit.values,
                    estimated_age_given_on__isnull=False,
                ),
                name="animal_estimated_age_complete",
                violation_error_message=gettext_noop(
                    "An estimated age needs its number, its unit and the day it was given."
                ),
            ),
            models.CheckConstraint(
                condition=Q(breed__isnull=True) | Q(breed_text=""),
                name="animal_breed_one_way",
                violation_error_message=BREED_TWICE,
            ),
        ]

    def __str__(self):
        return f"{self.number} {self.name}".strip()

    @property
    def label(self):
        """How pages name the animal: its name, or its number when it has none."""
        return self.name or self.number

    @property
    def breed_shown(self):
        return self.breed.name if self.breed_id else self.breed_text

    def age_at(self, on):
        """Its age on day `on` (animals.vocabulary.age_at), or None."""
        return age_at(
            on,
            birth_date=self.birth_date,
            estimated_value=self.estimated_age_value,
            estimated_unit=self.estimated_age_unit,
            estimated_on=self.estimated_age_given_on,
        )

    @property
    def age_today(self):
        """Its age today as a person reads it ("3 years", "about 7 months"), or ""."""
        age = self.age_at(timezone.localdate())
        return age.describe() if age else ""


KEY_MAX = 240
# Marked for the pages that are translated, which word them as they show them: the client portal's
# request form (submissions.views.portal_errors) and the forms of an animal and its identifiers.
NO_LETTER_OR_DIGIT = gettext_noop("An identifier needs at least one letter or digit.")
KEY_TOO_LONG = gettext_noop("This identifier is too long to compare. Shorten it.")


def identifier_key(value):
    """An identifier as it is compared, the one rule every path uses (the stored
    AnimalIdentifier.value_key, search, the duplicate check, the forms): Unicode NFKC
    normalization, case folding (normalized again), then only the characters str.isalnum()
    accepts. So "ß" and "ẞ" match, composed and decomposed accents match, full-width digits match
    ASCII digits, digits of another script stay themselves, and spaces and punctuation are
    ignored. The value itself is stored as written."""
    text = unicodedata.normalize("NFKC", value or "")
    text = unicodedata.normalize("NFKC", text.casefold())
    return "".join(character for character in text if character.isalnum())


class IdentifierScheme(models.TextChoices):
    """The identifier systems an animal's numbers come from (NAHLN HL7 Implementation Guide
    v5.0, PID-3: any number of identifier systems for one animal)."""

    AIN = "ain", "Official animal identification number (AIN)"
    MICROCHIP = "microchip", "Microchip"
    NUES_TAG = "nues_tag", "NUES ear tag"
    EAR_TAG = "ear_tag", "Ear tag"
    TATTOO = "tattoo", "Tattoo"
    BRAND = "brand", "Brand"
    REGISTRATION = "registration", "Registration number"
    CLIENT_OWN = "client_own", "Client's own number"
    OTHER = "other", "Other"


# Digits, with spaces allowed between them, as tags and scanners print them. The AIN is 15
# digits (APHIS Official Animal Identification Device Standards v3.1, 2024-11-05, Table 1); a
# microchip number is checked for digits and length only.
AIN_PATTERN = r"^ *([0-9] *){15}$"
MICROCHIP_PATTERN = r"^ *([0-9] *){9,15}$"
# The same rules as digit counts (fewest, most), for the forms' as-typed preview (animals.forms):
# the patterns above still decide on save.
DIGIT_COUNTS = {IdentifierScheme.AIN: (15, 15), IdentifierScheme.MICROCHIP: (9, 15)}
FORMAT_ERRORS = {
    IdentifierScheme.AIN: gettext_noop(
        "An official animal identification number is 15 digits, for example 840 003 456 789 012."
    ),
    IdentifierScheme.MICROCHIP: gettext_noop("A microchip number is 9 to 15 digits."),
}


class IdentifierQuerySet(models.QuerySet):
    def bulk_create(self, objs, *args, **kwargs):
        """Write each identifier's matching key, as save() does, before inserting them."""
        objs = list(objs)
        for obj in objs:
            obj.value_key = identifier_key(obj.value)
        return super().bulk_create(objs, *args, **kwargs)


class AnimalIdentifier(models.Model):
    """One identifier an animal carries: its scheme and its value exactly as written, apart from
    surrounding spaces. The value never changes (migration 0004): a wrong one is deactivated, with
    a reason, and the right one added. `value_key` (IdentifierKey) is what is compared: its
    letters and digits in capitals, for finding it however it was spaced or punctuated."""

    animal = models.ForeignKey(Animal, on_delete=models.PROTECT, related_name="identifiers")
    scheme = models.CharField(max_length=20, choices=IdentifierScheme.choices)
    value = models.CharField(
        "Identifier",
        max_length=60,
        help_text="Exactly as written on the tag, chip or form, apart from spaces before or "
        "after it. Compared by its letters and digits only.",
    )
    # The application's rule (identifier_key), written on every save: the database does not
    # classify Unicode, so it checks only that the key is not empty. A row written with raw SQL
    # can carry a key that does not match its value.
    value_key = models.CharField(max_length=KEY_MAX, db_index=True, editable=False)

    objects = IdentifierQuerySet.as_manager()
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        editable=False,
        related_name="+",
    )

    class Meta:
        ordering = ["-is_active", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["animal", "scheme", "value_key"],
                condition=Q(is_active=True),
                name="animal_identifier_active",
                violation_error_message=gettext_noop("This animal already has this identifier."),
            ),
            models.CheckConstraint(
                condition=Q(scheme__in=IdentifierScheme.values),
                name="animal_identifier_scheme",
                violation_error_message="Choose a scheme from the list.",
            ),
            models.CheckConstraint(
                condition=~Q(value_key=""),
                name="animal_identifier_value",
                violation_error_message=NO_LETTER_OR_DIGIT,
            ),
            models.CheckConstraint(
                condition=Q(value=Trim("value")),
                name="animal_identifier_trimmed",
                violation_error_message="Write the identifier without spaces before or after it.",
            ),
            models.CheckConstraint(
                condition=~Q(scheme=IdentifierScheme.AIN) | Q(value__regex=AIN_PATTERN),
                name="animal_identifier_ain_format",
                violation_error_message=FORMAT_ERRORS[IdentifierScheme.AIN],
            ),
            models.CheckConstraint(
                condition=~Q(scheme=IdentifierScheme.MICROCHIP) | Q(value__regex=MICROCHIP_PATTERN),
                name="animal_identifier_microchip_format",
                violation_error_message=FORMAT_ERRORS[IdentifierScheme.MICROCHIP],
            ),
        ]

    def __str__(self):
        return f"{self.get_scheme_display()} {self.value}"

    @property
    def scheme_short(self):
        """The scheme as compact tables name it: AIN for the official number, else its label."""
        return "AIN" if self.scheme == IdentifierScheme.AIN else self.get_scheme_display()

    def save(self, *args, **kwargs):
        self.value_key = identifier_key(self.value)
        super().save(*args, **kwargs)

    def clean(self):
        super().clean()
        key = identifier_key(self.value)
        if self.value and not key:
            raise ValidationError({"value": NO_LETTER_OR_DIGIT})
        if len(key) > KEY_MAX:
            raise ValidationError({"value": KEY_TOO_LONG})
        self.value_key = key
        pattern = {
            IdentifierScheme.AIN: AIN_PATTERN,
            IdentifierScheme.MICROCHIP: MICROCHIP_PATTERN,
        }.get(self.scheme)
        if pattern and self.value and not re.fullmatch(pattern, self.value):
            raise ValidationError({"value": FORMAT_ERRORS[self.scheme]})


class GroupKind(models.TextChoices):
    HERD = "herd", "Herd"
    FLOCK = "flock", "Flock"
    PEN = "pen", "Pen"
    TANK = "tank", "Tank"
    LOT = "lot", "Lot"
    OTHER = "other", "Other"


class GroupNumberCounter(Counter):
    """The last group number issued by this laboratory."""


class AnimalGroup(models.Model):
    """One client's single-species group. Numbers of animals belong to the submission."""

    number = models.CharField(max_length=22, unique=True, editable=False)
    client = models.ForeignKey(
        "clients.Client",
        on_delete=models.PROTECT,
        related_name="animal_groups",
        verbose_name="client organization",
    )
    premises = models.ForeignKey(
        "clients.ClientSite",
        on_delete=models.PROTECT,
        related_name="animal_groups",
        verbose_name="premises",
    )
    name = models.CharField(
        "Group name",
        max_length=80,
        help_text="Use the client's name or identifier for this group. Leave out personal details.",
    )
    kind = models.CharField("Group kind", max_length=10, choices=GroupKind.choices)
    species = models.ForeignKey(Species, on_delete=models.PROTECT, related_name="animal_groups")
    production_class = models.CharField(
        max_length=80, blank=True, help_text="As the client describes it, if known."
    )
    is_active = models.BooleanField("Active", default=True)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, editable=False, related_name="+"
    )

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(number__regex=r"^GR-[0-9]{6,}$"), name="animal_group_number"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=GroupKind.values), name="animal_group_kind"
            ),
            models.CheckConstraint(
                condition=Q(name__regex=NOT_BLANK_PATTERN), name="animal_group_name"
            ),
        ]

    def __str__(self):
        return f"{self.number} {self.name}"
