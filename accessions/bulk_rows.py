"""Read a small submission as UTF-8 text and resolve animal identities within its parties."""

import csv
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.core.exceptions import ValidationError

from animals.models import KEY_MAX, Animal, AnimalIdentifier
from animals.vocabulary import DAYS_PER_UNIT, AgeUnit, Sex, age_in_days, check_sex
from jobs.locks import share_lock

from .animal_records import identifier_key
from .selectors import offered_animals

MAX_BYTES = 128 * 1024
MAX_ROWS = 100
MAX_TESTS = 10
TOO_LARGE = "Use at most 128 KiB of UTF-8 text."
COLUMNS = {"identifier", "tube", "name", "sex", "age"}
HEADERS = (
    "Start with column names. Include identifier or tube, or both. "
    "You can also include name, sex and age. Use each column once."
)
SEXES = {text.casefold(): value for value, label in Sex.choices for text in (value, label)}


@dataclass
class AnimalRow:
    line: int
    reference: str = ""
    is_tube: bool = False
    name: str = ""
    sex: str = ""
    age: str = ""
    amount: Decimal | None = None
    unit: str = ""
    animal: Animal | None = None
    matches: list = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def key(self):
        return identifier_key(self.reference)

    @property
    def sex_label(self):
        return Sex(self.sex).label if self.sex else ""

    def new_animal(self, client_id, species):
        return {
            "client_id": client_id,
            "name": self.name,
            "species": species,
            "sex": self.sex or Sex.UNKNOWN,
            "estimated_age_value": self.amount,
            "estimated_age_unit": self.unit,
        }


