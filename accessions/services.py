"""Receiving, correcting and cancelling accessions, and setting the number prefix. Each change
holds the acting account, checks its role on that reading, locks what it decides from, rechecks
the record's revision and records an attributed audit event in the same transaction.

Lock order of a receipt, fitted into the one animals.services documents: the acting account
(accounts.acting.holding, so animals.services.create_animal reuses the reading); each
organization's identifier lock (animals.services.hold_identifiers) for the new animals that carry
identifiers, by organization id; the submitting, owner and bill-to organizations FOR SHARE; the
submitting site and veterinarian FOR SHARE; the chosen animals FOR SHARE; the numbering settings
FOR SHARE; the accession counter (accessions.numbering.take_number); then each new animal through
create_animal (its species and breed FOR SHARE, its row, its identifiers, the animal counter).
The two counters are taken in the order of their tables' names (core.numbering): the accession
counter, then the animal counter.

A correction or a cancellation takes the acting account, the organizations, site and
veterinarian it decides from FOR SHARE, then the accession FOR UPDATE, then its subjects.

The submitting veterinarian's licence number and the owner's name are a person's details: the
change history records that they were given or changed, never their values.
"""

import datetime

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accounts.acting import holding
from accounts.roles import effective_roles
from animals.models import PRACTICE_TYPES, Animal
from animals.services import DuplicateIdentifier, create_animal, hold_identifiers
from animals.vocabulary import Age
from core.audit import record_event, snapshot
from core.constraints import save_unique
from jobs.locks import share_lock

from .models import Accession, AccessionSettings, Status, Subject
from .numbering import PREFIX_PATTERN, SETTINGS_ID, take_number
from .permissions import require_numbering_admin, require_receiver

