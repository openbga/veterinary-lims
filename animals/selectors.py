"""Which species and breeds a form offers. A retired species or breed is not offered for a new
record, but stays chosen on a record that already names it, so saving that record's other details
keeps it."""

from django.db.models import Q

from .models import Breed, Species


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
