"""The dashboard and queue share the same filters and laboratory day."""

from accessions.days import laboratory_today
from core.lists import ListQuery

from . import selectors
from .forms import Filter
from .permissions import RECORD_ROLES


def queue(today=None):
    return ListQuery(
        rows=lambda actor: selectors.specimens(),
        form_class=Filter,
        search_fields=("code", "accession__number", "location_ref"),
        refine=lambda rows, data: selectors.filter_state(
            rows, data["state"], today or laboratory_today()
        ),
        roles=RECORD_ROLES,
    )
