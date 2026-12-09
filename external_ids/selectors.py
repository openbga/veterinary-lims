"""Reads of identifiers of other systems that pages and later items share.

The export outbox item asks two questions, answered here:

- `identifier_carriers(system, value, kind=None)`: which record carries this identifier of this
  system (the identifiers that have not ended, at most one of each kind, each with its record
  read along);
- `record_identifiers(record, include_ended=False)`: which identifiers this accession, animal or
  specimen carries.

Search: the accession and animal lists find a record by an identifier of another system through
the hooks this app registers in accessions.selectors.ACCESSION_SEARCHES and
animals.selectors.ANIMAL_SEARCHES (each one subquery of the list's own query), and
`search_specimens` finds specimens. A search compares the typed text's matching key
(external_ids.identifiers.search_key) by containment with the key of every identifier, ended or
not, so a record is still found by a number it carried.

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff on
staff pages) before it shows what they return. No portal page reads identifiers.
"""

from django.db.models import F, Q

from .identifiers import identifier_key, search_key
from .models import RECORD_FIELDS, ExternalIdentifier, ExternalSystem, RecordKind


def _id(record):
    return getattr(record, "pk", record)


def with_records(queryset):
    """`queryset` of identifiers with their system, record (accession, animal or specimen, with
    the specimen's accession) and the accounts that added and ended them read along."""
    return queryset.select_related(
        "system",
        "accession",
        "animal",
        "specimen__accession",
        "created_by",
        "ended_by",
    )


def kind_of(record):
    """The RecordKind of an Accession, Animal or Specimen instance."""
    from accessions.models import Accession
    from accessions.specimen_models import Specimen
    from animals.models import Animal

    for model, kind in (
        (Accession, RecordKind.ACCESSION),
        (Animal, RecordKind.ANIMAL),
        (Specimen, RecordKind.SPECIMEN),
    ):
        if isinstance(record, model):
            return kind
    raise TypeError("An identifier of another system is on an accession, animal or specimen.")


def record_identifiers(record, *, include_ended=False):
    """The identifiers of other systems `record` (an Accession, Animal or Specimen) carries, by
    system name and scheme, then as added; with `include_ended`, the ended ones after those, most
    recently ended first."""
    kind = kind_of(record)
    queryset = with_records(
        ExternalIdentifier.objects.filter(kind=kind, **{RECORD_FIELDS[kind]: record.pk})
    )
    if not include_ended:
        queryset = queryset.filter(ended_at__isnull=True)
    return queryset.order_by(
        F("ended_at").desc(nulls_first=True), "system__name", "system__scheme", "created_at", "pk"
    )


def identifier_carriers(system, value, *, kind=None):
    """The identifiers of `system` (an ExternalSystem or its id) that have not ended and whose
    matching key is `value`'s, each with its record read along: which record carries this
    identifier. At most one of each kind; of `kind` (a RecordKind value) only when given. Empty
    for a value with nothing to compare."""
    key = identifier_key(value if isinstance(value, str) else "")
    if not key:
        return ExternalIdentifier.objects.none()
    queryset = ExternalIdentifier.objects.filter(
        system_id=_id(system), key=key, ended_at__isnull=True
    )
    if kind is not None:
        queryset = queryset.filter(kind=RecordKind(kind))
    return with_records(queryset).order_by("kind", "pk")


def offered_systems(current=None):
    """Active systems, plus `current` (an ExternalSystem or its id) when retired."""
    condition = Q(is_active=True)
    if current is not None:
        condition |= Q(pk=_id(current))
    return ExternalSystem.objects.filter(condition).order_by("name", "scheme", "pk")


def matching(text, kind):
    """Ids of the records of `kind` that carry, or carried, an identifier whose key contains the
    key of `text`, as a subquery; None for text with nothing to compare."""
    key = search_key(text)
    if not key:
        return None
    field = RECORD_FIELDS[RecordKind(kind)]
    return ExternalIdentifier.objects.filter(kind=kind, key__contains=key).values(field)


def search_identifiers(text, *, system=None, kind=None):
    """Identifiers, ended or not, whose key contains the key of `text`, with their records read
    along: what the Find by identifier page lists. Of `system` and `kind` when given; with no
    text at all, every identifier of `system` when one is given (the list a system's page
    opens), else none. Text that leaves nothing to compare (only invisible or control
    characters) finds none, whatever is chosen with it. Current ones always first, then ended
    ones, each part by system and value or by whatever order a list asks for
    (ExternalIdentifier.current_first)."""
    typed = (text or "").strip()
    key = search_key(typed)
    if (typed and not key) or (not typed and system is None):
        return ExternalIdentifier.current_first.none()
    queryset = ExternalIdentifier.current_first.all()
    if key:
        queryset = queryset.filter(key__contains=key)
    if system is not None:
        queryset = queryset.filter(system_id=_id(system))
    if kind is not None:
        queryset = queryset.filter(kind=RecordKind(kind))
    return with_records(queryset).order_by("system__name", "system__scheme", "value", "pk")


def search_specimens(queryset, text):
    """Specimens of `queryset` whose identifier contains `text`, ignoring capitals, or that carry
    or carried an identifier of another system whose key contains the text's key. Each specimen
    once. The specimen lookup's search: specimens are found by their own identifier or another
    system's."""
    text = (text or "").strip()
    if not text:
        return queryset
    condition = Q(code__icontains=text)
    found = matching(text, RecordKind.SPECIMEN)
    if found is not None:
        condition |= Q(pk__in=found)
    return queryset.filter(condition)


def _accessions(text):
    return matching(text, RecordKind.ACCESSION)


def _animals(text):
    return matching(text, RecordKind.ANIMAL)


def register_searches():
    """Let the accession and animal lists find a record by an identifier of another system (each
    list's search adds `pk IN (subquery)` for what these return). Called once, from the app's
    ready(); registering again does nothing."""
    from accessions.selectors import ACCESSION_SEARCHES
    from animals.selectors import ANIMAL_SEARCHES

    if _accessions not in ACCESSION_SEARCHES:
        ACCESSION_SEARCHES.append(_accessions)
    if _animals not in ANIMAL_SEARCHES:
        ANIMAL_SEARCHES.append(_animals)
