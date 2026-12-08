"""Demonstration seed for species, breeds and animals (core.seeding). The starter species
setup_lab loads, and a few breeds for most of them, written through the audited services as the
demonstration's laboratory supervisor. Breeds are the laboratory's own list (the product ships
none); these show what one looks like, with one retired as a duplicate.

Animals are recorded by the demonstration's client services account under the organizations the
clients seed created in the same run: a practice's patients with their owners' names, a dairy's
cows known by their official ear tags, horses, a goat; ages given by date of birth or estimated;
one identifier written wrongly and replaced, one identifier two calves share (confirmed as two
animals) and one animal deactivated. Every name, number and identifier is invented.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User

from .models import Animal, Breed, Species
from .services import (
    DuplicateIdentifier,
    add_breed,
    add_identifier,
    create_animal,
    create_species,
    update_animal,
    update_breed,
    update_identifier,
)
from .starter import STARTER_SPECIES

# The staff account the seed acts as: a role that keeps species and breeds.
SEED_ACTOR = "demo_supervisor"
REASON = "Demonstration seed"

# Starter species code: breed names, in the order they are added.
DEMO_BREEDS = {
    "DOG": (
        "Labrador Retriever",
        "German Shepherd Dog",
        "Golden Retriever",
        "Beagle",
        "Lab",
        "Mixed breed",
    ),
    "CAT": ("Domestic Shorthair", "Domestic Longhair", "Maine Coon", "Siamese"),
    "HORSE": ("Quarter Horse", "Thoroughbred", "Arabian", "Standardbred"),
    "CATTLE": ("Holstein", "Jersey", "Angus", "Hereford"),
    "SHEEP": ("Suffolk", "Dorset", "Merino"),
    "GOAT": ("Boer", "Nubian", "LaMancha"),
    "PIG": ("Yorkshire", "Duroc", "Hampshire"),
    "ALPACA": ("Huacaya", "Suri"),
    "CHICKEN": ("Commercial broiler", "Commercial layer"),
}
# (species code, breed name, reason): breeds the seed retires after adding them.
RETIRED_BREEDS = (("DOG", "Lab", "Demonstration seed: duplicate of Labrador Retriever"),)


def seed_setup(ctx):
    """Create the starter species and their demonstration breeds once, when no species exists."""
    if Species.objects.exists():
        return
    actor = User.objects.get(username=SEED_ACTOR)
    created = {}
    for row in STARTER_SPECIES:
        created[row["code"]] = create_species(actor=actor, reason=REASON, **row)
    breeds = {}
    for code, names in DEMO_BREEDS.items():
        for name in names:
            breeds[code, name] = add_breed(actor=actor, species_id=created[code].pk, name=name)
    for code, name, reason in RETIRED_BREEDS:
        breed = breeds[code, name]
        update_breed(
            actor=actor,
            breed_id=breed.pk,
            expected_revision=breed.revision,
            reason=reason,
            is_active=False,
        )
    ctx.created["animals"] = created


ANIMAL_SEED_ACTOR = "demo_client_services"
D = datetime.date

# (client account code, details, identifiers as (scheme, value)). Species and breed by code and
# name; ages are invented: a date of birth, or an estimate with the day it was given.
DEMO_ANIMALS = (
    (
        "EXCAH",
        {
            "name": "Biscuit",
            "species": "DOG",
            "breed": "Beagle",
            "sex": "female_spayed",
            "birth_date": D(2019, 3, 14),
            "markings": "Tricolour, white blaze",
            "owner_name": "Sam Example",
        },
        (("microchip", "985 112 004 271 336"),),
    ),
    (
        "EXCAH",
        {
            "name": "Pepper",
            "species": "CAT",
            "breed": "Domestic Shorthair",
            "sex": "male_castrated",
            "estimated_age_value": Decimal("4"),
            "estimated_age_unit": "years",
            "estimated_age_given_on": D(2026, 6, 2),
            "markings": "Grey tabby",
            "owner_name": "Robin Sample",
        },
        (("microchip", "900 164 000 128 457"), ("client_own", "P-20417")),
    ),
    (
        "EXCAH",
        {
            "name": "Juniper",
            "species": "DOG",
            "breed_text": "Labrador cross",
            "sex": "female",
            "estimated_age_value": Decimal("8"),
            "estimated_age_unit": "months",
            "estimated_age_given_on": D(2026, 10, 20),
            "markings": "Black, white chest patch",
            "owner_name": "Alex Placeholder",
        },
        (),
    ),
    (
        "EXVVG",
        {
            "name": "Comet",
            "species": "HORSE",
            "breed": "Quarter Horse",
            "sex": "male_castrated",
            "birth_date": D(2014, 5, 1),
            "markings": "Sorrel, star and snip",
            "owner_name": "Jordan Example",
        },
        (("microchip", "985 141 002 337 811"), ("registration", "QH 5521873")),
    ),
    (
        "EXMAC",
        {
            "name": "Clover",
            "species": "GOAT",
            "breed": "Nubian",
            "sex": "female",
            "birth_date": D(2023, 2, 27),
            "markings": "Brown with white ears",
            "owner_name": "Casey Sample",
        },
        (("nues_tag", "23 EXQ 0412"), ("tattoo", "EXQ 12")),
    ),
    (
        "EXDAIRY",
        {
            "name": "",
            "species": "CATTLE",
            "breed": "Holstein",
            "sex": "female",
            "birth_date": D(2022, 9, 9),
        },
        (("ain", "840 003 123 456 701"), ("ear_tag", "Barn 117")),
    ),
    (
        "EXDAIRY",
        {
            "name": "Daisy",
            "species": "CATTLE",
            "breed": "Jersey",
            "sex": "female",
            "birth_date": D(2021, 4, 18),
        },
        (("ain", "840003123456702"),),
    ),
    (
        "EXDAIRY",
        {
            "name": "",
            "species": "CATTLE",
            "breed": "Holstein",
            "sex": "female",
            "estimated_age_value": Decimal("6"),
            "estimated_age_unit": "weeks",
            "estimated_age_given_on": D(2026, 11, 2),
        },
        (("ear_tag", "Calf 42"),),
    ),
    (
        "EXOWNER",
        {
            "name": "Maple",
            "species": "HORSE",
            "breed": "Arabian",
            "sex": "female",
            "birth_date": D(2016, 6, 30),
            "markings": "Grey, dappled",
        },
        (("microchip", "985 141 002 990 124"),),
    ),
)
# A second calf tagged Calf 42 by mistake at the farm: the same identifier, confirmed as a
# different animal.
DUPLICATE_CALF = (
    "EXDAIRY",
    {
        "name": "",
        "species": "CATTLE",
        "breed": "Holstein",
        "sex": "male",
        "estimated_age_value": Decimal("5"),
        "estimated_age_unit": "weeks",
        "estimated_age_given_on": D(2026, 11, 2),
    },
    (("ear_tag", "Calf 42"),),
)


def _details(details):
    """Seed details with the species and breed as the laboratory keeps them, or None when it
    keeps no species of that code. A laboratory set up by setup_lab has the starter species and
    no breeds: a breed it does not keep is recorded as written."""
    details = dict(details)
    species = Species.objects.filter(code=details.pop("species")).first()
    if species is None:
        return None
    breed = details.pop("breed", None)
    if breed:
        kept = Breed.objects.filter(species=species, name=breed, is_active=True).first()
        if kept is not None:
            details["breed"] = kept
        else:
            details["breed_text"] = breed
    return {**details, "species": species}


def _kept(step):
    """Run one seed step in its own savepoint: the step's result, or None when the laboratory's
    configuration refuses it (any validation error: a retired species, a sex value the species
    does not use, ...), which leaves nothing of it behind."""
    try:
        with transaction.atomic():
            return step()
    except ValidationError:
        return None


def _record(actor, clients, row, **extra):
    """Record one demonstration animal, or None when the laboratory does not keep its species or
    its configuration refuses it."""
    code, details, identifiers = row
    details = _details(details)
    if details is None:
        return None
    arguments = dict(
        actor=actor,
        client_id=clients[code].pk,
        identifiers=identifiers,
        **{"reason": REASON, **extra},
        **details,
    )

    def create():
        try:
            return create_animal(**arguments)
        except DuplicateIdentifier as duplicate:
            # The farm's own mix-up: the seed confirms the notice the service issued it.
            if not extra.get("duplicate_expected"):
                raise
            return create_animal(
                **arguments, confirm_duplicates=True, confirmation=duplicate.confirmation
            )

    arguments.pop("duplicate_expected", None)
    return _kept(create)


def seed_records(ctx):
    """Record the demonstration animals once, under the organizations the clients seed created
    in this run (none when the database held organizations before the seed). Never changes the
    laboratory's species or breeds: an example animal its configuration refuses is left out, and
    the seed says how many were."""
    clients = ctx.created.get("clients") or {}
    if not clients or Animal.objects.exists():
        return
    actor = User.objects.get(username=ANIMAL_SEED_ACTOR)
    animals = {}
    skipped = 0
    for row in DEMO_ANIMALS:
        animal = _record(actor, clients, row)
        if animal is None:
            skipped += 1
        else:
            animals[row[1]["name"] or row[2][0][1]] = animal
    calf = _record(
        actor,
        clients,
        DUPLICATE_CALF,
        duplicate_expected=True,
        reason="Demonstration seed: a second calf tagged Calf 42 at the farm",
    )
    skipped += calf is None
    # A second entry of Biscuit's microchip, typed with two digits swapped: deactivated.
    if "Biscuit" in animals:

        def mistyped():
            wrong = add_identifier(
                actor=actor,
                animal_id=animals["Biscuit"].pk,
                scheme="microchip",
                value="985 112 004 217 336",
            )
            return update_identifier(
                actor=actor,
                identifier_id=wrong.pk,
                expected_revision=wrong.revision,
                reason="Demonstration seed: two digits swapped; the chip reads 985 112 004 271 336",
                is_active=False,
            )

        _kept(mistyped)
    # Daisy left the herd.
    if "Daisy" in animals:
        daisy = animals["Daisy"]
        _kept(
            lambda: update_animal(
                actor=actor,
                animal_id=daisy.pk,
                expected_revision=daisy.revision,
                reason="Demonstration seed: sold",
                is_active=False,
            )
        )
    if skipped and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {skipped} example animal{'s' if skipped != 1 else ''} the laboratory's "
            "species, breeds or sex values do not allow."
        )
