"""Receiving, correcting and cancelling accessions, and setting the number prefix. Each change
holds the acting account, checks its role on that reading, locks what it decides from, rechecks
the record's revision and records an attributed audit event in the same transaction.

Lock order of a receipt, fitted into the one animals.services documents: the acting account and
the account named as receiver, both held as an actor is (accounts.acting.hold_actors, in the
order of their gates, and scope, so animals.services.create_animal reuses the reading); each
organization's identifier lock (animals.services.hold_identifiers) of the new animals, with or
without identifiers (create_animal takes it for every new animal), by organization id; the
submitting, owner and bill-to organizations FOR SHARE; the submitting site and the collection
premises FOR SHARE, together, by ascending id; the veterinarian FOR SHARE; the chosen animals FOR
SHARE; a chosen group's species and group FOR SHARE; the numbering settings FOR SHARE;
the accession counter (accessions.numbering.take_number); then each new animal through
create_animal (its species and breed FOR SHARE, its row, its identifiers, the animal counter).
The two counters are taken in the order of their tables' names (core.numbering): the accession
counter, then the animal counter.

A correction takes the acting account (and a newly named receiver, held the same way), the
organizations, the sites (submitting site and collection premises, by ascending id) and the
veterinarian it decides from FOR SHARE, then the accession FOR UPDATE, then its subjects. A site's
change (clients.services.update_site) takes the acting account and then the site FOR UPDATE, so a
receipt or correction naming it as collection premises and a change of its kind or status wait
for each other, and whichever comes second decides from what the first left. A cancellation
takes the acting account, then the accession FOR UPDATE, and is refused once a report version is
released (its status is then preliminary or final, set under the same lock).

Arguments are typed at this boundary: a flag is a bool, a revision a whole number, an id a whole
number or the record, and an iterable is read once.

Which subjects an accession has is decided here, at receipt: no service adds or removes one after
(the database does not refuse a later subject; items that add subjects add them through services).

The submitting veterinarian's licence number and the owner's name are a person's details: the
change history records that they were given or changed, never their values.
"""

import contextlib
import datetime
import re

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.utils import timezone

from accounts.acting import hold_actors, holding, scope
from accounts.models import User
from accounts.roles import effective_roles
from animals.models import PRACTICE_TYPES, Animal, AnimalGroup
from clients.models import Client
from core.audit import record_event, snapshot
from core.constraints import save_unique
from jobs.locks import share_lock

from .add_ons import check_receipt_correction, final_released
from .animal_records import (
    DuplicateIdentifier,
    hold_animal_identifiers,
    identifier_key,
    record_animal,
)
from .days import laboratory_date
from .group_subjects import (
    GROUP_REQUIRED,
    KEEP_PREMISES,
    counts_of,
    group_copy,
    held_group,
    recorded_group,
)
from .group_subjects import (
    group_counts as check_group_counts,
)
from .models import Accession, AccessionSettings, Status, Subject, SubjectKind
from .numbering import PREFIX_PATTERN, SETTINGS_ID, ensure_settings_row, take_number
from .official import check_correction, mark_correction, prepare_receipt, save_receipt_forms
from .orders import REPORTED, amendment_orders, refuse_changing_what_was_reviewed, reviewed_facts
from .permissions import require_numbering_admin, require_receiver
from .registry import Registry
from .specimens import follow_accession_correction

ACCESSION_CORRECTED = Registry()
ACCESSION_CANCELLED = Registry()

# The details a receipt records and a correction may change. The number and the submitting
# organization never change.
DETAIL_FIELDS = (
    "submitter_site",
    "veterinarian",
    "veterinarian_licence",
    "owner",
    "owner_name",
    "bill_to",
    "collection_premises",
    "client_reference",
    "purpose",
    "collected_on",
    "received_at",
    "received_by",
    "route",
    "priority",
    "history",
)
TEXT_FIELDS = ("veterinarian_licence", "owner_name", "client_reference", "history")
# A person's details: kept out of the change history (only whether they changed is recorded).
PERSONAL_FIELDS = ("veterinarian_licence", "owner_name")

ACCESSION_CHANGED = "This accession changed. Reload and review the current record."
NO_CHANGE = "Change at least one detail before saving."
CANCELLED = "This accession is cancelled. A cancelled accession is not changed."
REPORT_RELEASED = (
    "A report of this accession is released: an accession is cancelled only before its first "
    "report version. Nothing was changed."
)
GROUP_COUNTS_RELEASED = "A final report has been released. Group counts are locked in this form."

