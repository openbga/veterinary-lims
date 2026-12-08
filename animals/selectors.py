"""Reads of species, breeds and animals that forms and other apps share.

Which species and breeds a form offers: a retired species or breed is not offered for a new
record, but stays chosen on a record that already names it, so saving that record's other details
keeps it. Which animals an organization may offer (an accession chooses from them), how staff find
an animal by name, number or identifier, and which other animals hold an identifier.

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff
on staff pages) before it shows what they return.
"""

from django.db import connection
from django.db.models import Prefetch, Q, Value
from django.db.models.functions import Length

from .models import Animal, AnimalIdentifier, Breed, IdentifierKey, Species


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


def identifier_key(value):
    """`value` as AnimalIdentifier.value_key stores it (models.IdentifierKey): its letters and
    digits, any script, in capitals. Worked out by the database, so it is the stored key's rule."""
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {IdentifierKey.template % {'expressions': '%s'}}", [value or ""])
        return cursor.fetchone()[0]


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


def search_animals(queryset, text):
    """Animals of `queryset` whose name or number contains `text`, ignoring capitals, or that hold
    an identifier (active or not) containing it, however its spaces and hyphens are written. Each
    animal once."""
    text = (text or "").strip()
    if not text:
        return queryset
    condition = Q(name__icontains=text) | Q(number__icontains=text)
    condition |= Q(identifiers__value__icontains=text)
    key = identifier_key(text)
    if key:  # text of punctuation and spaces only would match every identifier
        condition |= Q(identifiers__value_key__contains=key)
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
        identifiers__value_key=IdentifierKey(Value(value or "")),
    )
    if exclude_animal is not None:
        holders = holders.exclude(pk=getattr(exclude_animal, "pk", exclude_animal))
    return list(holders.distinct().order_by(Length("number"), "number"))


def client_animals(client):
    """The animals of organization `client` for its page: active first, then by name and
    number, with their species, breed and active identifiers."""
    return with_identifiers(
        Animal.objects.filter(client=client).order_by(
            "-is_active", "name", Length("number"), "number", "pk"
        )
    )
