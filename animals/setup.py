"""What `setup_lab` adds for this app (accounts.setup.SETUP_APPS): the starter species."""

from .models import Species
from .starter import STARTER_SPECIES


def pending():
    """Whether setup has starter species to add: a starter whose code no species has and whose
    common name no active species has (one the laboratory keeps under its own code is not
    added again)."""
    codes = set(Species.objects.values_list("code", flat=True))
    names = {
        name.lower()
        for name in Species.objects.filter(is_active=True).values_list("common_name", flat=True)
    }
    return any(
        row["code"] not in codes and row["common_name"].lower() not in names
        for row in STARTER_SPECIES
    )


def run(*, actor, reason, result):
    """Add the missing starter species, attributed to `actor`, and say what was done in `result`
    (accounts.setup.SetupResult)."""
    from .services import load_starter_species

    created, skipped = load_starter_species(actor=actor, reason=reason, starters=STARTER_SPECIES)
    if created:
        names = ", ".join(species.common_name for species in created)
        result.did(f"Added {len(created)} starter species: {names}.")
    for name, why in skipped:
        result.warnings.append(f"Starter species {name} was not added: {why}.")