# The details a receipt records and a correction may change. The number and the submitting
# organization never change.
DETAIL_FIELDS = (
    "submitter_site",
    "veterinarian",
    "veterinarian_licence",
    "owner",
    "owner_name",
    "bill_to",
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
ALREADY_CANCELLED = "This accession is already cancelled."
NO_ANIMALS = "Choose at least one animal, or record a new one."
SUBMITTER_INACTIVE = (
    "This organization is inactive. Reactivate it before receiving its submissions."
)
INACTIVE_ORGANIZATION = "Choose an active organization."
SITE_NOT_OFFERED = "Choose an active site of the submitting organization."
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
PREFIX_FORMAT = "Use up to four capital letters A to Z."


class NewAnimalError(ValidationError):
    """A new animal of the receipt (`index`, from 0, in the order given) was refused; the
    message dict is animals.services.create_animal's."""

    def __init__(self, index, error):
        self.index = index
        self.error = error
        super().__init__(error.error_dict if hasattr(error, "error_dict") else error.messages)


def _reason(reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required."})
    return reason


def _check_role(current, require):
    if current is None:
        raise PermissionDenied("Your role does not permit this action.")
    require(current)
    return current


def _audited(accession, *, subjects=None):
    """What the history keeps of an accession: its details, number and status, without the
    veterinarian's licence number and the owner's name, of which it keeps only whether they are
    given."""
    state = snapshot(accession)
    for name in PERSONAL_FIELDS:
        state.pop(name, None)
        state[f"{name}_given"] = bool(getattr(accession, name))
    state["number"] = accession.number
    state["status"] = accession.status
    if subjects is not None:
        state["animals"] = [subject.animal.number for subject in subjects]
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


def _check_details(accession, *, stored=None):
    """Check the details of `accession` (new, or changed from `stored`, its snapshot), after
    stripping what people typed. Holds the organizations, site and veterinarian FOR SHARE.
    Raises ValidationError with every problem found."""
    from clients.models import ClientContact, ClientSite

    for name in TEXT_FIELDS:
        setattr(accession, name, (getattr(accession, name) or "").strip())
    if accession.received_at is not None and timezone.is_aware(accession.received_at):
        # As the database gives it back, so an unchanged time compares equal to the stored one.
        accession.received_at = accession.received_at.astimezone(datetime.UTC)
    stored = stored or {}
    if accession.owner_id == accession.submitter_id:
        accession.owner = None  # the submitter owns its animals: no owner organization to name
    errors = _held_clients(accession, stored=stored)
    share_lock(ClientSite, [accession.submitter_site_id])
    share_lock(ClientContact, [accession.veterinarian_id])
    if accession.submitter_site_id is not None:
        site = ClientSite.objects.filter(pk=accession.submitter_site_id).first()
        offered = site is not None and site.client_id == accession.submitter_id
        if offered and site.pk != stored.get("submitter_site"):
            offered = site.is_active
        if not offered:
            errors["submitter_site"] = SITE_NOT_OFFERED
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
        from accounts.models import User

        receiver = User.objects.filter(pk=accession.received_by_id).first()
        if receiver is None or not effective_roles(receiver):
            errors["received_by"] = RECEIVER_NOT_STAFF
    now = timezone.now()
    if accession.received_at is not None:
        if accession.received_at > now:
            errors["received_at"] = RECEIVED_IN_FUTURE
        if accession.collected_on is not None and accession.collected_on > timezone.localdate(
            accession.received_at
        ):
            errors.setdefault("collected_on", COLLECTED_AFTER_RECEIPT)
    if accession.collected_on is not None and accession.collected_on > timezone.localdate(now):
        errors["collected_on"] = IN_FUTURE
    limit = Accession._meta.get_field("history").max_length
    if len(accession.history) > limit:  # a TextField's limit is the form's, so check it here
        errors["history"] = f"Keep the history to {limit} characters."
    try:
        accession.full_clean(
            exclude=["submitter", "owner", "bill_to", "submitter_site", "veterinarian", *errors],
            validate_constraints=False,
        )
    except ValidationError as exc:
        for name, messages in exc.message_dict.items():
            errors.setdefault(name, messages)
    if errors:
        raise ValidationError(errors)


def _age_copy(animal, collected_on):
    """(age_days, age_estimated, age_text) of `animal` on `collected_on`, from its record."""
    age = animal.age_at(collected_on)
    if age is None:
        return None, False, ""
    return age.days, age.estimated, age.describe()


def _collected_before_birth(animal, collected_on):
    return animal.birth_date is not None and collected_on < animal.birth_date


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
        if _collected_before_birth(animal, accession.collected_on):
            raise ValidationError(
                {
                    "collected_on": f"{animal.label} ({animal.number}) was born on "
                    f"{animal.birth_date:%Y-%m-%d}, after this collection date."
                }
            )
        animals.append(animal)
    return animals


def _new_animal_details(row, accession):
    """The details animals.services.create_animal takes for new animal `row` of the receipt:
    an estimated age without its day is the age on the collection date, and a practice's new
    patient carries the owner's name the accession gives."""
    details = {name: value for name, value in row.items() if name not in ("client_id",)}
    details.pop("identifiers", None)
    if details.get("estimated_age_value") is not None and not details.get("estimated_age_given_on"):
        details["estimated_age_given_on"] = accession.collected_on
    return details


@transaction.atomic
def receive_accession(
    *,
    actor,
    submitter_id,
    animals=(),
    new_animals=(),
    confirm_duplicates=False,
    **details,
):
    """Receive a submission from organization `submitter_id`: number it, record `details`
    (DETAIL_FIELDS), and put its animals on it: `animals`, ids of animals of the submitter or of
    the owner organization, and `new_animals`, each a dict of animals.services.create_animal's
    details with `client_id` (the submitter or the owner organization) and `identifiers`
    ((scheme, value) pairs), recorded here. Returns the accession.

    `received_by` defaults to the acting account and `received_at` to now. A new animal's
    refusal raises NewAnimalError naming it; an identifier another animal of its organization
    holds raises animals.services.DuplicateIdentifier unless `confirm_duplicates`."""
    require_receiver(actor)  # who asks, before anything is locked
    with holding(actor) as current:
        current = _check_role(current, require_receiver)
        rows = [dict(row) for row in new_animals]
        for client_id in sorted(
            {row["client_id"] for row in rows if row.get("identifiers")}, key=int
        ):
            hold_identifiers(client_id)
        values = {name: details[name] for name in DETAIL_FIELDS if name in details}
        values.setdefault("received_at", timezone.now())
        if values.get("received_by") is None and values.get("received_by_id") is None:
            values["received_by"] = current
        accession = Accession(submitter_id=submitter_id, created_by=current, **values)
        if not accession.bill_to_id:
            accession.bill_to_id = submitter_id
        _check_details(accession)
        owners = {accession.submitter_id, accession.owner_id}
        errors = {}
        for index, row in enumerate(rows):
            if row.get("client_id") not in owners:
                raise NewAnimalError(index, ValidationError({"client": ANIMAL_NOT_OFFERED}))
        chosen = list(dict.fromkeys(getattr(animal, "pk", animal) for animal in animals))
        if not chosen and not rows:
            errors["animals"] = NO_ANIMALS
        if errors:
            raise ValidationError(errors)
        existing = _held_animals(chosen, accession)
        accession.year, accession.sequence, accession.number = take_number(accession.received_at)
        save_unique(accession)
        recorded = []
        for index, row in enumerate(rows):
            details_row = _new_animal_details(row, accession)
            client = accession.submitter if row["client_id"] == submitter_id else accession.owner
            if (
                accession.owner_name
                and not details_row.get("owner_name")
                and client.organization_type in PRACTICE_TYPES
            ):
                details_row["owner_name"] = accession.owner_name
            try:
                animal = create_animal(
                    actor=current,
                    client_id=row["client_id"],
                    identifiers=row.get("identifiers") or (),
                    confirm_duplicates=confirm_duplicates,
                    reason=f"Recorded on receipt of accession {accession.number}",
                    **details_row,
                )
            except DuplicateIdentifier:
                raise
            except ValidationError as exc:
                raise NewAnimalError(index, exc) from exc
            if _collected_before_birth(animal, accession.collected_on):
                raise NewAnimalError(
                    index,
                    ValidationError(
                        {"birth_date": "The date of birth follows the collection date."}
                    ),
                )
            recorded.append(animal)
        subjects = []
        for sequence, animal in enumerate([*existing, *recorded], start=1):
            days, estimated, text = _age_copy(animal, accession.collected_on)
            subject = Subject(
                accession=accession,
                sequence=sequence,
                animal=animal,
                species_id=animal.species_id,
                breed_id=animal.breed_id,
                breed_text=animal.breed_text,
                sex=animal.sex,
                age_days=days,
                age_estimated=estimated,
                age_text=text,
            )
            save_unique(subject)
            subjects.append(subject)
        record_event(
            actor=current,
            action="accession.received",
            obj=accession,
            after=_audited(accession, subjects=subjects),
        )
        return accession


def _shifted(subject, days):
    """`subject`'s copied age moved by `days` (a corrected collection date): None once the
    move takes it before the animal's start."""
    if subject.age_days is None:
        return
    moved = subject.age_days + days
    if moved < 0:
        subject.age_days, subject.age_estimated, subject.age_text = None, False, ""
        return
    subject.age_days = moved
    subject.age_text = Age(moved, subject.age_estimated).describe()


@transaction.atomic
def correct_accession(*, actor, accession_id, expected_revision, reason, **changes):
    """Correct an accession's details (DETAIL_FIELDS) with a reason. The number, the submitting
    organization and the animals never change; a corrected collection date moves each animal's
    copied age by the same number of days. The history keeps every earlier value, except the
    licence number and the owner's name, of which it records that they changed."""
    require_receiver(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    with holding(actor) as current:
        current = _check_role(current, require_receiver)
        found = Accession.objects.filter(pk=accession_id).values("revision", "status").get()
        if found["revision"] != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        if found["status"] == Status.CANCELLED:
            raise ValidationError(CANCELLED)
        accession = Accession.objects.get(pk=accession_id)
        stored = snapshot(accession)
        for name in DETAIL_FIELDS:
            if name in changes:
                setattr(accession, name, changes[name])
        _check_details(accession, stored=stored)
        locked = Accession.objects.select_for_update().get(pk=accession_id)
        if locked.revision != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        if locked.status == Status.CANCELLED:
            raise ValidationError(CANCELLED)
        if snapshot(accession) == stored:
            raise ValidationError(NO_CHANGE)
        subjects = list(
            Subject.objects.select_for_update(of=("self",))
            .filter(accession_id=accession_id)
            .select_related("animal")
            .order_by("sequence")
        )
        if accession.owner_id != locked.owner_id:
            owners = {accession.submitter_id, accession.owner_id}
            if any(subject.animal.client_id not in owners for subject in subjects):
                raise ValidationError({"owner": OWNER_KEEPS_ANIMALS})
        moved_by = (accession.collected_on - locked.collected_on).days
        if moved_by:
            for subject in subjects:
                if _collected_before_birth(subject.animal, accession.collected_on):
                    raise ValidationError(
                        {
                            "collected_on": f"{subject.animal.label} ({subject.animal.number}) "
                            f"was born on {subject.animal.birth_date:%Y-%m-%d}, after this "
                            "collection date."
                        }
                    )
        before = _audited(locked)
        accession.revision = locked.revision + 1
        save_unique(accession)
        after = _audited(accession)
        for name in PERSONAL_FIELDS:
            if getattr(accession, name) != getattr(locked, name):
                after[f"{name}_changed"] = True
        if moved_by:
            for subject in subjects:
                _shifted(subject, moved_by)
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
        return accession


@transaction.atomic
def cancel_accession(*, actor, accession_id, expected_revision, reason):
    """Cancel an accession with a reason: it keeps its number, which is never given again, and
    every detail, and is not changed after."""
    require_receiver(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    with holding(actor) as current:
        current = _check_role(current, require_receiver)
        accession = Accession.objects.select_for_update().get(pk=accession_id)
        if accession.revision != expected_revision:
            raise ValidationError(ACCESSION_CHANGED)
        if accession.status == Status.CANCELLED:
            raise ValidationError(ALREADY_CANCELLED)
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
    import re

    require_numbering_admin(actor)  # who asks, before the reason and before anything is locked
    reason = _reason(reason)
    with holding(actor) as current:
        current = _check_role(current, require_numbering_admin)
        table = connection.ops.quote_name(AccessionSettings._meta.db_table)
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {table} (id, number_prefix, revision) VALUES (%s, '', 1) "
                "ON CONFLICT (id) DO NOTHING",
                [SETTINGS_ID],
            )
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
