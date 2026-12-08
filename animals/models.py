"""The laboratory's species and their breeds.

A species keeps a short local code that never changes once saved, so that a later code map can
point an external terminology at it and the records that name it keep meaning the same thing. A
species or breed is retired instead of deleted: it stays on the records that use it and is not
offered for new ones (animals.selectors). Staff pages are in animals.views; every change goes
through animals.services, which audits it. The database refuses a change of a species' code, of
a breed's species, and of a breed's code once one is given (migration 0002).
"""

from django.core.validators import RegexValidator
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

CODE_PATTERN = r"^[A-Z0-9][A-Z0-9_-]*$"
CODE_MAX = 20
code_format = RegexValidator(
    CODE_PATTERN,
    "Use capital letters, digits, hyphens and underscores, starting with a letter or digit.",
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
        error_messages={"unique": "Another species already uses this code."},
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
                violation_error_message="Another active species already has this common name.",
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
                violation_error_message="This species already has a breed of this name.",
            ),
            models.UniqueConstraint(
                fields=["species", "code"],
                condition=~Q(code=""),
                name="breed_species_code",
                violation_error_message="Another breed of this species already uses this code.",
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
