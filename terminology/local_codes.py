"""How a code map names one of the laboratory's records: its kind and its local code.

A record's local code is its own code (animals.models.CODE_PATTERN, capitals, never changes once
saved), except for the records identified within another one, which are written with that one's
code first and a slash:

- a breed: the species' code and the breed's code, DOG/BEAGLE (a breed with no code cannot be
  mapped until it is given one; once given, a breed's code never changes);
- a test component: the test's code and the component's code, CBC/WBC;
- a result choice: the choice list's code and the value's code, POS-NEG/POS.

`local_code` builds it and `local_key` reads it off a record; every other module (the services,
the import, the selector a message asks, the pages) goes through these two and `clean_local_code`,
so the form is decided once.

`local_records` and `find_local` read the records through the selectors of animals and catalog,
without locking them: a map points at a code, not at a row, and never decides from the record.
"""

import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.urls import reverse

from animals import selectors as animal_selectors
from animals.models import CODE_MAX, CODE_PATTERN, Breed, Species
from catalog import selectors as catalog_selectors
from catalog.models import ChoiceValue, Component, SpecimenType, Test, Unit

from .models import COMPOUND_KINDS, LOCAL_CODE_MAX, LocalKind

SEPARATOR = "/"

# kind: (what the first part names, what the second part names) for the compound kinds.
PARTS = {
    LocalKind.BREED: ("species", "breed"),
    LocalKind.COMPONENT: ("test", "component"),
    LocalKind.CHOICE_VALUE: ("choice list", "value"),
}
EXAMPLES = {
    LocalKind.SPECIES: "DOG",
    LocalKind.BREED: "DOG/BEAGLE",
    LocalKind.SPECIMEN_TYPE: "SERUM",
    LocalKind.TEST: "CBC",
    LocalKind.COMPONENT: "CBC/WBC",
    LocalKind.UNIT: "MMOL-L",
    LocalKind.ORGANISM: "ECOLI",
    LocalKind.CHOICE_VALUE: "POS-NEG/POS",
}
# The kinds a list of what is not yet mapped goes through. Organisms arrive with their own item.
LISTED_KINDS = tuple(kind for kind in LocalKind if kind != LocalKind.ORGANISM)

KIND_REFUSED = "Choose a kind of record from the list."
CODE_REQUIRED = "Give the record's local code."
NOT_ASCII = (
    "Codes use the letters A to Z, digits, hyphens and underscores only: this one has another "
    "character."
)


def _part(text):
    return bool(text) and len(text) <= CODE_MAX and re.fullmatch(CODE_PATTERN, text) is not None


def local_code(kind, code, within=None):
    """The local code of a record of `kind` whose own code is `code`; `within` is the code of the
    record it belongs to (the species of a breed, the test of a component, the list of a choice),
    required for those kinds and refused for the others. Codes are taken as saved (capitals)."""
    kind = LocalKind(kind)
    if (kind in COMPOUND_KINDS) != (within is not None):
        raise ValueError(
            f"Give `within` for a {kind.label.lower()}, and only for one of COMPOUND_KINDS."
        )
    return f"{within}{SEPARATOR}{code}" if within is not None else code


def local_key(record):
    """(kind, local code) of a Species, Breed, SpecimenType, Test, Component, Unit or
    ChoiceValue; None for a breed that has no code (it cannot be mapped until it has one). The
    related record a compound code names is read if not already read along."""
    if isinstance(record, Species):
        return LocalKind.SPECIES, local_code(LocalKind.SPECIES, record.code)
    if isinstance(record, Breed):
        if not record.code:
            return None
        return LocalKind.BREED, local_code(LocalKind.BREED, record.code, record.species.code)
    if isinstance(record, SpecimenType):
        return LocalKind.SPECIMEN_TYPE, local_code(LocalKind.SPECIMEN_TYPE, record.code)
    if isinstance(record, Test):
        return LocalKind.TEST, local_code(LocalKind.TEST, record.code)
    if isinstance(record, Component):
        return LocalKind.COMPONENT, local_code(LocalKind.COMPONENT, record.code, record.test.code)
    if isinstance(record, Unit):
        return LocalKind.UNIT, local_code(LocalKind.UNIT, record.code)
    if isinstance(record, ChoiceValue):
        return LocalKind.CHOICE_VALUE, local_code(
            LocalKind.CHOICE_VALUE, record.code, record.choice_list.code
        )
    raise TypeError(f"A {type(record).__name__} has no code map.")


def clean_kind(kind):
    """The kind as a LocalKind, or a ValidationError naming the field."""
    if isinstance(kind, str) and kind in LocalKind.values:
        return LocalKind(kind)
    raise ValidationError({"local_kind": KIND_REFUSED})