ALREADY_CANCELLED = "This accession is already cancelled."
NO_ANIMALS = "Choose at least one animal or group, or record a new animal."
SUBMITTER_INACTIVE = (
    "This organization is inactive. Reactivate it before receiving its submissions."
)
INACTIVE_ORGANIZATION = "Choose an active organization."
SITE_NOT_OFFERED = "Choose an active site of the submitting organization."
PREMISES_NOT_OFFERED = (
    "Choose an active site of kind Farm, ranch or premises of the submitting or the owner "
    "organization."
)
PREMISES_SHOWN_MISSING = (
    "This page did not say which premises it showed. Reload the page and choose the collection "
    "premises again."
)
PREMISES_CHANGED = (
    "This premises changed after the page was drawn: it now reads {label}. Check it against the "
    "submission and save again."
)
PREMISES_KEEPS_OWNER = (
    "The collection premises is a site of the owner organization. Choose another collection "
    "premises, or keep the owner."
)
VETERINARIAN_NOT_OFFERED = "Choose an active contact of the submitting organization."
LICENCE_NEEDS_VETERINARIAN = (
    "A licence or accreditation number is the submitting veterinarian's: choose the "
    "veterinarian too."
)
OWNER_ONE_WAY = "Choose an owner organization or write the owner's name, not both."
RECEIVER_NOT_STAFF = "Choose an active laboratory account with a role."
IN_FUTURE = "This day has not come yet."
RECEIVED_IN_FUTURE = "This time has not come yet."
COLLECTED_AFTER_RECEIPT = "The collection date cannot follow the day it was received."
ANIMAL_NOT_OFFERED = (
    "Choose active animals of the submitting organization or of the owner organization."
)
OWNER_KEEPS_ANIMALS = (
    "This accession has animals of the owner organization. Keep the owner, or cancel the "
    "accession and receive it again."
)
OWNER_KEEPS_GROUP = (
    "This accession has a group of the owner organization. Keep the owner, or cancel the "
    "accession and receive it again."
)
PREFIX_FORMAT = "Use up to four capital letters A to Z."
STRICTER_ISOLATION = (
    "Accessions are changed only at READ COMMITTED isolation: what this change decides from is "
    "read under lock, and a stricter isolation would read an older snapshot."
)


class NewAnimalError(ValidationError):
    """A new animal of the receipt (`index`, from 0, in the order given) was refused; the
    message dict is animals.services.create_animal's."""

    def __init__(self, index, error):
        self.index = index
        self.error = error
        super().__init__(error.error_dict if hasattr(error, "error_dict") else error.messages)


def _reason(reason):
    if reason is not None and not isinstance(reason, str):
        raise ValidationError({"reason": "Write the reason as text."})
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _flag(value, name):
    """`value` when it is a bool: a truthy value of another kind is refused, never taken as yes."""
    if type(value) is not bool:
        raise ValidationError({name: "Give yes or no."})
    return value


def _whole(value, name):
    """`value` when it is a whole number (not a bool, not text)."""
    if type(value) is not int:
        raise ValidationError({name: "Give a whole number."})
    return value


def _key(value, name, model):
    """The id of `value`: a whole number, or a record of `model` (an instance of another kind,
    even one whose id happens to match, is refused before anything is changed)."""
    if isinstance(value, models.Model):
        if not isinstance(value, model) or type(value.pk) is not int:
            raise ValidationError({name: "Choose a record of the right kind from the list."})
        return value.pk
    if type(value) is not int:
        raise ValidationError({name: "Choose a record from the list."})
    return value


# The details that name a record, and the kind of record each names.
RECORD_FIELDS = {
    "submitter_site": ("clients", "ClientSite"),
    "collection_premises": ("clients", "ClientSite"),
    "veterinarian": ("clients", "ClientContact"),
    "owner": ("clients", "Client"),
    "bill_to": ("clients", "Client"),
}


def _records(values):
    """`values` with each detail that names a record given as `<name>_id`, checked by _key; a
    blank stays blank."""
    from django.apps import apps

    named = {}
    for name, value in values.items():
        if name in RECORD_FIELDS:
            model = apps.get_model(*RECORD_FIELDS[name])
            named[f"{name}_id"] = None if value in (None, "") else _key(value, name, model)
        else:
            named[name] = value
    return named


def _read_committed():
    """Refuse a change at an isolation stricter than READ COMMITTED: the decisions here are taken
    from rows read under lock, which only READ COMMITTED reads as they stand once the lock is
    held (the frame's rule, core.preferences.WRITABLE_ISOLATION). At REPEATABLE READ or
    SERIALIZABLE the reading would come from the transaction's older snapshot."""
    from django.db import connection

    from core.preferences import WRITABLE_ISOLATION

    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError(STRICTER_ISOLATION)


def _check_role(current, require):
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require(current)
    return current


