"""Changes to the laboratory's species and breeds. Each change holds the acting account, checks its
role on that reading, locks the record, rechecks its revision and records an attributed audit
event in the same transaction.

Lock order: the acting account (accounts.acting.hold_actor), then the species, then its breed. A
breed's change holds its species FOR SHARE, so retiring the species waits for it, and a breed
added or reactivated while the species is being retired waits and then reads it retired.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.acting import hold_actor
from core.audit import record_event, snapshot
from core.constraints import save_unique
from jobs.locks import share_lock

from .models import Breed, Species
from .permissions import require_species_keeper

SPECIES_FIELDS = ("common_name", "scientific_name", "group", "neutered_sex_values", "is_active")
BREED_FIELDS = ("name", "code", "is_active")
SPECIES_CHANGED = "This species changed. Reload and review the current record."
BREED_CHANGED = "This breed changed. Reload and review the current record."
NO_CHANGE = "Change at least one detail before saving."
SPECIES_RETIRED = "This species is retired. Reactivate it before adding or reactivating its breeds."
CODE_FIXED = "A code never changes once saved."


def normalise_code(value):
    """A code as it is stored: surrounding spaces removed, letters as capitals."""
    return (value or "").strip().upper()


def _reason(reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _strip(obj, names):
    for name in names:
        setattr(obj, name, (getattr(obj, name) or "").strip())


def _held_keeper(actor):
    """The acting account held until the transaction ends, and its role checked again on that
    reading: a role taken away while the change waited for it refuses the change."""
    require_species_keeper(actor)  # who asks, before anything is locked
    current = hold_actor(actor)
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require_species_keeper(current)
    return current


def new_species(*, code, common_name, scientific_name="", group, neutered_sex_values=True):
    """Save a new species from these values as typed (code in capitals, names stripped), after
    the model's checks. No role check and no audit event: the caller does both."""
    species = Species(
        code=normalise_code(code),
        common_name=common_name,
        scientific_name=scientific_name,
        group=group,
        neutered_sex_values=neutered_sex_values,
    )
    _strip(species, ("common_name", "scientific_name"))
    species.full_clean()
    save_unique(species)
    return species


@transaction.atomic
def create_species(
    *, actor, code, common_name, scientific_name="", group, neutered_sex_values=True, reason=""
):
    actor = _held_keeper(actor)
    species = new_species(
        code=code,
        common_name=common_name,
        scientific_name=scientific_name,
        group=group,
        neutered_sex_values=neutered_sex_values,
    )
    record_event(
        actor=actor,
        action="species.created",
        obj=species,
        after=snapshot(species),
        reason=(reason or "").strip(),
    )
    return species


@transaction.atomic
def update_species(*, actor, species_id, expected_revision, reason, **data):
    """Change a species' names, group, sex values or status. Its code never changes."""
    require_species_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    actor = _held_keeper(actor)
    species = Species.objects.select_for_update().get(pk=species_id)
    if species.revision != expected_revision:
        raise ValidationError(SPECIES_CHANGED)
    if "code" in data and normalise_code(data["code"]) != species.code:
        raise ValidationError({"code": CODE_FIXED})
    before = snapshot(species)
    for name in SPECIES_FIELDS:
        if name in data:
            setattr(species, name, data[name])
    _strip(species, ("common_name", "scientific_name"))
    species.full_clean()
    if snapshot(species) == before:
        raise ValidationError(NO_CHANGE)
    species.revision += 1
    save_unique(species)
    record_event(
        actor=actor,
        action="species.updated",
        obj=species,
        before=before,
        after=snapshot(species),
        reason=reason,
    )
    return species


def _held_species(species_id):
    """The species held FOR SHARE until the transaction ends, read under that lock: a change to
    it (retiring it, say) waits for this transaction, and one committed before is read."""
    share_lock(Species, [species_id])
    return Species.objects.get(pk=species_id)


@transaction.atomic
def add_breed(*, actor, species_id, name, code=""):
    actor = _held_keeper(actor)
    species = _held_species(species_id)
    if not species.is_active:
        raise ValidationError(SPECIES_RETIRED)
    breed = Breed(species=species, name=(name or "").strip(), code=normalise_code(code))
    breed.full_clean()
    save_unique(breed)
    record_event(actor=actor, action="breed.created", obj=breed, after=snapshot(breed))
    return breed


@transaction.atomic
def update_breed(*, actor, breed_id, expected_revision, reason, **data):
    """Change a breed's name or status, or give it a code when it has none. Its species never
    changes, and neither does a code once given."""
    require_species_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    actor = _held_keeper(actor)
    # The breed's species never changes (the database refuses it), so this reading names the
    # species to hold before the breed's own lock.
    species_id = Breed.objects.filter(pk=breed_id).values_list("species_id", flat=True).get()
    species = _held_species(species_id)
    breed = Breed.objects.select_for_update().get(pk=breed_id)
    if breed.revision != expected_revision:
        raise ValidationError(BREED_CHANGED)
    before = snapshot(breed)
    if "code" in data:
        code = normalise_code(data["code"])
        if breed.code and code != breed.code:
            raise ValidationError({"code": CODE_FIXED})
        data = {**data, "code": code}
    for name in BREED_FIELDS:
        if name in data:
            setattr(breed, name, data[name])
    _strip(breed, ("name",))
    breed.full_clean()
    if snapshot(breed) == before:
        raise ValidationError(NO_CHANGE)
    if breed.is_active and not before["is_active"] and not species.is_active:
        raise ValidationError(SPECIES_RETIRED)
    breed.revision += 1
    save_unique(breed)
    record_event(
        actor=actor,
        action="breed.updated",
        obj=breed,
        before=before,
        after=snapshot(breed),
        reason=reason,
    )
    return breed