def clean_local_code(kind, text):
    """The local code typed for a record of `kind`, with spaces around it and around the slash
    removed and letters in capitals; a ValidationError on `local_code` saying the expected form
    when it is not one. Text with any character outside ASCII is refused before capitals are
    made: str.upper() turns some of them into ASCII letters (long s to S, sharp s to SS), which
    would save a code other than the one typed."""
    kind = clean_kind(kind)
    if not isinstance(text, str):
        raise ValidationError({"local_code": CODE_REQUIRED})
    if not text.isascii():
        raise ValidationError({"local_code": NOT_ASCII})
    text = text.strip().upper()
    if not text:
        raise ValidationError({"local_code": CODE_REQUIRED})
    parts = [part.strip() for part in text.split(SEPARATOR)]
    if kind in COMPOUND_KINDS:
        first, second = PARTS[kind]
        if len(parts) != 2 or not all(_part(part) for part in parts):
            raise ValidationError(
                {
                    "local_code": f"Write a {kind.label.lower()} as the {first}'s code, a slash "
                    f"and the {second}'s code, for example {EXAMPLES[kind]}. Codes use capital "
                    "letters, digits, hyphens and underscores."
                }
            )
    elif len(parts) != 1 or not _part(parts[0]):
        raise ValidationError(
            {
                "local_code": f"Write the {kind.label.lower()}'s code alone, for example "
                f"{EXAMPLES[kind]}. Codes use capital letters, digits, hyphens and underscores."
            }
        )
    value = SEPARATOR.join(parts)
    if len(value) > LOCAL_CODE_MAX:  # cannot happen with two parts of CODE_MAX; kept as a guard
        raise ValidationError({"local_code": "This local code is too long."})
    return value


@dataclass(frozen=True)
class LocalRecord:
    """One of the laboratory's records as a code map sees it. `local_code` is "" for a breed with
    no code."""

    kind: str
    local_code: str
    name: str
    is_active: bool
    url: str


def _species(species):
    return LocalRecord(
        LocalKind.SPECIES,
        species.code,
        species.common_name,
        species.is_active,
        reverse("animals:species-detail", args=[species.pk]),
    )


def _breed(breed):
    key = local_key(breed)
    return LocalRecord(
        LocalKind.BREED,
        key[1] if key else "",
        f"{breed.name} ({breed.species.common_name})",
        breed.is_active and breed.species.is_active,
        reverse("animals:species-detail", args=[breed.species_id]),
    )


def _specimen_type(record):
    return LocalRecord(
        LocalKind.SPECIMEN_TYPE,
        record.code,
        record.name,
        record.is_active,
        reverse("catalog:specimen-type-detail", args=[record.pk]),
    )


def _test(test):
    return LocalRecord(
        LocalKind.TEST,
        test.code,
        test.name,
        test.is_active,
        reverse("catalog:test-detail", args=[test.pk]),
    )


def _component(component):
    return LocalRecord(
        LocalKind.COMPONENT,
        local_key(component)[1],
        f"{component.name} ({component.test.name})",
        component.is_active and component.test.is_active,
        reverse("catalog:test-detail", args=[component.test_id]),
    )


def _unit(unit):
    return LocalRecord(
        LocalKind.UNIT,
        unit.code,
        unit.symbol,
        unit.is_active,
        reverse("catalog:unit-detail", args=[unit.pk]),
    )


def _choice_value(value):
    return LocalRecord(
        LocalKind.CHOICE_VALUE,
        local_key(value)[1],
        f"{value.label} ({value.choice_list.name})",
        value.is_active and value.choice_list.is_active,
        reverse("catalog:choice-list-detail", args=[value.choice_list_id]),
    )


# kind: (the selector of every record, how one reads as a LocalRecord)
SOURCES = {
    LocalKind.SPECIES: (animal_selectors.every_species, _species),
    LocalKind.BREED: (animal_selectors.every_breed, _breed),
    LocalKind.SPECIMEN_TYPE: (catalog_selectors.every_specimen_type, _specimen_type),
    LocalKind.TEST: (catalog_selectors.every_test, _test),
    LocalKind.COMPONENT: (catalog_selectors.every_component, _component),
    LocalKind.UNIT: (catalog_selectors.every_unit, _unit),
    LocalKind.CHOICE_VALUE: (catalog_selectors.every_choice_value, _choice_value),
}


def local_records(kind, *, include_retired=False):
    """The laboratory's records of `kind` (one of LISTED_KINDS), active ones only unless
    `include_retired`, in code order, as LocalRecords. Organisms have no list yet: []."""
    kind = LocalKind(kind)
    if kind not in SOURCES:
        return []
    every, read = SOURCES[kind]
    return [read(record) for record in every(include_retired=include_retired)]


def find_local(kind, code):
    """The LocalRecord of `kind` whose local code is `code`, active or retired, or None when the
    laboratory has no such record (yet). Reads only."""
    kind = LocalKind(kind)
    parts = code.split(SEPARATOR)
    if kind not in SOURCES or len(parts) != (2 if kind in COMPOUND_KINDS else 1):
        return None
    every, read = SOURCES[kind]
    queryset = every(include_retired=True)
    if kind == LocalKind.BREED:
        found = queryset.filter(species__code=parts[0], code=parts[1]).first()
    elif kind == LocalKind.COMPONENT:
        found = queryset.filter(test__code=parts[0], code=parts[1]).first()
    elif kind == LocalKind.CHOICE_VALUE:
        found = queryset.filter(choice_list__code=parts[0], code=parts[1]).first()
    else:
        found = queryset.filter(code=parts[0]).first()
    return read(found) if found is not None else None
