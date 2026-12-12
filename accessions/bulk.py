"""An all-or-nothing receipt. Preview and commit each execute the same domain services.

The preview token carries only a nonce and digests. It cannot give back an identity, authorize
a different actor, or stand in for checking a changed submission against the current register.
"""

import datetime
import hashlib
import json
import uuid
from dataclasses import dataclass

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction

from animals.models import Species
from catalog.models import SpecimenType, Test
from clients.models import Client, ClientContact, ClientSite
from core.audit import record_event
from jobs.locks import share_lock

from . import services
from .animal_records import hold_animal_identifiers
from .bulk_models import BulkReceipt, BulkRow
from .bulk_rows import MAX_TESTS, AnimalRow, normalize, parse, resolve
from .order_permissions import require_orderer
from .orders import order_tests
from .permissions import require_receiver
from .specimen_models import Decision
from .specimen_permissions import require_specimen_recorder
from .specimens import add_specimen

PREVIEW_SALT = "accessions.many-animals.preview"
LIFETIME = 15 * 60
STALE = "The submission or a record changed. Check the details and preview all rows again."
EXPIRED = "This preview is missing, invalid or older than 15 minutes. Preview all rows again."
REPLAY = "This submission has already been received. Check the Accessions list."
ACCEPT = "Confirm that every specimen was accepted without a deviation."


@dataclass(frozen=True)
class Submission:
    """Typed details use receipt field names and integer ids for all named records."""

    submitter: int
    details: dict
    species: int
    species_revision: int
    specimen_type: int
    type_revision: int
    type_shown: str
    coolant_state: str
    decision: str
    tests: dict[int, int]  # Test id to the revision number shown
    requested_by: str
    text: str
    nonce: uuid.UUID


@dataclass(frozen=True)
class Preview:
    rows: list[AnimalRow]
    token: str

    @property
    def refused(self):
        return sum(bool(row.errors) for row in self.rows)


