"""Changes to the laboratory's species and breeds, and to animals and their identifiers. Each
change holds the acting account, checks its role on that reading, locks the record, rechecks its
revision and records an attributed audit event in the same transaction.

Species and breeds. Lock order: the acting account (accounts.acting.hold_actor), then the
species, then its breed. A breed's change holds its species FOR SHARE, so retiring the species
waits for it, and a breed added or reactivated while the species is being retired waits and then
reads it retired.

Animals. Lock order: the acting account; the organization's identifier lock (hold_identifiers);
the organization FOR SHARE; the species and breed FOR SHARE; the animal; its identifier; and last
the number counter (core.numbering). A caller that creates animals inside its own change (an
accession) holds the actor and then hold_identifiers before its own row locks.

Every change that can change who holds an identifier takes the organization's identifier lock
before it reads anything (apart from the organization's id, which never changes), so the holders
of every identifier it saves are read under that one lock, as one consistent state:

- create_animal: creating an animal, with or without identifiers;
- add_identifier: adding an identifier;
- update_identifier: deactivating or reactivating an identifier;
- update_animal: deactivating or reactivating an animal (whenever the change names its status).
"""

from decimal import Decimal, InvalidOperation

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from accounts.acting import INT4, hold_actor
from core.audit import record_event, snapshot
from core.constraints import save_unique
from core.numbering import next_number
from jobs.locks import share_lock

from .models import (
    PRACTICE_TYPES,
    Animal,
    AnimalIdentifier,
    AnimalNumberCounter,
    Breed,
    Species,
)
from .permissions import require_animal_keeper, require_species_keeper
from .selectors import identifier_holders, identifier_key
from .vocabulary import check_sex

SPECIES_FIELDS = ("common_name", "scientific_name", "group", "neutered_sex_values", "is_active")
BREED_FIELDS = ("name", "code", "is_active")
# What the forms of a species and a breed may be refused for; they word them in the person's
# language (clients.forms.WordedRefusals).
SPECIES_CHANGED = gettext_noop("This species changed. Reload and review the current record.")
BREED_CHANGED = gettext_noop("This breed changed. Reload and review the current record.")
NO_CHANGE = gettext_noop("Change at least one detail before saving.")
SPECIES_RETIRED = gettext_noop(
    "This species is retired. Reactivate it before adding or reactivating its breeds."
)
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


def new_species(
    *, code, common_name, scientific_name="", group, neutered_sex_values=True, is_active=True
):
    """Save a new species from these values as typed (code in capitals, names stripped), after
    the model's checks. No role check and no audit event: the caller does both."""
    species = Species(
        code=normalise_code(code),
        common_name=common_name,
        scientific_name=scientific_name,
        group=group,
        neutered_sex_values=neutered_sex_values,
        is_active=is_active,
    )
    _strip(species, ("common_name", "scientific_name"))
    species.full_clean()
    save_unique(species)
    return species


