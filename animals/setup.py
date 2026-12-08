"""What `setup_lab` adds for this app (accounts.setup.SETUP_APPS): the starter species.

Run by the deployment's operator, who has shell access: nothing here checks a role, and no page
calls it. Every species it adds is attributed to the administrator setup names and audited.
"""

from django.core.exceptions import ValidationError

from core.audit import record_event, snapshot

from .models import Species
from .services import new_species
from .starter import STARTER_SPECIES


def _kept_names():
    """Common names the laboratory keeps, active or retired, ignoring capitals: a starter of one of
    these names is not added, so one the laboratory keeps under its own code, or retired, does
    not come back."""
    return {name.lower() for name in Species.objects.values_list("common_name", flat=True)}


def pending():
    """Whether setup has starter species to add: a starter whose code no species has and whose
    common name no species has."""
    codes = set(Species.objects.values_list("code", flat=True))
    names = _kept_names()
    return any(
        row["code"] not in codes and row["common_name"].lower() not in names
        for row in STARTER_SPECIES
    )


def load_starter_species(*, actor, reason, starters=None):
    """Create each species in `starters` whose code and common name no species has yet,
    attributed to `actor` with `reason`, inside the caller's transaction. One another change took
    meanwhile is skipped. Returns (created species, skipped (common name, why) pairs). Never
    changes a species that exists: one the laboratory retired or renamed stays as it is."""
    starters = STARTER_SPECIES if starters is None else starters
    created, skipped = [], []
    codes = set(Species.objects.values_list("code", flat=True))
    names = _kept_names()
    for row in starters:
        if row["code"] in codes or row["common_name"].lower() in names:
            continue
        try:
            species = new_species(**row)
        except ValidationError as exc:
            skipped.append((row["common_name"], " ".join(exc.messages)))
            continue
        record_event(
            actor=actor,
            action="species.created",
            obj=species,
            after=snapshot(species),
            reason=reason,
        )
        created.append(species)
    return created, skipped


def run(*, actor, reason, result):
    """Add the missing starter species, attributed to `actor`, and say what was done in `result`
    (accounts.setup.SetupResult)."""
    created, skipped = load_starter_species(actor=actor, reason=reason)
    if created:
        names = ", ".join(species.common_name for species in created)
        result.did(f"Added {len(created)} starter species: {names}.")
    for name, why in skipped:
        result.warnings.append(f"Starter species {name} was not added: {why}.")