def _digest(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _verify(token, actor, given):
    try:
        claim = signing.loads(token, salt=PREVIEW_SALT, max_age=LIFETIME)
    except signing.BadSignature as exc:
        raise ValidationError(EXPIRED) from exc
    if claim["actor"] != actor.pk or claim["input"] != given:
        raise ValidationError(STALE)
    return claim["records"]


def _validate(data):
    if not isinstance(data, Submission) or not isinstance(data.nonce, uuid.UUID):
        raise ValidationError(EXPIRED)
    if data.decision != Decision.ACCEPTED:
        raise ValidationError({"decision": ACCEPT})
    if not isinstance(data.tests, dict) or not 1 <= len(data.tests) <= MAX_TESTS:
        raise ValidationError({"tests": f"Choose one to {MAX_TESTS} tests."})
    if not isinstance(data.details, dict) or data.details.keys() - {
        *services.DETAIL_FIELDS,
        "premises_shown",
    }:
        raise ValidationError("Check the receipt details.")
    if type(data.details.get("collected_on")) is not datetime.date or not isinstance(
        data.details.get("received_at"), datetime.datetime
    ):
        raise ValidationError("Give the collection day and receipt time.")
    for value in (
        data.submitter,
        data.species,
        data.species_revision,
        data.specimen_type,
        data.type_revision,
        *data.tests,
        *data.tests.values(),
        *(
            data.details.get(key)
            for key in (*services.RECORD_FIELDS, "received_by")
            if data.details.get(key) is not None
        ),
    ):
        if type(value) is not int or not 0 < value <= 2**63 - 1:
            raise ValidationError("Choose a record from the list.")


def _resolve(data, rows):
    parties = {data.submitter}
    if data.details.get("owner"):
        parties.add(data.details["owner"])
    # Every receipt takes the same identifier lock even if no row creates a new animal.
    # Concurrent attempts to redeem a single token therefore check its use in turn.
    hold_animal_identifiers(parties)
    if BulkReceipt.objects.filter(nonce=data.nonce).exists():
        raise ValidationError(REPLAY)
    records = []
    for model, keys in (
        (Client, [*parties, data.details.get("bill_to")]),
        (ClientSite, [data.details.get("submitter_site"), data.details.get("collection_premises")]),
        (ClientContact, [data.details.get("veterinarian")]),
    ):
        held = share_lock(model, keys)
        records.extend(
            model.objects.filter(pk__in=held).order_by("pk").values_list("pk", "revision")
        )
    share_lock(Species, [data.species])
    species = Species.objects.filter(
        pk=data.species, is_active=True, revision=data.species_revision
    ).first()
    if species is None:
        raise ValidationError({"species": STALE})
    resolve(rows, parties, species, data.details["collected_on"])
    records.extend(
        [
            animal.pk,
            animal.revision,
            animal.client_id,
            animal.number,
            animal.name,
            animal.species_id,
            animal.breed_id,
            animal.breed_text,
            animal.sex,
            animal.birth_date,
            animal.estimated_age_value,
            animal.estimated_age_unit,
            animal.estimated_age_given_on,
            row.matches,
        ]
        for row in rows
        if (animal := row.animal) is not None
    )
    return species, _digest(records)


def _receive(actor, data, rows, species):
    existing = [r.animal.pk for r in rows if not r.is_tube]
    client = data.details.get("owner") or data.submitter
    new = [r for r in rows if r.is_tube]
    old_indexes, new_indexes = iter(range(len(existing))), iter(range(len(existing), len(rows)))
    try:
        return services.receive_accession(
            actor=actor,
            submitter_id=data.submitter,
            animals=existing,
            new_animals=[r.new_animal(client, species) for r in new],
            animal_order=[next(new_indexes if r.is_tube else old_indexes) for r in rows],
            **data.details,
        )
    except services.NewAnimalError as exc:
        new[exc.index].errors.extend(exc.messages)
        return None


def _record(actor, data, rows, accession, digest):
    # Hold tests before the specimen type, following the catalog lock order. The ordinary
    # services still check active status, eligibility, wording and test revisions themselves.
    share_lock(Test, data.tests)
    share_lock(SpecimenType, [data.specimen_type])
    if not SpecimenType.objects.filter(pk=data.specimen_type, revision=data.type_revision).exists():
        raise ValidationError({"specimen_type": STALE})
    receipt = BulkReceipt.objects.create(
        accession=accession, nonce=data.nonce, source_sha256=digest, row_count=len(rows)
    )
    orders, links = [], []
    for row, subject in zip(rows, accession.subjects.order_by("sequence"), strict=True):
        try:
            # Refusing one row should still tell the operator about the remaining rows.
            with transaction.atomic():
                specimen = add_specimen(
                    actor=actor,
                    accession_id=accession.pk,
                    subject=subject,
                    specimen_type=data.specimen_type,
                    type_shown=data.type_shown,
                    coolant_state=data.coolant_state,
                    decision=data.decision,
                )
                placed = order_tests(
                    actor=actor,
                    specimen_id=specimen.pk,
                    expected_revision=specimen.revision,
                    tests=list(data.tests),
                    revisions_shown=data.tests,
                    priority=accession.priority,
                    requested_by=data.requested_by,
                )
                links.append(
                    BulkRow(
                        receipt=receipt,
                        subject=subject,
                        specimen=specimen,
                        is_tube=row.is_tube,
                        reference=row.reference,
                        reference_key=row.key,
                    )
                )
                orders.extend(order.pk for order in placed)
        except ValidationError as exc:
            row.errors.extend(exc.messages)
    if not any(r.errors for r in rows):
        # After a refused row the next successful specimen can reuse its sequence.
        # Only complete submissions have a one-to-one sequence to seal in the register.
        BulkRow.objects.bulk_create(links)
        record_event(
            actor=actor,
            action="accession.animals_imported",
            obj=accession,
            after={"rows": len(rows), "orders": orders, "source_sha256": digest},
        )


@transaction.atomic
def _run(actor, data, *, token=None):
    require_receiver(actor)
    _validate(data)
    services._read_committed()
    text = normalize(data.text)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    given = _digest({**vars(data), "text": digest})
    previewing = token is None
    if not previewing:
        _verify(token, actor, given)
    rows = parse(text)
    with services._holding_accounts(actor, data.details.get("received_by")) as (current, _):
        services._check_role(current, require_receiver)
        require_specimen_recorder(current)
        require_orderer(current)
        species, records = _resolve(data, rows)
        if not previewing and (
            _verify(token, current, given) != records or any(row.errors for row in rows)
        ):
            raise ValidationError(STALE)
        accepted = [row for row in rows if not row.errors]
        if accepted and (accession := _receive(current, data, accepted, species)):
            _record(current, data, accepted, accession, digest)
        if previewing:
            transaction.set_rollback(True)
            signed = ""
            if not any(row.errors for row in rows):
                signed = signing.dumps(
                    {"actor": current.pk, "input": given, "records": records}, salt=PREVIEW_SALT
                )
            return Preview(rows, signed)
        if errors := [f"Line {row.line} — {error}" for row in rows for error in row.errors]:
            raise ValidationError(errors)
        _verify(token, current, given)  # the final locks may have waited
        return accession


def preview(*, actor, submission):
    return _run(actor, submission)


def commit(*, actor, submission, token):
    if not isinstance(token, str) or not token:
        raise ValidationError(EXPIRED)
    return _run(actor, submission, token=token)
