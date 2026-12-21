"""What a scan shows on the Scan page (labels.views.scan): the specimen the code names, as a card
with its animal, its state in words and up to two next steps the reader may take; or, for a code
that is no specimen identifier, the animals that carry it as an identifier (with their specimens
on open accessions), or a note that another system's record has it. Reading only: nothing is
recorded, and no text from the code is ever used as an address. Every step is a link to a page
that authorizes the reader again when it is opened."""

from dataclasses import dataclass, field

from django.db.models import Q
from django.urls import reverse

from accessions.models import Status
from accessions.order_selectors import open_orders
from accessions.specimen_models import Decision, Specimen
from accessions.specimen_permissions import can_record_specimens
from animals.models import Animal, AnimalIdentifier, identifier_key
from authorizations.permissions import covered
from core.blank_text import is_blank
from external_ids.identifiers import search_key
from external_ids.models import ExternalIdentifier
from results.permissions import can_enter
from results.services import closure

CODE_MAX = 40
# An animal's specimens listed under its card: those on accessions still being worked.
OPEN_ACCESSIONS = (Status.RECEIVED, Status.IN_PROGRESS, Status.PRELIMINARY)
ANIMAL_SPECIMENS_SHOWN = 10
ANIMALS_SHOWN = 10
STATES = {
    Decision.PENDING: "Waiting for a decision",
    Decision.ACCEPTED: "Accepted",
    Decision.DEVIATION: "Accepted with a deviation",
    Decision.REJECTED: "Rejected",
}
SUBJECT_FIELDS = (
    "accession",
    "specimen_type",
    "parent",
    "subject__species",
    "subject__breed",
    "subject__animal",
    "subject__pool",
)


@dataclass(frozen=True)
class Step:
    label: str
    url: str
    icon: str


@dataclass
class SpecimenCard:
    specimen: Specimen
    state: str
    steps: list
    # Said under the steps when the reader may enter results on more than one open order.
    note: str = ""

    @property
    def subject(self):
        return self.specimen.subject


@dataclass
class AnimalMatch:
    scheme: str
    value: str
    animal: Animal
    specimens: list = field(default_factory=list)
    more: int = 0


@dataclass
class ScanAnswer:
    """`kind` is "specimen", "animal", "other_system" or "not_found"; `code` the text as scanned,
    trimmed (shown escaped, never followed)."""

    kind: str
    code: str
    card: SpecimenCard | None = None
    animals: list = field(default_factory=list)
    # Animals carrying the code beyond the ANIMALS_SHOWN listed.
    more_animals: int = 0


def is_identifier(code):
    """Whether `code` (already trimmed) could be a specimen identifier: printable ASCII
    (labels.layout.check_identifier) of at most 40 characters. A NUL, which PostgreSQL would
    refuse, is none."""
    return bool(code) and len(code) <= CODE_MAX and all(32 <= ord(c) <= 126 for c in code)


def scanned_specimen(code):
    """The specimen whose identifier is exactly `code`, its card's details read along, or None."""
    if not is_identifier(code):
        return None
    return Specimen.objects.select_related(*SUBJECT_FIELDS).filter(code=code).first()


def _state(specimen):
    if specimen.parent_id is not None:
        words = f"{specimen.get_kind_display()} from {specimen.parent.display_code}"
    else:
        words = STATES[specimen.decision]
    if specimen.accession.status == Status.CANCELLED:
        words = f"{words} · Accession cancelled"
    return words


def _entry_orders(user, specimen):
    """The open orders on `specimen` that take results now and that `user` holds a current
    entry authorization for (authorizations.permissions.covered). The entry page checks again."""
    if not can_enter(user) or not specimen.is_testable:
        return []
    orders = open_orders().filter(covered(user, "entry"), specimen_id=specimen.pk).order_by("pk")
    return [order for order in orders if closure(order) is None]


