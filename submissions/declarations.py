"""Check signed choices against today's offering and freeze the declaration as plain data."""

import datetime
import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_noop

from accessions.days import laboratory_today
from accessions.specimen_models import MAX_CONTAINERS
from animals.models import AnimalIdentifier, IdentifierScheme

from .choices import selected

# Even a full receipt fits accounts.kept's 200 visible fields.
MAX_ANIMALS = 12
MAX_SPECIMENS = 22
MAX_CHOICES = 25


@dataclass(frozen=True)
class SpecimenLine:
    key: str
    specimen_type: str
    containers: int
    requested: tuple[str, ...]
    coolant: str = ""
    problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class AnimalLine:
    key: str
    name: str
    species: str
    specimens: tuple[SpecimenLine, ...]
    scheme: str = ""
    identifier: str = ""
    match: str = ""


@dataclass(frozen=True)
class Declaration:
    reference: str
    site: str
    collected_on: datetime.date
    animals: tuple[AnimalLine, ...]


def clean_text(value, length):
    if not isinstance(value, str) or len(value.strip()) > length or "\0" in value:
        raise ValidationError(
            gettext_noop("Use text of up to %(length)s characters."), params={"length": length}
        )
    return value.strip()


def check_rows(data, *, receiving):
    """Reject malformed inputs before deriving IDs or taking catalog locks."""
    if not isinstance(data, Declaration) or type(data.collected_on) is not datetime.date:
        raise ValidationError(gettext_noop("Give a collection date."))
    if data.collected_on > laboratory_today():
        raise ValidationError({"collected_on": gettext_noop("This day has not come yet.")})
    clean_text(data.reference, 60)
    if not isinstance(data.site, str):
        raise ValidationError(gettext_noop("Choose an available site."))
    seen = set()

    def claim(key, prefix):
        if (
            not isinstance(key, str)
            or not re.fullmatch(prefix + r"[1-9][0-9]{0,8}", key)
            or key in seen
        ):
            raise ValidationError(
                gettext_noop("Check the rows. Each needs its own place on the request.")
            )
        seen.add(key)

    if not isinstance(data.animals, tuple) or not 1 <= len(data.animals) <= MAX_ANIMALS:
        raise ValidationError(
            gettext_noop("Give between one and %(count)s animals."), params={"count": MAX_ANIMALS}
        )
    total = 0
    for animal in data.animals:
        if (
            not isinstance(animal, AnimalLine)
            or not isinstance(animal.specimens, tuple)
            or not animal.specimens
        ):
            raise ValidationError(gettext_noop("Give each animal at least one specimen."))
        claim(animal.key, "a")
        if not isinstance(animal.match, str) or (animal.match and not receiving):
            raise ValidationError(gettext_noop("Only staff can match animals at receipt."))
        name = clean_text(animal.name, 80)
        identifier = clean_text(animal.identifier, 60)
        if not name and not identifier:
            raise ValidationError(
                {f"{animal.key}_name": gettext_noop("Give a name or an identifier.")}
            )
        if animal.scheme or identifier:
            if animal.scheme not in IdentifierScheme.values or not identifier:
                raise ValidationError(
                    {
                        f"{animal.key}_identifier": gettext_noop(
                            "Give both a scheme and an identifier."
                        )
                    }
                )
            try:
                AnimalIdentifier(scheme=animal.scheme, value=identifier).clean()
            except ValidationError as exc:
                raise ValidationError({f"{animal.key}_identifier": exc.messages}) from exc
        total += len(animal.specimens)
        if total > MAX_SPECIMENS:
            raise ValidationError(
                gettext_noop("Give up to %(count)s specimens on one request."),
                params={"count": MAX_SPECIMENS},
            )
        for item in animal.specimens:
            if not isinstance(item, SpecimenLine):
                raise ValidationError(gettext_noop("Give the specimen details."))
            claim(item.key, "s")
            if type(item.containers) is not int or not 1 <= item.containers <= MAX_CONTAINERS:
                raise ValidationError(
                    gettext_noop("Give between one and %(count)s containers."),
                    params={"count": MAX_CONTAINERS},
                )
            if (
                not isinstance(item.requested, tuple)
                or not 1 <= len(item.requested) <= MAX_CHOICES
                or not all(isinstance(value, str) for value in item.requested)
            ):
                raise ValidationError(
                    {
                        f"{item.key}_requested": ValidationError(
                            gettext_noop("Choose one to %(count)s tests or panels."),
                            params={"count": MAX_CHOICES},
                        )
                    }
                )
            if not receiving and (item.coolant or item.problems):
                raise ValidationError(gettext_noop("Only staff can record condition on arrival."))


def _specimen(choices, species, item):
    kind = selected(choices.types, item.specimen_type)
    offer = choices.offer(species, item.specimen_type)
    requested = []
    seen = set()
    for value in item.requested:
        row = selected(offer, value)
        members = {part["id"] for part in row.get("members", [row])}
        if members & seen:
            raise ValidationError(
                {
                    f"{item.key}_requested": gettext_noop(
                        "Choose each test only once, including tests in panels."
                    )
                }
            )
        seen.update(members)
        requested.append(row)
    result = {
        "key": item.key,
        "type": kind,
        "containers": item.containers,
        "requested": sorted(requested, key=lambda row: (row["kind"], row["id"])),
    }
    if choices.receiving:
        result.update(coolant=item.coolant, problems=list(item.problems))
    return result


def freeze(choices, data):
    """Build from the database under the selected records' locks, never posted wording."""
    animals = []
    known = set()
    for line in data.animals:
        species = selected(choices.species, line.species)
        row = {
            "key": line.key,
            "name": line.name.strip(),
            "species": species,
            "scheme": line.scheme,
            "scheme_label": IdentifierScheme(line.scheme).label if line.scheme else "",
            "identifier": line.identifier.strip(),
            "specimens": [_specimen(choices, line.species, s) for s in line.specimens],
        }
        if line.match:
            match = selected(choices.matches(line.species, chosen=line.match), line.match)
            if match["id"] in known:
                raise ValidationError({f"{line.key}_match": "This animal was already chosen."})
            known.add(match["id"])
            row["match"] = match
        animals.append(row)
    return {
        "site": selected(choices.sites, data.site) if data.site else None,
        "reference": data.reference.strip(),
        "collected_on": data.collected_on.isoformat(),
        "animals": animals,
    }
