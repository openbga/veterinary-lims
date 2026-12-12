"""The remote option list of an accession's animals (core.lookups): the active animals of the
organizations named in the address (`?client=<id>&client=<id>`, the submitter and the owner
organization), for staff. The receipt's own field (accessions.forms.ReceiveForm) still decides
which animals may be chosen, and accessions.services checks them again under lock.

What the person types is matched by animals.selectors.search_animals, as the Animals list matches
it (name, number, or an identifier by its matching key); accessions computes no key of its own.
"""

from django.db.models import CharField, Value

from core.ids import whole_number
from core.lookups import MAX_QUERY, Lookup, register, staff

from .group_subjects import group_option, group_token


def _animals(request):
    from animals.selectors import search_animals

    from .selectors import offered_animals

    ids = [whole_number(value) for value in request.GET.getlist("client")[:2]]
    text = request.GET.get("q", "")[:MAX_QUERY]
    animals = offered_animals([pk for pk in ids if pk is not None]).select_related(
        "species", "breed"
    )
    # The frame then filters by each typed word in SEARCH; the typed text itself, carried as an
    # annotation, contains every one of its words, so that filter keeps what search_animals chose.
    return search_animals(animals, text).annotate(asked=Value(text, output_field=CharField()))


SEARCH = ("asked",)


def _label(animal):
    from .selectors import animal_option

    return animal_option(animal)


register(
    Lookup(
        "accession-animals",
        staff(_animals),
        SEARCH,
        ("name", "number", "pk"),
        label=_label,
    )
)


def _groups(request):
    from animals.group_selectors import offered_groups

    from .permissions import require_receiver

    require_receiver(request.user)
    ids = [whole_number(value) for value in request.GET.getlist("client")[:2]]
    return offered_groups([pk for pk in ids if pk is not None])


register(
    Lookup(
        "accession-groups",
        _groups,
        (
            "name",
            "number",
            "kind",
            "premises__name",
            "species__common_name",
            "production_class",
            "client__name",
        ),
        ("name", "number"),
        label=group_option,
        value=group_token,
    )
)