def specimen_card(user, specimen):
    """The card for `specimen` as `user` may act on it: Decide (a received specimen not decided
    yet, on an accession that is not cancelled, for those who record receipt decisions), else
    Enter results (exactly one open order the reader may enter); then Open specimen."""
    steps = []
    note = ""
    accession = specimen.accession
    if (
        specimen.parent_id is None
        and specimen.is_pending
        and accession.status != Status.CANCELLED
        and can_record_specimens(user)
    ):
        url = reverse("accessions:specimen-receipt", kwargs={"pk": accession.pk})
        steps.append(Step("Decide", f"{url}#specimen-{specimen.pk}", "clipboard-check"))
    else:
        orders = _entry_orders(user, specimen)
        if len(orders) == 1:
            order = orders[0]
            steps.append(
                Step(
                    f"Enter results · {order.test_code}",
                    reverse("results:enter", kwargs={"pk": order.pk}),
                    "pencil-square",
                )
            )
        elif orders:
            note = f"{len(orders)} open orders you may enter: open the specimen to choose one."
    steps.append(
        Step(
            "Open specimen",
            reverse("accessions:specimen-detail", kwargs={"pk": specimen.pk}),
            "box-arrow-in-right",
        )
    )
    return SpecimenCard(specimen, _state(specimen), steps, note)


def _animals(code):
    """The animals whose active identifier, or whose laboratory number, is `code` as identifiers
    are compared (animals.models.identifier_key), at most ANIMALS_SHOWN by number, each with how
    it matched and its specimens on open accessions, newest first; then how many more carry it."""
    key = identifier_key(code)
    if not key:
        return [], 0
    numbered = Q(number__iexact=code)
    carried = AnimalIdentifier.objects.filter(value_key=key, is_active=True)
    animals = Animal.objects.filter(numbered | Q(pk__in=carried.values("animal_id")))
    total = animals.count()
    shown = list(animals.select_related("species", "client").order_by("number")[:ANIMALS_SHOWN])
    how = {}
    for identifier in carried.filter(animal_id__in=[animal.pk for animal in shown]).order_by("pk"):
        how.setdefault(identifier.animal_id, (identifier.get_scheme_display(), identifier.value))
    found = []
    for animal in shown:
        scheme, value = (
            ("Animal number", animal.number)
            if animal.number.casefold() == code.casefold()
            else how[animal.pk]
        )
        specimens = (
            Specimen.objects.filter(
                subject__animal_id=animal.pk, accession__status__in=OPEN_ACCESSIONS
            )
            .select_related("accession", "specimen_type")
            .order_by("-accession__received_at", "-pk")
        )
        listed = list(specimens[: ANIMAL_SPECIMENS_SHOWN + 1])
        match = AnimalMatch(scheme, value, animal, listed[:ANIMAL_SPECIMENS_SHOWN])
        if len(listed) > ANIMAL_SPECIMENS_SHOWN:
            match.more = specimens.count() - ANIMAL_SPECIMENS_SHOWN
        found.append(match)
    return found, total - len(found)


def _other_system(code):
    """Whether a record of another system carries `code` as its whole identifier (compared
    without spaces or case, external_ids.identifiers.search_key). Find by identifier, which the
    card links to, also lists identifiers that only contain it."""
    key = search_key(code)
    return bool(key) and ExternalIdentifier.objects.filter(key=key).exists()


def answer(user, raw):
    """What scanning `raw` shows `user` (a staff account; the view checks), or None for a blank
    scan. Spaces around the code are trimmed; the code is matched exactly for a specimen and as
    identifiers are compared for an animal or another system's record."""
    if raw is None or is_blank(raw):
        return None
    code = raw.strip()
    specimen = scanned_specimen(code)
    if specimen is not None:
        return ScanAnswer("specimen", code, card=specimen_card(user, specimen))
    # Control characters (a NUL PostgreSQL refuses among them) belong to no identifier.
    if len(code) <= CODE_MAX and code.isprintable():
        animals, more = _animals(code)
        if animals:
            return ScanAnswer("animal", code, animals=animals, more_animals=more)
        if _other_system(code):
            return ScanAnswer("other_system", code)
    return ScanAnswer("not_found", code)
