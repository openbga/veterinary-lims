"""Reads of species, breeds and animals that forms and other apps share.

Which species and breeds a form offers: a retired species or breed is not offered for a new
record, but stays chosen on a record that already names it, so saving that record's other details
keeps it. Which animals an organization may offer (an accession chooses from them), how staff find
an animal by name, number or identifier, and which other animals hold an identifier.

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff
on staff pages) before it shows what they return.
"""

from django.db.models import Max, Prefetch, Q
from django.db.models.functions import Length

from .models import Animal, AnimalIdentifier, Breed, Species, identifier_key


def offered_species(current=None):
    """Active species, plus `current` (a Species or its id) when it is retired."""
    condition = Q(is_active=True)
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return Species.objects.filter(condition).order_by("common_name", "pk")


def offered_breeds(species, current=None):
    """Active breeds of `species`, plus `current` (a Breed or its id) when it is retired and of
    that species. None of a species that is retired, except `current`."""
    species_id = getattr(species, "pk", species)
    condition = Q(is_active=True, species__is_active=True)
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return Breed.objects.filter(condition, species_id=species_id).order_by("name", "pk")


def with_identifiers(queryset):
    """`queryset` of animals with species, breed and client read along, and each animal's active
    identifiers prefetched as `active_identifiers` (in the order they were added)."""
    return queryset.select_related("species", "breed", "client").prefetch_related(
        Prefetch(
            "identifiers",
            queryset=AnimalIdentifier.objects.filter(is_active=True).order_by("pk"),
            to_attr="active_identifiers",
        )
    )


def offered_animals(client, current=()):
    """The animals of organization `client` (a Client or its id) a form offers: its active
    animals, plus those in `current` (animals or ids already chosen) when deactivated."""
    client_id = getattr(client, "pk", client)
    condition = Q(is_active=True)
    chosen = [getattr(animal, "pk", animal) for animal in current]
    if chosen:
        condition |= Q(pk__in=chosen)
    return Animal.objects.filter(condition, client_id=client_id).order_by(
        "name", Length("number"), "number", "pk"
    )


# Further ways the Animals list finds an animal, registered by apps below this one (an identifier
# of another system: external_ids.selectors.register_searches). Each takes the typed text and
# returns a subquery of animal ids, or None when it has nothing to compare.
ANIMAL_SEARCHES = []


def search_animals(queryset, text):
    """Animals of `queryset` whose name or number contains `text`, ignoring capitals, or that hold
    an identifier (active or not) whose matching key (identifier_key) contains the text's key, or
    that a registered search (ANIMAL_SEARCHES) finds. A text without a letter or digit matches no
    identifier. Each animal once."""
    text = (text or "").strip()
    if not text:
        return queryset
    condition = Q(name__icontains=text) | Q(number__icontains=text)
    key = identifier_key(text)
    if key:
        condition |= Q(identifiers__value_key__contains=key)
    for search in ANIMAL_SEARCHES:
        found = search(text)
        if found is not None:
            condition |= Q(pk__in=found)
    return queryset.filter(condition).distinct()


def identifier_holders(client_id, scheme, value, *, exclude_animal=None):
    """Other active animals of organization `client_id` that hold an active identifier of
    `scheme` with this value, compared by its letters and digits (however spaced, punctuated or
    capitalised), by number."""
    holders = Animal.objects.filter(
        client_id=client_id,
        is_active=True,
        identifiers__is_active=True,
        identifiers__scheme=scheme,
        identifiers__value_key=identifier_key(value),
    )
    if exclude_animal is not None:
        holders = holders.exclude(pk=getattr(exclude_animal, "pk", exclude_animal))
    return list(holders.distinct().order_by(Length("number"), "number"))


# At most this many animals are set side by side with the one being recorded.
COMPARED = 3


def namesakes(client_id, species_id, name, owner_name="", *, identified=False):
    """Active animals of organization `client_id` that may be the animal being recorded though no
    identifier says so: of the same species, with the same name and owner's name (ignoring
    capitals and surrounding spaces), where the new one has no identifier (`identified` False)
    or the other holds no active identifier. Animals that both carry identifiers are told apart
    by them (identifier_holders), so they are not namesakes here. By number; none without a
    name."""
    name = (name or "").strip()
    if not name or not species_id:
        return []
    found = Animal.objects.filter(
        client_id=client_id,
        species_id=species_id,
        is_active=True,
        name__iexact=name,
        owner_name__iexact=(owner_name or "").strip(),
    )
    if identified:
        found = found.exclude(identifiers__is_active=True)
    return list(found.distinct().order_by(Length("number"), "number"))


def compared(animals):
    """`animals` (ids or Animal objects; the first COMPARED) read again for setting side by side
    with the animal being recorded: species and breed read along, and `last_received` (the day
    the newest accession naming each was received, or None)."""
    ids = [getattr(animal, "pk", animal) for animal in animals][:COMPARED]
    found = (
        Animal.objects.filter(pk__in=ids)
        .select_related("species", "breed")
        .annotate(last_received=Max("subjects__accession__received_at"))
    )
    by_id = {animal.pk: animal for animal in found}
    return [by_id[pk] for pk in ids if pk in by_id]


def client_animals(client):
    """The animals of organization `client` for its page: active first, then by name and
    number, with their species, breed and active identifiers."""
    return with_identifiers(
        Animal.objects.filter(client=client).order_by(
            "-is_active", "name", Length("number"), "number", "pk"
        )
    )


def _flag(include_retired):
    if not isinstance(include_retired, bool):
        raise TypeError("include_retired is True or False.")
    return include_retired


def every_species(*, include_retired=False):
    """Every active species by code, and the retired ones too with `include_retired`: the
    laboratory's whole list, for pages that go through it (the code maps' list of what is not yet
    mapped). Reads only; locks nothing."""
    queryset = Species.objects.all()
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True)
    return queryset.order_by("code", "pk")


def every_breed(*, include_retired=False):
    """Every active breed of an active species, by species code and breed name, with its species
    read along; with `include_retired`, retired breeds and the breeds of retired species too.
    Reads only; locks nothing."""
    queryset = Breed.objects.select_related("species")
    if not _flag(include_retired):
        queryset = queryset.filter(is_active=True, species__is_active=True)
    return queryset.order_by("species__code", "name", "pk")