def normalize(text):
    """The same bytes after a browser round trip, including a spreadsheet paste on Windows."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_BYTES:
        raise ValidationError({"rows": TOO_LARGE})
    if "\x00" in text:
        raise ValidationError({"rows": "Use UTF-8 text without null characters."})
    return text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def _cells(line, separator):
    # One animal per physical line. A damaged quote must not swallow subsequent animals.
    if len(line) > 1024:
        raise ValueError("Keep each row to 1,024 characters.")
    try:
        cells = next(csv.reader([line], delimiter=separator, strict=True))
    except csv.Error as exc:
        raise ValueError("Check the quotes and separators on this row.") from exc
    if any(not value.isprintable() for value in cells):
        raise ValueError("Remove control characters from this row.")
    return [value.strip() for value in cells]


def _read(row, values):
    identifier = values.get("identifier", "")
    tube = values.get("tube", "")
    row.reference = identifier or tube
    row.is_tube = bool(tube)
    if bool(identifier) == bool(tube):
        row.errors.append("Give either one animal identifier or one tube number.")
    elif len(row.reference) > 60 or not 1 <= len(row.key) <= KEY_MAX:
        row.errors.append("Use up to 60 characters with at least one letter or digit.")
    row.name = values.get("name", "")
    if len(row.name) > 80:
        row.errors.append("Shorten the name to 80 characters.")
    if sex := values.get("sex", ""):
        row.sex = SEXES.get(sex.casefold(), "")
        if not row.sex:
            row.errors.append("Use male, female, castrated male, spayed female or unknown.")
    row.age = values.get("age", "")
    if row.age:
        match = re.fullmatch(
            r"([0-9]{1,4}(?:\.[0-9]{1,2})?)\s+(day|week|month|year)s?", row.age.casefold()
        )
        if match:
            row.amount = Decimal(match[1])
            row.unit = AgeUnit(f"{match[2]}s")
        else:
            row.errors.append("Give the age with its unit, for example 3 months or 1.25 years.")


def _duplicates(groups, what):
    for rows in groups.values():
        if len(rows) > 1:
            first, second = rows[:2]
            for row in rows:
                other = second if row is first else first
                row.errors.append(f"This {what} also appears on line {other.line}.")


def parse(text):
    lines = normalize(text).split("\n")
    if len(lines) > MAX_ROWS + 1:
        raise ValidationError({"rows": f"Use at most {MAX_ROWS} animals at a time."})
    separator = "\t" if "\t" in lines[0] else ","
    try:
        columns = [value.casefold() for value in _cells(lines[0], separator)]
    except ValueError as exc:
        raise ValidationError({"rows": HEADERS}) from exc
    if (
        not set(columns) & {"identifier", "tube"}
        or set(columns) - COLUMNS
        or len(set(columns)) != len(columns)
    ):
        raise ValidationError({"rows": HEADERS})
    if len(lines) == 1:
        raise ValidationError({"rows": "Add an animal below the column names."})
    rows = []
    references = defaultdict(list)
    for line, text in enumerate(lines[1:], 2):
        row = AnimalRow(line)
        rows.append(row)
        try:
            cells = _cells(text, separator)
        except ValueError as exc:
            row.errors.append(str(exc))
            continue
        if len(cells) != len(columns):
            row.errors.append(f"Expected {len(columns)} fields. Keep separators for blank cells.")
            continue
        _read(row, dict(zip(columns, cells, strict=True)))
        if row.key:
            references[row.key].append(row)
    _duplicates(references, "reference")
    return rows


def _same_age(age, amount, unit):
    """Whether an age typed on a row agrees with the animal's age at collection: exactly, or as
    the whole units it has completed, as people give ages ("3 years" at 3 years and 2 months).
    The units are the average month and year the register uses (DAYS_PER_UNIT)."""
    if age is None:
        return False
    return age.days == age_in_days(amount, unit) or age.days // DAYS_PER_UNIT[unit] == amount


def _match(row, animal, species, collected_on):
    row.animal = animal
    if animal.species_id != species.pk:
        row.errors.append("The animal is registered under another species.")
    if animal.birth_date and animal.birth_date > collected_on:
        row.errors.append("The collection date is before this animal’s date of birth.")
    # A list typed or exported elsewhere may change the case of a name.
    if row.name and row.name.casefold() != animal.name.casefold():
        row.errors.append("The name differs from the animal record.")
    if row.sex and row.sex != animal.sex:
        row.errors.append("The sex differs from the animal record.")
    age = animal.age_at(collected_on)
    if row.amount is not None and not _same_age(age, row.amount, row.unit):
        row.errors.append("The age differs from the animal’s age at collection.")
    row.name = animal.name
    row.sex = animal.sex
    row.age = age.describe() if age else ""


def resolve(rows, clients, species, collected_on):
    """Call after holding the organizations' identifier locks. Match all active schemes and
    laboratory numbers together so the species or optional details can never break a tie."""
    keys = {row.key for row in rows if not row.is_tube and not row.errors}
    candidates = defaultdict(set)
    numbers = [f"AN-{key[2:]}" for key in keys if re.fullmatch("an[0-9]+", key)]
    active = offered_animals(clients)
    for animal in active.filter(number__in=numbers):
        candidates[identifier_key(animal.number)].add(animal.pk)
    identifiers = AnimalIdentifier.objects.filter(
        animal__in=active, value_key__in=keys, is_active=True
    ).order_by("pk")
    identifiers = list(identifiers)
    ids = {animal_id for group in candidates.values() for animal_id in group}
    ids.update(identifier.animal_id for identifier in identifiers)
    share_lock(Animal, ids)
    animals = active.in_bulk(ids)
    claims = defaultdict(list)
    for identifier in identifiers:
        if identifier.animal_id in animals:
            candidates[identifier.value_key].add(identifier.animal_id)
            claims[identifier.value_key].append((identifier.pk, identifier.revision))
    by_animal = defaultdict(list)
    for row in rows:
        if row.errors:
            continue
        if row.is_tube:
            try:
                check_sex(species, row.sex or Sex.UNKNOWN)
            except ValidationError as exc:
                row.errors.extend(exc.messages)
            continue
        matches = candidates[row.key] & animals.keys()
        if len(matches) > 1:
            row.errors.append("Several animals match. Use the laboratory animal number.")
        elif not matches:
            row.errors.append("No active animal matches in these organizations.")
        else:
            animal = animals[next(iter(matches))]
            by_animal[animal.pk].append(row)
            row.matches = claims[row.key]
            _match(row, animal, species, collected_on)
    _duplicates(by_animal, "animal")
