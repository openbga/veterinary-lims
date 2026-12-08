"""Demonstration seed for species and breeds (core.seeding). The starter species setup_lab loads,
and a few breeds for most of them, written through the audited services as the demonstration's
laboratory supervisor. Breeds are the laboratory's own list (the product ships none); these show
what one looks like, with one retired as a duplicate.
"""

from accounts.models import User

from .models import Species
from .services import add_breed, create_species, update_breed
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


def seed_records(ctx):
    """Nothing yet: animals arrive with their own item."""