@transaction.atomic
def create_species(
    *,
    actor,
    code,
    common_name,
    scientific_name="",
    group,
    neutered_sex_values=True,
    is_active=True,
    reason="",
):
    actor = _held_keeper(actor)
    species = new_species(
        code=code,
        common_name=common_name,
        scientific_name=scientific_name,
        group=group,
        neutered_sex_values=neutered_sex_values,
        is_active=is_active,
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
def add_breed(*, actor, species_id, name, code="", is_active=True, reason=""):
    actor = _held_keeper(actor)
    species = _held_species(species_id)
    if not species.is_active and is_active is not False:
        raise ValidationError(SPECIES_RETIRED)
    breed = Breed(
        species=species, name=(name or "").strip(), code=normalise_code(code), is_active=is_active
    )
    breed.full_clean()
    save_unique(breed)
    record_event(
        actor=actor, action="breed.created", obj=breed, after=snapshot(breed), reason=reason
    )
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


# --- Animals and their identifiers -------------------------------------------------------------

ANIMAL_FIELDS = (
    "name",
    "species",
    "breed",
    "breed_text",
    "sex",
    "birth_date",
    "estimated_age_value",
    "estimated_age_unit",
    "estimated_age_given_on",
    "markings",
    "owner_name",
    "is_active",
)
ANIMAL_TEXT = ("name", "breed_text", "markings", "owner_name", "estimated_age_unit")
# What the forms of an animal and its identifiers may be refused for; they word them in the person's
# language (clients.forms.WordedRefusals).
ANIMAL_CHANGED = gettext_noop("This animal changed. Reload and review the current record.")
IDENTIFIER_CHANGED = gettext_noop("This identifier changed. Reload and review the current record.")
CLIENT_INACTIVE = gettext_noop(
    "This client organization is inactive. Reactivate it before recording animals."
)
ANIMAL_INACTIVE = gettext_noop(
    "This animal is inactive. Reactivate it before adding or reactivating identifiers."
)
OWNER_NOT_PRACTICE = gettext_noop(
    "Record an owner's name only for a practice's patient. This organization is its animals' owner."
)
SPECIES_NOT_OFFERED = gettext_noop("Choose an active species.")
BREED_NOT_OFFERED = gettext_noop("Choose an active breed of the animal's species.")
IN_FUTURE = gettext_noop("This day has not come yet.")
TWICE = "The same identifier is given twice."
NEW_IS_ACTIVE = "A new animal is recorded active."

# The advisory lock of one organization's identifiers (PostgreSQL's two-key form; the first key
# is this lock's own, beside accounts.acting.ACCESS_GATE and clients.services.DIRECTORY_LOCK): the
# second key is the organization's id.
IDENTIFIERS_LOCK = 19556


class DuplicateIdentifier(ValidationError):
    """An identifier another active animal of the same organization holds: saved only when the
    person confirms what was shown. `holders` maps each such identifier, as (scheme, value), to
    those animals; `confirmation` is the signed token of what the notice shows (confirmation_for),
    which a confirmed save sends back."""

    def __init__(self, holders, confirmation=""):
        self.holders = holders
        self.confirmation = confirmation
        numbers = sorted({animal.number for animals in holders.values() for animal in animals})
        super().__init__(
            f"Another active animal of this organization holds this identifier "
            f"({', '.join(numbers)}). Check it is a different animal, then confirm to save."
        )


# The salt of the duplicate-identifier confirmation tokens, so no other signed value of the
# application can stand for one.
CONFIRMATION_SALT = "animals.duplicate-identifier-confirmation"
NOT_A_FLAG = "Give true or false."


def _facts(actor, client_id, animal, holders):
    """What a duplicate notice shows, as a confirmation token signs it: who sees it, for which
    organization and animal, and each identifier's scheme and matching key with the sorted ids of
    the animals holding it."""
    return {
        "actor": actor.pk,
        "organization": client_id,
        "animal": animal.pk if animal is not None and animal.pk else "new",
        "identifiers": sorted(
            [scheme, identifier_key(value), sorted(holder.pk for holder in found)]
            for (scheme, value), found in holders.items()
        ),
    }


def read_confirmation(token):
    """The facts a confirmation token signs, or None when it is not one this application issued
    (forged, altered or empty)."""
    try:
        return signing.loads(token or "", salt=CONFIRMATION_SALT)
    except signing.BadSignature:
        return None


def _flag(name, value):
    """A service's yes-or-no input as a real bool: anything else is refused, so a truthy value
    never takes a path a checkbox's True would have checked."""
    if not isinstance(value, bool):
        raise ValidationError({name: NOT_A_FLAG})
    return value


def hold_identifiers(client_id):
    """Take organization `client_id`'s identifier lock until the transaction ends: whatever saves
    or reactivates an identifier of its animals checks for duplicates under it, so two changes
    cannot each miss the other's identifier. Taken right after the acting account, before any row
    lock. Taking it again in the same transaction does not wait."""
    if not connection.in_atomic_block:
        raise RuntimeError("The identifier lock is held for a transaction; open one first.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [IDENTIFIERS_LOCK, client_id % INT4])


def _held_animal_keeper(actor):
    """The acting account held until the transaction ends, and its role checked again on that
    reading."""
    require_animal_keeper(actor)  # who asks, before anything is locked
    current = hold_actor(actor)
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require_animal_keeper(current)
    return current


def _audited(animal):
    """What the history keeps of an animal: its fields and number, without the owner's name,
    which is a person's and stays out of audit payloads."""
    state = snapshot(animal)
    state.pop("owner_name", None)
    state["number"] = animal.number
    return state


def format_number(value):
    """An animal number as printed: AN- and at least six digits."""
    return f"AN-{value:06d}"


def _check_choices(animal, *, species_id=None, breed_id=None):
    """Refuse a species or breed not offered for a new choice: retired, or (a breed) of another
    species. `species_id` and `breed_id` are the stored ones, kept even when retired since. Both
    are held FOR SHARE first, so retiring them waits for this change, and read under that lock."""
    share_lock(Species, [animal.species_id])
    share_lock(Breed, [animal.breed_id])
    species = Species.objects.filter(pk=animal.species_id).first()
    if species is None or (not species.is_active and species.pk != species_id):
        raise ValidationError({"species": SPECIES_NOT_OFFERED})
    animal.species = species
    if animal.breed_id is not None:
        breed = Breed.objects.filter(pk=animal.breed_id).first()
        offered = breed is not None and breed.species_id == species.pk
        if offered and breed.pk != breed_id:
            offered = breed.is_active and species.is_active
        if not offered:
            raise ValidationError({"breed": BREED_NOT_OFFERED})
        animal.breed = breed


AGE_NOT_A_NUMBER = gettext_noop("Give the estimated age as a number.")
AGE_TOO_LARGE = gettext_noop("Give an estimated age from 0 to %(largest)s.")
AGE_FIELD = Animal._meta.get_field("estimated_age_value")


def normal_age(value):
    """An estimated age as it is validated, compared, stored and audited: a Decimal with the
    column's two places, so 2, 2.0 and 2.00 are one value and -0 is 0. A value that is not a
    finite number, or too large for the column, is an ordinary validation error; a value with
    more places than the column keeps them, for the model's own check to refuse."""
    if value is None or value == "":
        return None
    try:
        value = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation, ValueError, TypeError:
        raise ValidationError({"estimated_age_value": AGE_NOT_A_NUMBER}) from None
    if not value.is_finite():
        raise ValidationError({"estimated_age_value": AGE_NOT_A_NUMBER})
    if value.is_zero():
        value = Decimal(0)  # -0 is 0
    digits = AGE_FIELD.max_digits - AGE_FIELD.decimal_places
    if value.adjusted() >= digits:
        largest = Decimal(10) ** digits - Decimal(1).scaleb(-AGE_FIELD.decimal_places)
        raise ValidationError(
            {"estimated_age_value": ValidationError(AGE_TOO_LARGE, params={"largest": largest})}
        )
    exponent = value.as_tuple().exponent
    if exponent < -AGE_FIELD.decimal_places:
        return value  # more places than the column keeps: the model's check refuses it
    return value.quantize(Decimal(1).scaleb(-AGE_FIELD.decimal_places))


def _values(animal):
    """An animal's details as values, for telling whether a change changes anything: an estimated
    age of 2 and of 2.00 is one value."""
    return {
        name: getattr(animal, f"{name}_id" if name in ("species", "breed") else name)
        for name in ANIMAL_FIELDS
    }


def _check_animal(animal, *, client, stored=None):
    """Check the details of `animal` (new, or changed from `stored`, its snapshot), after
    stripping what people typed. Raises ValidationError with every problem found."""
    for name in ANIMAL_TEXT:
        setattr(animal, name, (getattr(animal, name) or "").strip())
    animal.estimated_age_value = normal_age(animal.estimated_age_value)
    stored = stored or {}
    _check_choices(animal, species_id=stored.get("species"), breed_id=stored.get("breed"))
    errors = {}
    today = timezone.localdate()
    for name in ("birth_date", "estimated_age_given_on"):
        if getattr(animal, name) is not None and getattr(animal, name) > today:
            errors[name] = IN_FUTURE
    if animal.owner_name and animal.owner_name != stored.get("owner_name", ""):
        if client.organization_type not in PRACTICE_TYPES:
            errors["owner_name"] = OWNER_NOT_PRACTICE
    try:
        check_sex(animal.species, animal.sex)
    except ValidationError as exc:
        errors.update(exc.error_dict)
    try:
        animal.full_clean(exclude=["number", "client", "species", "breed", *errors])
    except ValidationError as exc:
        for name, found in exc.error_dict.items():
            errors.setdefault(name, found)
    if errors:
        raise ValidationError(errors)


def _identifier(animal, scheme, value):
    """A new active identifier of `animal`, checked (its format), not saved."""
    identifier = AnimalIdentifier(animal=animal, scheme=scheme, value=(value or "").strip())
    identifier.full_clean(exclude=["animal"], validate_constraints=False)
    return identifier


def _check_duplicates(actor, client_id, identifiers, *, animal=None, confirm=False, token=""):
    """The other active animals of the organization holding each of `identifiers`, by (scheme,
    value). When there are any, the save goes on only if the person confirmed (`confirm`) the
    notice `token` was issued with, and that notice showed exactly what holds now: the same
    person, organization, animal, schemes, matching keys and holders. Anything else (another
    holder, one gone, a changed value, another account's or animal's token, a forged or missing
    one) raises DuplicateIdentifier with a token of what holds now, to be shown again. The caller
    holds the organization's identifier lock, so the holders cannot change before the save."""
    holders = {}
    for identifier in identifiers:
        found = identifier_holders(
            client_id, identifier.scheme, identifier.value, exclude_animal=animal
        )
        if found:
            holders[identifier.scheme, identifier.value] = found
    if not holders:
        return holders
    facts = _facts(actor, client_id, animal, holders)
    if confirm and read_confirmation(token) == facts:
        return holders
    raise DuplicateIdentifier(holders, signing.dumps(facts, salt=CONFIRMATION_SALT))


def _record_identifier(actor, identifier, action, *, before=None, holders=(), reason=""):
    after = snapshot(identifier)
    after["animal_number"] = identifier.animal.number
    if holders:
        # The person was shown these animals holding the same identifier and confirmed.
        after["confirmed_duplicate_of"] = sorted(animal.number for animal in holders)
    record_event(
        actor=actor, action=action, obj=identifier, before=before, after=after, reason=reason
    )


@transaction.atomic
def create_animal(
    *,
    actor,
    client_id,
    identifiers=(),
    confirm_duplicates=False,
    confirmation="",
    reason="",
    **details,
):
    """Record a new animal under organization `client_id` with `details` (ANIMAL_FIELDS) and
    `identifiers` ((scheme, value) pairs), number it, and return it.

    Runs in the caller's transaction when there is one (an accession that creates its animals
    on the same page): a refusal then leaves the caller's other work to the caller. An
    identifier another active animal of the organization holds raises DuplicateIdentifier
    unless the person confirmed (`confirm_duplicates`) the notice `confirmation` was issued with
    (DuplicateIdentifier.confirmation, _check_duplicates)."""
    confirm_duplicates = _flag("confirm_duplicates", confirm_duplicates)
    if "is_active" in details and _flag("is_active", details["is_active"]) is not True:
        raise ValidationError({"is_active": NEW_IS_ACTIVE})
    actor = _held_animal_keeper(actor)
    pairs = [(scheme, value) for scheme, value in identifiers]
    hold_identifiers(client_id)  # before anything is read (module docstring)
    from clients.models import Client

    share_lock(Client, [client_id])
    client = Client.objects.get(pk=client_id)
    if not client.is_active:
        raise ValidationError(CLIENT_INACTIVE)
    animal = Animal(
        client=client,
        created_by=actor,
        **{name: value for name, value in details.items() if name in ANIMAL_FIELDS},
    )
    animal.is_active = True
    _check_animal(animal, client=client)
    new = []
    seen = set()
    for scheme, value in pairs:
        identifier = _identifier(animal, scheme, value)
        key = (identifier.scheme, identifier_key(identifier.value))
        if key in seen:
            raise ValidationError({"value": TWICE})
        seen.add(key)
        new.append(identifier)
    holders = _check_duplicates(
        actor, client.pk, new, confirm=confirm_duplicates, token=confirmation
    )
    animal.number = format_number(next_number(AnimalNumberCounter))
    save_unique(animal)
    record_event(
        actor=actor,
        action="animal.created",
        obj=animal,
        after=_audited(animal),
        reason=(reason or "").strip(),
    )
    for identifier in new:
        identifier.animal = animal
        identifier.created_by = actor
        save_unique(identifier)
        _record_identifier(
            actor,
            identifier,
            "animal_identifier.added",
            holders=holders.get((identifier.scheme, identifier.value), ()),
        )
    return animal


@transaction.atomic
def update_animal(
    *,
    actor,
    animal_id,
    expected_revision,
    reason,
    confirm_duplicates=False,
    confirmation="",
    **data,
):
    """Change an animal's details or status (ANIMAL_FIELDS). Its number and organization never
    change. A reason is required. Reactivating an animal whose identifiers another active animal
    of the organization holds raises DuplicateIdentifier unless the person confirmed the notice
    `confirmation` was issued with (_check_duplicates).

    Every decision rests on readings taken under the change's locks, in the module's lock order:
    the organization FOR SHARE (its kind decides whether an owner's name is accepted), the species
    and breeds named FOR SHARE, then the animal FOR UPDATE."""
    require_animal_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    confirm_duplicates = _flag("confirm_duplicates", confirm_duplicates)
    if "is_active" in data:
        _flag("is_active", data["is_active"])
    actor = _held_animal_keeper(actor)
    if "is_active" in data:
        # A change of status changes who holds the animal's identifiers: the organization's
        # identifier lock comes before anything is read (module docstring). Its organization
        # never changes, so this reading names the lock.
        hold_identifiers(
            Animal.objects.filter(pk=animal_id).values_list("client_id", flat=True).get()
        )
    # Read without a lock to name what to lock first; every change through these services
    # advances the revision, so when the locked revision is the expected one, this reading was of
    # that state too.
    found = (
        Animal.objects.filter(pk=animal_id)
        .values("client_id", "species_id", "breed_id", "is_active", "revision")
        .get()
    )
    if found["revision"] != expected_revision:
        raise ValidationError(ANIMAL_CHANGED)
    reactivating = data.get("is_active") is True and not found["is_active"]
    from clients.models import Client

    share_lock(Client, [found["client_id"]])
    client = Client.objects.get(pk=found["client_id"])
    species = data.get("species")
    breed = data.get("breed")
    share_lock(Species, [found["species_id"], getattr(species, "pk", species)])
    share_lock(Breed, [found["breed_id"], getattr(breed, "pk", breed)])
    animal = Animal.objects.select_for_update().get(pk=animal_id)
    if animal.revision != expected_revision or (
        (animal.species_id, animal.breed_id, animal.is_active)
        != (found["species_id"], found["breed_id"], found["is_active"])
    ):
        # Changed without a new revision (a write that bypassed these services) after the
        # reading that chose the locks: refused rather than decided on rows not held.
        raise ValidationError(ANIMAL_CHANGED)
    animal.client = client
    stored = snapshot(animal)
    unchanged = _values(animal)
    before = _audited(animal)
    owner_before = animal.owner_name
    for name in ANIMAL_FIELDS:
        if name in data:
            setattr(animal, name, data[name])
    _check_animal(animal, client=client, stored=stored)
    if _values(animal) == unchanged:
        raise ValidationError(NO_CHANGE)
    holders = {}
    if reactivating:
        holders = _check_duplicates(
            actor,
            client.pk,
            animal.identifiers.filter(is_active=True),
            animal=animal,
            confirm=confirm_duplicates,
            token=confirmation,
        )
    animal.revision += 1
    save_unique(animal)
    after = _audited(animal)
    if animal.owner_name != owner_before:
        after["owner_name_changed"] = True
    if holders:
        after["confirmed_duplicate_of"] = sorted(
            {holder.number for found in holders.values() for holder in found}
        )
    record_event(
        actor=actor, action="animal.updated", obj=animal, before=before, after=after, reason=reason
    )
    return animal


def _held_animal(animal_id):
    """The animal held FOR SHARE until the transaction ends, read under that lock: deactivating
    it waits for the identifier change, and one committed before is read."""
    share_lock(Animal, [animal_id])
    return Animal.objects.get(pk=animal_id)


@transaction.atomic
def add_identifier(*, actor, animal_id, scheme, value, confirm_duplicates=False, confirmation=""):
    """Give an active animal another identifier, its value exactly as written apart from
    surrounding spaces."""
    confirm_duplicates = _flag("confirm_duplicates", confirm_duplicates)
    actor = _held_animal_keeper(actor)
    client_id = Animal.objects.filter(pk=animal_id).values_list("client_id", flat=True).get()
    hold_identifiers(client_id)  # the organization never changes, so this reading names it
    animal = _held_animal(animal_id)
    if not animal.is_active:
        raise ValidationError(ANIMAL_INACTIVE)
    identifier = _identifier(animal, scheme, value)
    identifier.created_by = actor
    holders = _check_duplicates(
        actor,
        client_id,
        [identifier],
        animal=animal,
        confirm=confirm_duplicates,
        token=confirmation,
    )
    save_unique(identifier)
    _record_identifier(
        actor,
        identifier,
        "animal_identifier.added",
        holders=holders.get((identifier.scheme, identifier.value), ()),
    )
    return identifier


@transaction.atomic
def update_identifier(
    *,
    actor,
    identifier_id,
    expected_revision,
    reason,
    is_active,
    confirm_duplicates=False,
    confirmation="",
):
    """Deactivate an identifier (one written wrongly, or no longer carried), or reactivate it.
    Its scheme and value never change. A reason is required."""
    require_animal_keeper(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    is_active = _flag("is_active", is_active)
    confirm_duplicates = _flag("confirm_duplicates", confirm_duplicates)
    actor = _held_animal_keeper(actor)
    found = (
        AnimalIdentifier.objects.filter(pk=identifier_id)
        .values("animal_id", "animal__client_id")
        .get()
    )
    hold_identifiers(found["animal__client_id"])
    animal = _held_animal(found["animal_id"])
    identifier = AnimalIdentifier.objects.select_for_update().get(pk=identifier_id)
    if identifier.revision != expected_revision:
        raise ValidationError(IDENTIFIER_CHANGED)
    if identifier.is_active == is_active:
        raise ValidationError(NO_CHANGE)
    holders = {}
    if is_active:
        if not animal.is_active:
            raise ValidationError(ANIMAL_INACTIVE)
        holders = _check_duplicates(
            actor,
            animal.client_id,
            [identifier],
            animal=animal,
            confirm=confirm_duplicates,
            token=confirmation,
        )
    identifier.animal = animal
    before = snapshot(identifier)
    before["animal_number"] = animal.number
    identifier.is_active = is_active
    identifier.revision += 1
    save_unique(identifier)
    _record_identifier(
        actor,
        identifier,
        "animal_identifier.updated",
        before=before,
        holders=holders.get((identifier.scheme, identifier.value), ()),
        reason=reason,
    )
    return identifier
