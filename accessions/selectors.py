"""Reads of accessions and their animals that pages and later apps share (specimens, orders,
results and reports read an accession's animals through accession_subjects).

These read; they check no role. The caller has checked the reader (accounts.roles.require_staff
on staff pages) before it shows what they return. No portal page reads accessions in this item.
"""

from dataclasses import dataclass

from django.db.models import Prefetch, Q

from animals.models import Animal, AnimalIdentifier
from animals.selectors import search_animals

from .models import Accession, Subject


def with_parties(queryset):
    """`queryset` of accessions with the organizations, site, veterinarian and receiver read
    along."""
    return queryset.select_related(
        "submitter",
        "submitter_site",
        "collection_premises",
        "veterinarian",
        "owner",
        "bill_to",
        "received_by",
    )


def accession_subjects(accession):
    """The animals on `accession` (an Accession or its id), in their order on it, each with its
    animal, the copied species and breed, and the animal's active identifiers prefetched as
    `animal.active_identifiers`."""
    accession_id = getattr(accession, "pk", accession)
    return (
        Subject.objects.filter(accession_id=accession_id)
        .select_related("animal", "animal__client", "species", "breed")
        .prefetch_related(
            Prefetch(
                "animal__identifiers",
                queryset=AnimalIdentifier.objects.filter(is_active=True).order_by("pk"),
                to_attr="active_identifiers",
            )
        )
        .order_by("sequence")
    )


def with_subjects(queryset):
    """`queryset` of accessions with their subjects (and each subject's animal and copied
    species) prefetched as `listed_subjects`, for lists that name an accession's animals."""
    return queryset.prefetch_related(
        Prefetch(
            "subjects",
            queryset=Subject.objects.select_related("animal", "species", "pool").order_by(
                "sequence"
            ),
            to_attr="listed_subjects",
        )
    )


# Further ways the Accessions list finds an accession, registered by apps below this one (an
# identifier of another system: external_ids.selectors.register_searches). Each takes the typed
# text and returns a subquery of accession ids, or None when it has nothing to compare.
ACCESSION_SEARCHES = []


def search_accessions(queryset, text):
    """Accessions of `queryset` whose number or client's reference contains `text`, ignoring
    capitals, or with an animal whose name or number contains it or that holds an identifier
    containing it, however its spaces and hyphens are written, or that a registered search
    (ACCESSION_SEARCHES) finds. Each accession once."""
    text = (text or "").strip()
    if not text:
        return queryset
    # Animals are matched as the Animals list matches them (animals.selectors.search_animals,
    # identifiers by their matching key).
    animals = search_animals(Animal.objects.all(), text).values("pk")
    condition = Q(number__icontains=text) | Q(client_reference__icontains=text)
    condition |= (
        Q(subjects__animal__in=animals)
        | Q(subjects__amended_name__icontains=text)
        | Q(subjects__pool__reference__icontains=text)
    )
    condition |= Q(subjects__group_snapshot__name__icontains=text) | Q(
        subjects__group_snapshot__number__icontains=text
    )
    for search in ACCESSION_SEARCHES:
        found = search(text)
        if found is not None:
            condition |= Q(pk__in=found)
    return queryset.filter(condition).distinct()


def animal_option(animal):
    """How a choice of animal reads: number, name, species and breed."""
    parts = [animal.number, animal.name, animal.species.common_name, animal.breed_shown]
    return " · ".join(part for part in parts if part)


def offered_animals(client_ids, current=()):
    """The animals an accession of these organizations (the submitter and, when there is one,
    the owner organization) offers: their active animals, plus `current` (animals or ids
    already chosen) when deactivated since."""
    ids = sorted({getattr(client, "pk", client) for client in client_ids if client is not None})
    condition = Q(is_active=True)
    chosen = [getattr(animal, "pk", animal) for animal in current]
    if chosen:
        condition |= Q(pk__in=chosen)
    return Animal.objects.filter(condition, client_id__in=ids).order_by("name", "number", "pk")


def client_accessions(client):
    """Accessions an organization sent, or whose animals it owns, newest first."""
    client_id = getattr(client, "pk", client)
    return Accession.objects.filter(Q(submitter_id=client_id) | Q(owner_id=client_id))


@dataclass(frozen=True)
class PrintedPremises:
    """What a report prints of an accession's collection premises."""

    site_name: str
    premises_number: str  # "" when the site has none
    location_identifier: str  # "" when the site has none
    demonstration: bool  # the numbers are the demonstration's invented ones: print the mark


def collection_premises(accession, *, subjects=None):
    """What the report prints of `accession`'s collection premises (an Accession, read with
    with_parties or not): a PrintedPremises with the site's name, its premises identification
    number and its location identifier as the site holds them now, and whether they are the
    demonstration's; None when the accession names no collection premises.

    A group keeps the premises details it recorded at receipt. For animal-only receipts
    a number corrected on the site is
    corrected here, and the site's history keeps every earlier value. The report item prints this
    and keeps exactly what it printed with each released version. A site taken out of kind
    premises since holds no numbers; its name is still printed. Checks no role: the caller has
    checked the reader."""
    site = accession.collection_premises if accession.collection_premises_id else None
    if site is None:
        return None
    if subjects is None:
        subjects = accession.subjects.filter(kind="group")
    for subject in subjects:
        if subject.is_group:
            premises = subject.group_snapshot["premises"]
            return PrintedPremises(
                site_name=premises["name"],
                premises_number=premises["premises_number"],
                location_identifier=premises["location_identifier"],
                demonstration=premises["demonstration"],
            )
    return PrintedPremises(
        site_name=site.name,
        premises_number=site.premises_number,
        location_identifier=site.location_identifier,
        demonstration=site.premises_demo,
    )