@contextlib.contextmanager
def _holding_accounts(actor, receiver_id=None):
    """Hold the acting account and, when named, the account recorded as receiver, as an actor is
    held (accounts.acting.hold_actors: their rows, roles and gates, in gate order) until the
    transaction ends, and let the services this change calls reuse those readings (scope).
    Yields (the actor's reading, the receiver's reading or None)."""
    from accounts.models import User

    accounts = {actor.pk: actor}
    if receiver_id is not None and receiver_id not in accounts:
        receiver = User.objects.filter(pk=receiver_id).first()
        if receiver is not None:
            accounts[receiver_id] = receiver
    readings = {reading.pk: reading for reading in hold_actors(list(accounts.values()))}
    with scope(list(readings.values())):
        yield readings.get(actor.pk), readings.get(receiver_id)


def _check_receiver(reading, errors):
    """The account named as receiver, read as it is held: active laboratory staff with a role."""
    if reading is None or not effective_roles(reading):
        errors["received_by"] = RECEIVER_NOT_STAFF


def _instant(moment):
    """A time as the history keeps it: ISO 8601 to the database's microsecond."""
    return moment.isoformat() if moment is not None else None


def _audited(accession, *, subjects=None):
    """What the history keeps of an accession: its details, number and status, without the
    veterinarian's licence number and the owner's name, of which it keeps only whether they are
    given. The receipt time keeps every digit the database stores."""
    state = snapshot(accession)
    for name in PERSONAL_FIELDS:
        state.pop(name, None)
        state[f"{name}_given"] = bool(getattr(accession, name))
    state["received_at"] = _instant(accession.received_at)
    state["number"] = accession.number
    state["status"] = accession.status
    state["collection_premises_named"] = _premises_named(accession)
    if subjects is not None:
        state["animals"] = [subject.number for subject in subjects if subject.animal_id is not None]
        for subject in subjects:
            if subject.is_group:
                state["group"] = recorded_group(subject)
    return state


def _premises_named(accession):
    """The collection premises as it is named when the event is written: the site's name and its
    organization's name and account code (or record ID), as they stood before any rename,
    and tells two same-named sites of different organizations apart. The caller holds the site
    FOR SHARE (_check_details)."""
    from clients.models import ClientSite

    if accession.collection_premises_id is None:
        return None
    site = ClientSite.objects.select_related("client").get(pk=accession.collection_premises_id)
    account = site.client.account_number or f"organization #{site.client_id}"
    return [site.name, site.client.name, account]


def _compared(accession):
    """The details a correction compares, the receipt time to the microsecond."""
    state = snapshot(accession)
    state["received_at"] = _instant(accession.received_at)
    return state


def _held_clients(accession, *, stored=None):
    """The submitting, owner and bill-to organizations held FOR SHARE and read under that lock;
    a newly chosen one must be active (one the record had already stays, active or not)."""
    from clients.models import Client

    ids = [accession.submitter_id, accession.owner_id, accession.bill_to_id]
    share_lock(Client, ids)
    found = Client.objects.in_bulk([pk for pk in ids if pk is not None])
    errors = {}
    stored = stored or {}
    for name in ("submitter", "owner", "bill_to"):
        pk = getattr(accession, f"{name}_id")
        if pk is None:
            continue
        client = found.get(pk)
        if client is None:
            errors[name] = INACTIVE_ORGANIZATION
            continue
        setattr(accession, name, client)
        if not client.is_active and pk != stored.get(name):
            errors[name] = SUBMITTER_INACTIVE if name == "submitter" else INACTIVE_ORGANIZATION
    return errors


