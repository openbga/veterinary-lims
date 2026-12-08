"""Which sections, specimen types and units a form offers, and who may lead a section. A retired
record is not offered for a new record, but stays chosen on a record that already names it, so
saving that record's other details keeps it. The test catalog and accessions read through these."""

from django.contrib.auth import get_user_model
from django.db.models import Q

from .models import Section, SpecimenType, Unit
from .permissions import LEAD_ROLE


def _offered(model, current, ordering):
    condition = Q(is_active=True)
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return model.objects.filter(condition).order_by(*ordering)


def offered_sections(current=None):
    """Active sections, plus `current` (a Section or its id) when it is retired."""
    return _offered(Section, current, ("name", "pk"))


def offered_specimen_types(current=None):
    """Active specimen types, plus `current` (a SpecimenType or its id) when it is retired."""
    return _offered(SpecimenType, current, ("name", "pk"))


def offered_units(current=None):
    """Active units, plus `current` (a Unit or its id) when it is retired."""
    return _offered(Unit, current, ("symbol", "pk"))


def lead_candidates(current=None):
    """Active laboratory accounts in the supervisor or admin role group, plus `current` (the
    section's lead, an account or its id) whatever it holds now, so that saving a section's other
    details keeps its lead. catalog.services decides again, under its locks, for a new lead."""
    condition = Q(is_active=True, client__isnull=True, groups__name__in=(LEAD_ROLE, "admin"))
    if current is not None:
        condition |= Q(pk=getattr(current, "pk", current))
    return (
        get_user_model()
        .objects.filter(condition)
        .distinct()
        .order_by("first_name", "last_name", "username")
    )
