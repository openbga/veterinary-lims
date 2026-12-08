"""The remote option list of an accession's animals (core.lookups): the active animals of the
organizations named in the address (`?client=<id>&client=<id>`, the submitter and the owner
organization), for staff. The receipt's own field (accessions.forms.ReceiveForm) still decides
which animals may be chosen, and accessions.services checks them again under lock."""

from core.ids import whole_number
from core.lookups import Lookup, register, staff


def _animals(request):
    from .selectors import offered_animals

    ids = [whole_number(value) for value in request.GET.getlist("client")[:2]]
    return (
        offered_animals([pk for pk in ids if pk is not None])
        .select_related("species", "breed")
        .distinct()
    )


def _label(animal):
    from .selectors import animal_option

    return animal_option(animal)


register(
    Lookup(
        "accession-animals",
        staff(_animals),
        ("name", "number", "identifiers__value", "identifiers__value_key"),
        ("name", "number", "pk"),
        label=_label,
    )
)