def _check_details(accession, *, stored=None, receiver=None, premises_shown=None):
    """Check the details of `accession` (new, or changed from `stored`, its snapshot), after
    stripping what people typed. Holds the organizations, site and veterinarian FOR SHARE.
    `receiver` is the held reading of a newly named receiver; `premises_shown` the claim of what
    the form showed of a newly chosen collection premises (_premises_claim). Dates are the
    laboratory's (accessions.days). Raises ValidationError with every problem found."""
    from clients.models import ClientContact, ClientSite

    for name in TEXT_FIELDS:
        value = getattr(accession, name)
        if value is not None and not isinstance(value, str):
            raise ValidationError({name: "Write this as text."})
        setattr(accession, name, (value or "").strip())
    if accession.received_at is not None and timezone.is_aware(accession.received_at):
        # As the database gives it back, so an unchanged time compares equal to the stored one.
        accession.received_at = accession.received_at.astimezone(datetime.UTC)
    stored = stored or {}
    if accession.owner_id == accession.submitter_id:
        accession.owner = None  # the submitter owns its animals: no owner organization to name
    errors = _held_clients(accession, stored=stored)
    # The stored collection premises as well: the history names it as it reads under this lock.
    share_lock(
        ClientSite,
        [
            accession.submitter_site_id,
            accession.collection_premises_id,
            (stored or {}).get("collection_premises"),
        ],
    )
    share_lock(ClientContact, [accession.veterinarian_id])
    if accession.submitter_site_id is not None:
        site = ClientSite.objects.filter(pk=accession.submitter_site_id).first()
        offered = site is not None and site.client_id == accession.submitter_id
        if offered and site.pk != stored.get("submitter_site"):
            offered = site.is_active
        if not offered:
            errors["submitter_site"] = SITE_NOT_OFFERED
    _check_premises(accession, stored, errors, premises_shown)
    if accession.veterinarian_id is not None:
        contact = ClientContact.objects.filter(pk=accession.veterinarian_id).first()
        offered = contact is not None and contact.client_id == accession.submitter_id
        if offered and contact.pk != stored.get("veterinarian"):
            offered = contact.is_active
        if not offered:
            errors["veterinarian"] = VETERINARIAN_NOT_OFFERED
    elif accession.veterinarian_licence:
        errors["veterinarian_licence"] = LICENCE_NEEDS_VETERINARIAN
    if accession.owner_id is not None and accession.owner_name:
        errors["owner_name"] = OWNER_ONE_WAY
    if accession.received_by_id is not None and accession.received_by_id != stored.get(
        "received_by"
    ):
        _check_receiver(receiver, errors)
    now = timezone.now()
    if accession.received_at is not None:
        if accession.received_at > now:
            errors["received_at"] = RECEIVED_IN_FUTURE
        if accession.collected_on is not None and accession.collected_on > laboratory_date(
            accession.received_at
        ):
            errors.setdefault("collected_on", COLLECTED_AFTER_RECEIPT)
    if accession.collected_on is not None and accession.collected_on > laboratory_date(now):
        errors["collected_on"] = IN_FUTURE
    limit = Accession._meta.get_field("history").max_length
    if len(accession.history) > limit:  # a TextField's limit is the form's, so check it here
        errors["history"] = f"Keep the history to {limit} characters."
    try:
        accession.full_clean(
            exclude=[
                "submitter",
                "owner",
                "bill_to",
                "submitter_site",
                "collection_premises",
                "veterinarian",
                *errors,
            ],
            validate_constraints=False,
        )
    except ValidationError as exc:
        for name, messages in exc.message_dict.items():
            errors.setdefault(name, messages)
    if errors:
        raise ValidationError(errors)


def _premises_claim(value):
    """The claim of what the form showed of the chosen collection premises: its name, premises
    identification number and location identifier, as three strings (a list or tuple), or None
    when none is given. Anything else is refused before anything is locked."""
    if value is None:
        return None
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 3
        or not all(isinstance(part, str) for part in value)
    ):
        raise ValidationError({"collection_premises": PREMISES_SHOWN_MISSING})
    return tuple(value)


def _check_premises(accession, stored, errors, shown=None):
    """The collection premises, read under the FOR SHARE lock _check_details holds: a newly chosen
    one is an active site of kind premises of the submitting or the owner organization, and reads
    as the form showed it (`shown`: name, premises number, location identifier), since the report
    prints them; one the
    accession already names may have been deactivated or taken out of kind premises since, and
    stays, while it is still the submitter's or the owner's (an owner correction that would leave
    it outside both is refused, as the database refuses it, migration 0021). A group's accession
    keeps its premises (KEEP_PREMISES), so that refusal asks it to keep the owner instead."""
    from clients.models import ClientSite

    if accession.collection_premises_id is None:
        return
    site = ClientSite.objects.filter(pk=accession.collection_premises_id).first()
    owners = {accession.submitter_id, accession.owner_id}
    if site is not None and site.pk == stored.get("collection_premises"):
        if site.client_id not in owners:
            if _has_group(accession):
                errors.setdefault("owner", OWNER_KEEPS_GROUP)
            else:
                errors["collection_premises"] = PREMISES_KEEPS_OWNER
        return
    if site is None or site.client_id not in owners or not site.is_premises or not site.is_active:
        errors["collection_premises"] = PREMISES_NOT_OFFERED
    elif shown is None:
        errors["collection_premises"] = PREMISES_SHOWN_MISSING
    elif shown != (site.name, site.premises_number, site.location_identifier):
        errors["collection_premises"] = PREMISES_CHANGED.format(label=site.premises_label)


def _has_group(accession):
    """Whether a received accession has a group subject (Subject.is_group). Its subjects are
    decided at receipt and never change, so they are read here without their lock."""
    return (
        accession.pk is not None
        and Subject.objects.filter(accession_id=accession.pk, group__isnull=False).exists()
    )


def _born_after(label, number, birth_date):
    return ValidationError(
        {
            "collected_on": f"{label} ({number}) was born on {birth_date:%Y-%m-%d}, after this "
            "collection date."
        }
    )


def _held_animals(ids, accession):
    """The chosen existing animals, held FOR SHARE (deactivating one waits for the receipt) and
    read under that lock, in the order chosen. Each must be an active animal of the submitter or
    the owner organization."""
    share_lock(Animal, ids)
    found = Animal.objects.select_related("species", "breed").in_bulk(ids)
    owners = {accession.submitter_id, accession.owner_id}
    animals = []
    for pk in ids:
        animal = found.get(pk)
        if animal is None or not animal.is_active or animal.client_id not in owners:
            raise ValidationError({"animals": ANIMAL_NOT_OFFERED})
        if animal.birth_date is not None and accession.collected_on < animal.birth_date:
            raise _born_after(animal.label, animal.number, animal.birth_date)
        animals.append(animal)
    return animals


# What a new animal of the receipt takes from the submission, whatever the caller gives: the
# owner's name and the day an estimated age was given.
FROM_SUBMISSION = ("owner_name", "estimated_age_given_on")
SAME_IDENTIFIER = (
    "Another new animal of this organization on the receipt has this identifier. Record one, or "
    "correct the identifier."
)


def _new_animal_rows(new_animals):
    """The new animals as given, read once: each a dict with a whole-number `client_id`."""
    rows = []
    for index, row in enumerate(new_animals):
        if not isinstance(row, dict):
            raise NewAnimalError(index, ValidationError("Give each new animal as its details."))
        row = dict(row)
        try:
            row["client_id"] = _key(row.get("client_id"), "client", Client)
            token = row.get("confirmation", "")
            if not isinstance(token, str):
                raise ValidationError({"confirmation": "Give the confirmation as it was issued."})
            row["identifiers"] = [(scheme, value) for scheme, value in row.get("identifiers") or ()]
        except ValidationError as exc:
            raise NewAnimalError(index, exc) from exc
        rows.append(row)
    seen = set()
    for index, row in enumerate(rows):
        for scheme, value in row["identifiers"]:
            key = (row["client_id"], scheme, identifier_key(value or ""))
            if key in seen:
                # The first one's animal is made in this receipt: a notice could name no animal
                # that stays the same from one attempt to the next.
                raise NewAnimalError(index, ValidationError({"identifier_value": SAME_IDENTIFIER}))
            seen.add(key)
    return rows


def _new_animal_details(row, accession, client):
    """The details animals.services.create_animal takes for new animal `row` of the receipt. Its
    owner's name and the day its estimated age was given come from the submission, not from the
    row: a practice's new patient carries the owner's name the accession gives (another
    organization's animal none), and an estimated age is the age on the collection date."""
    details = {
        name: value
        for name, value in row.items()
        if name not in ("client_id", "identifiers", "confirmation", *FROM_SUBMISSION)
    }
    details["owner_name"] = (
        accession.owner_name if client.organization_type in PRACTICE_TYPES else ""
    )
    if details.get("estimated_age_value") is not None:
        details["estimated_age_given_on"] = accession.collected_on
    return details


@transaction.atomic
def receive_accession(
    *,
    actor,
    submitter_id,
    animals=(),
    new_animals=(),
    animal_order=None,
    group=None,
    group_shown=None,
    group_counts=None,
    official_forms=(),
    confirm_duplicates=False,
    premises_shown=None,
    **details,
):
    """Receive a submission from organization `submitter_id`: number it, record `details`
    (DETAIL_FIELDS), and put its animals on it: `animals`, animals (or their ids) of the
    submitter or of the owner organization, and `new_animals`, each a dict of
    animals.services.create_animal's details with `client_id` (the submitter or the owner
    organization) and `identifiers` ((scheme, value) pairs), recorded here. A `group` at
    the collection premises may be given alone or with individual animals. Its signed
    choice (`group_shown`) and `group_counts` describe it at collection. Each optional
    official form names its test ID and revision and either an existing animal ID or the
    zero-based position of a new animal. Returns the accession.

    `animal_order` may interleave existing and new animals in submission order. It lists
    zero-based positions in the distinct chosen animals followed by the new animals, once each.
    `received_by` defaults to the acting account and `received_at` to now. A new animal's
    refusal raises NewAnimalError naming it. An identifier another animal of its organization
    holds raises animals.services.DuplicateIdentifier, with `index` (the new animal, from 0) and
    `confirmation` (the signed token of what its notice shows), unless the person confirmed:
    `confirm_duplicates` (a bool) and that row's `confirmation` token. A collection premises
    chosen needs `premises_shown`, the name, premises number and location identifier the form
    showed for it, which must still be the site's under lock."""
    require_receiver(actor)  # who asks, before anything is locked
    confirm_duplicates = _flag(confirm_duplicates, "confirm_duplicates")
    premises_shown = _premises_claim(premises_shown)
    _read_committed()
    submitter_id = _key(submitter_id, "submitter", Client)
    chosen = list(dict.fromkeys(_key(animal, "animals", Animal) for animal in animals))
    rows = _new_animal_rows(new_animals)
    positions = range(len(chosen) + len(rows))
    if animal_order is not None:
        if not isinstance(animal_order, (list, tuple)) or sorted(
            _whole(index, "animals") for index in animal_order
        ) != list(positions):
            raise ValidationError({"animals": "List each animal once in submission order."})
        positions = tuple(animal_order)
    group_id = _key(group, "group", AnimalGroup) if group is not None else None
    if group_id is None and (group_shown is not None or group_counts is not None):
        raise ValidationError({"group": GROUP_REQUIRED})
    counts = check_group_counts(group_counts)
    values = {name: details[name] for name in DETAIL_FIELDS if name in details}
    received_by = values.pop("received_by", None)
    values = _records(values)
    receiver_id = actor.pk if received_by is None else _key(received_by, "received_by", User)
    with _holding_accounts(actor, receiver_id) as (current, receiver):
        current = _check_role(current, require_receiver)
        # create_animal takes its organization's identifier lock for every new animal, with or
        # without identifiers (animals.services): all of them here, first, before any row lock.
        hold_animal_identifiers(row["client_id"] for row in rows)
        values.setdefault("received_at", timezone.now())
        accession = Accession(
            submitter_id=submitter_id, created_by=current, received_by_id=receiver_id, **values
        )
        if not accession.bill_to_id:
            accession.bill_to_id = submitter_id
        _check_details(accession, receiver=receiver, premises_shown=premises_shown)
        owners = {accession.submitter_id, accession.owner_id}
        for index, row in enumerate(rows):
            if row["client_id"] not in owners:
                raise NewAnimalError(index, ValidationError({"client": ANIMAL_NOT_OFFERED}))
        if not chosen and not rows and group_id is None:
            raise ValidationError({"animals": NO_ANIMALS})
        existing = _held_animals(chosen, accession)
        if group_id is not None:
            group = held_group(accession, group_id, group_shown)
        prepared = prepare_receipt(official_forms, chosen, len(rows))
        accession.year, accession.sequence, accession.number = take_number(accession.received_at)
        save_unique(accession)
        recorded = []
        for index, row in enumerate(rows):
            client = accession.submitter if row["client_id"] == submitter_id else accession.owner
            try:
                animal = record_animal(
                    actor=current,
                    client_id=row["client_id"],
                    identifiers=row["identifiers"],
                    confirm_duplicates=confirm_duplicates,
                    confirmation=row.get("confirmation", ""),
                    reason=f"Recorded on receipt of accession {accession.number}",
                    details=_new_animal_details(row, accession, client),
                )
            except DuplicateIdentifier as exc:
                exc.index = index  # the new animal whose notice this is
                raise
            except ValidationError as exc:
                raise NewAnimalError(index, exc) from exc
            if animal.birth_date is not None and accession.collected_on < animal.birth_date:
                raise NewAnimalError(
                    index,
                    ValidationError(
                        {"birth_date": "The date of birth follows the collection date."}
                    ),
                )
            recorded.append(animal)
        subjects = []
        animals = [*existing, *recorded]
        for sequence, position in enumerate(positions, start=1):
            animal = animals[position]
            subject = Subject(accession=accession, sequence=sequence, animal=animal)
            subject.copy_basis(animal)
            subject.age_at_collection(accession.collected_on)
            save_unique(subject)
            subjects.append(subject)
        if group is not None:
            subject = Subject(
                accession=accession,
                sequence=len(subjects) + 1,
                kind=SubjectKind.GROUP,
                group=group,
                group_snapshot=group_copy(group),
                species_id=group.species_id,
                **counts,
            )
            save_unique(subject)
            subjects.append(subject)
        save_receipt_forms(current, accession, subjects, prepared)
        record_event(
            actor=current,
            action="accession.received",
            obj=accession,
            after=_audited(accession, subjects=subjects),
        )
        return accession


# Only the details a report prints. The submitting organization and site determine
# portal access and stay fixed. The receiver, route, history and billing stay as entered.
REPORT_DETAILS = (
    "client_reference",
    "veterinarian",
    "veterinarian_licence",
    "owner",
    "owner_name",
    "collection_premises",
    "collected_on",
    "received_at",
    "priority",
    "purpose",
)


def prepare_report_details(accession, changes, *, premises_shown):
    """Validate the proposed report details and hold the parties before the accession.
    The amendment service checks the revision again after locking and checks subject ownership.
    """
    if not isinstance(changes, dict) or set(changes) - set(REPORT_DETAILS):
        raise ValidationError(
            "Choose only details printed on this report. Keep the submitting site."
        )
    if "received_at" in changes and (
        not isinstance(changes["received_at"], datetime.datetime)
        or timezone.is_naive(changes["received_at"])
    ):
        raise ValidationError({"received_at": "Use a receipt date and time with its time zone."})
    if "collected_on" in changes and type(changes["collected_on"]) is not datetime.date:
        raise ValidationError({"collected_on": "Give the collection date."})
    stored = snapshot(accession)
    for name, value in _records(changes).items():
        if isinstance(value, str) and "\x00" in value:
            raise ValidationError({name: "Remove the unsupported character."})
        setattr(accession, name, value)
    _check_details(accession, stored=stored, premises_shown=_premises_claim(premises_shown))
    return accession


@transaction.atomic
def correct_accession(
    *,
    actor,
    accession_id,
    expected_revision,
    reason,
    premises_shown=None,
    group_counts=None,
    **changes,
):
    """Correct an accession's details (DETAIL_FIELDS) with a reason. The number, the submitting
    organization and the animals never change; a corrected collection date works each animal's
    age again from the basis copied at receipt. A newly chosen collection premises needs
    `premises_shown`, as on receipt. Group counts can change here, with the reason, until a final
    report is released. The history keeps every earlier value, except
    the licence number and the owner's name, of which it records that they changed."""
    require_receiver(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    premises_shown = _premises_claim(premises_shown)
    _read_committed()
    accession_id = _key(accession_id, "accession", Accession)
    receiver_id = None
    if changes.get("received_by") is not None:
        receiver_id = _key(changes["received_by"], "received_by", User)
    changes = _records({name: value for name, value in changes.items() if name in DETAIL_FIELDS})
    with _holding_accounts(actor, receiver_id) as (current, receiver):
        current = _check_role(current, require_receiver)
        found = Accession.objects.filter(pk=accession_id).values("revision", "status").get()
        if found["revision"] != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        if found["status"] == Status.CANCELLED:
            raise ValidationError(CANCELLED)
        accession = Accession.objects.get(pk=accession_id)
        stored = snapshot(accession)
        compared = _compared(accession)
        for name, value in changes.items():
            if name == "received_by":
                accession.received_by_id = receiver_id
            else:
                setattr(accession, name, value)
        _check_details(accession, stored=stored, receiver=receiver, premises_shown=premises_shown)
        locked = Accession.objects.select_for_update().get(pk=accession_id)
        if locked.revision != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        if locked.status == Status.CANCELLED:
            raise ValidationError(CANCELLED)
        if locked.is_reported and amendment_orders(locked.pk) is not None:
            raise ValidationError(
                "An amendment is open. Release it before correcting other details."
            )
        check_receipt_correction(accession, locked)
        # The independent review item: what reviewed results were judged against, read under the
        # accession's lock before the change.
        reviewed = reviewed_facts(accession_id)
        subjects = list(
            Subject.objects.select_for_update(of=("self",))
            .filter(accession_id=accession_id)
            .select_related("animal")
            .order_by("sequence")
        )
        animals = [subject for subject in subjects if subject.animal_id is not None]
        group = next((subject for subject in subjects if subject.is_group), None)
        if group is not None and accession.collection_premises_id != locked.collection_premises_id:
            raise ValidationError({"collection_premises": KEEP_PREMISES})
        counts = None
        if group_counts is not None:
            if group is None:
                raise ValidationError(GROUP_REQUIRED)
            supplied = check_group_counts(group_counts)
            if supplied != counts_of(group):
                # Read under the accession's lock, which a release takes too.
                if final_released(locked):
                    raise ValidationError(GROUP_COUNTS_RELEASED)
                counts = supplied
        if counts is None and _compared(accession) == compared:
            raise ValidationError(NO_CHANGE)
        if accession.owner_id != locked.owner_id:
            owners = {accession.submitter_id, accession.owner_id}
            if any(subject.animal.client_id not in owners for subject in animals):
                raise ValidationError({"owner": OWNER_KEEPS_ANIMALS})
        moved_by = (accession.collected_on - locked.collected_on).days
        if moved_by and animals:
            for subject in animals:
                # The date of birth as copied at receipt, whatever the animal's record says now.
                if subject.birth_date is not None and accession.collected_on < subject.birth_date:
                    raise _born_after(
                        subject.animal_label, subject.animal.number, subject.birth_date
                    )
        before = _audited(locked)
        accession.revision = locked.revision + 1
        paperwork_changed = any(
            getattr(accession, field) != getattr(locked, field)
            for field in (
                "received_at",
                "collected_on",
                "veterinarian_id",
                "owner_id",
                "owner_name",
                "client_reference",
                "collection_premises_id",
                "purpose",
            )
        )
        if paperwork_changed:
            mark_correction(accession)
        save_unique(accession)
        after = _audited(accession)
        if counts is not None:
            before["group"] = recorded_group(group)
            for key, value in counts.items():
                setattr(group, key, value)
            group.save(update_fields=list(counts))
            after["group"] = recorded_group(group)
        for name in PERSONAL_FIELDS:
            if getattr(accession, name) != getattr(locked, name):
                after[f"{name}_changed"] = True
        if moved_by and animals:
            for subject in animals:
                subject.age_at_collection(accession.collected_on)
                subject.save(update_fields=["age_days", "age_estimated", "age_text"])
            after["ages_moved_by_days"] = moved_by
        record_event(
            actor=current,
            action="accession.corrected",
            obj=accession,
            before=before,
            after=after,
            reason=reason,
        )
        # The specimens item: its specimens' own collection dates against the corrected dates.
        follow_accession_correction(
            actor=current, accession=accession, before=locked, reason=reason
        )
        if paperwork_changed:
            check_correction(accession)
        refuse_changing_what_was_reviewed(reviewed, accession_id)
        for record in ACCESSION_CORRECTED.values():
            record(actor=current, accession=accession, before=locked, reason=reason)
        return accession


@transaction.atomic
def cancel_accession(*, actor, accession_id, expected_revision, reason):
    """Cancel an accession with a reason: it keeps its number, which is never given again, and
    every detail, and is not changed after."""
    require_receiver(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    _read_committed()
    accession_id = _key(accession_id, "accession", Accession)
    with holding(actor) as current:
        current = _check_role(current, require_receiver)
        accession = Accession.objects.select_for_update().get(pk=accession_id)
        if accession.revision != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        if accession.status == Status.CANCELLED:
            raise ValidationError(ALREADY_CANCELLED)
        if accession.status in REPORTED:
            raise ValidationError(REPORT_RELEASED)
        before = {"status": accession.status, "number": accession.number}
        accession.status = Status.CANCELLED
        accession.cancel_reason = reason
        accession.cancelled_at = timezone.now()
        accession.cancelled_by = current
        accession.revision += 1
        accession.save(
            update_fields=["status", "cancel_reason", "cancelled_at", "cancelled_by", "revision"]
        )
        record_event(
            actor=current,
            action="accession.cancelled",
            obj=accession,
            before=before,
            after={"status": accession.status, "number": accession.number},
            reason=reason,
        )
        for record in ACCESSION_CANCELLED.values():
            record(accession)
        return accession


def numbering_settings():
    """The numbering settings as they stand: the saved row, or an unsaved one with no prefix."""
    return AccessionSettings.objects.filter(pk=SETTINGS_ID).first() or AccessionSettings(
        pk=SETTINGS_ID
    )


def normalise_prefix(value):
    return (value or "").strip().upper()


@transaction.atomic
def update_numbering(*, actor, expected_revision, number_prefix, reason):
    """Set the prefix of new accession numbers (none, or up to four capital letters A to Z).
    Numbers already given keep theirs. A reason is required."""
    require_numbering_admin(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    expected_revision = _whole(expected_revision, "expected_revision")
    if number_prefix is not None and not isinstance(number_prefix, str):
        raise ValidationError({"number_prefix": PREFIX_FORMAT})
    _read_committed()
    with holding(actor) as current:
        current = _check_role(current, require_numbering_admin)
        ensure_settings_row()
        row = AccessionSettings.objects.select_for_update().get(pk=SETTINGS_ID)
        if row.revision != expected_revision:
            raise ValidationError("The numbering changed. Reload and review the current prefix.")
        prefix = normalise_prefix(number_prefix)
        if not re.fullmatch(PREFIX_PATTERN, prefix):
            raise ValidationError({"number_prefix": PREFIX_FORMAT})
        if prefix == row.number_prefix:
            raise ValidationError(NO_CHANGE)
        before = {"number_prefix": row.number_prefix}
        row.number_prefix = prefix
        row.revision += 1
        row.save(update_fields=["number_prefix", "revision"])
        record_event(
            actor=current,
            action="accession_numbering.updated",
            obj=row,
            before=before,
            after={"number_prefix": row.number_prefix},
            reason=reason,
        )
        return row
