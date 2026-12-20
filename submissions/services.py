"""Administrative request and receipt changes.

Hold the actor first. Serialize retries on the form token and conversions on the
request row. On receipt follow the accession service's lock order for identities,
then the catalog's order (panels before tests, then their references). The ordinary
accession and specimen services run under these locks in the same transaction.
"""

import hashlib
import json
from dataclasses import asdict
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from accessions.permissions import require_receiver
from accessions.services import receive_accession
from accessions.specimens import add_specimen
from accounts.acting import holding
from animals.models import Animal, Species
from animals.services import hold_identifiers
from catalog.models import Panel, Section, SpecimenType, Test
from clients.models import Client, ClientSite
from core.audit import record_event
from core.models import Lab
from core.numbering import next_number
from core.preferences import WRITABLE_ISOLATION
from jobs.locks import share_lock

from . import pdf
from .choices import SITE_REQUIRED, Choices, label, record_id
from .comparison import differences
from .declarations import check_rows, clean_text, freeze
from .models import Receipt, RequestCounter, Submission
from .selectors import require_portal, require_sender

ALREADY_RECEIVED = "This request has already been received. Open the request to see the accession."


def _read_committed():
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('transaction_isolation')")
        if cursor.fetchone()[0] not in WRITABLE_ISOLATION:
            raise ValidationError("Requests require READ COMMITTED isolation.")


def _client(choices, data):
    pk = choices.client_id
    share_lock(Client, [pk])
    client = Client.objects.filter(pk=pk, is_active=True).first()
    if client is None:
        raise ValidationError(gettext_noop("The submitting organization is inactive."))
    if data.site:
        share_lock(ClientSite, [record_id(data.site, "site")])
    if choices.receiving:
        ids = [record_id(row.match, "animal") for row in data.animals if row.match]
        share_lock(Animal, ids)
    return client


def _catalog(data):
    panels, tests, species, types = set(), set(), set(), set()
    for animal in data.animals:
        species.add(record_id(animal.species, "species"))
        for specimen in animal.specimens:
            types.add(record_id(specimen.specimen_type, "type"))
            for value in specimen.requested:
                if value.startswith("panel-"):
                    panels.add(record_id(value, "panel"))
                else:
                    tests.add(record_id(value, "test"))
    share_lock(Panel, panels)
    for panel in Panel.objects.filter(pk__in=panels).select_related("current_revision"):
        if panel.current_revision:
            tests.update(panel.current_revision.test_ids)
    share_lock(Test, tests)
    share_lock(Section, Test.objects.filter(pk__in=tests).values_list("section_id", flat=True))
    share_lock(Species, species)
    share_lock(SpecimenType, types)


def _name(account):
    return account.get_full_name() or account.get_username()


@transaction.atomic
def submit_request(*, actor, client_id, token, data):
    """Record a frozen request only. An identical retransmission returns the original."""
    _read_committed()
    with holding(actor) as current:
        require_portal(current)
        if type(client_id) is not int or current.client_id != client_id:
            raise PermissionDenied("Your organization changed. Start a new request.")
        # Read under the account's hold: access that ended or was reset after the form was drawn
        # refuses the request here.
        require_sender(current)
        if not isinstance(token, UUID):
            raise ValidationError(
                gettext_noop("Start a new request to get a valid submission token.")
            )
        check_rows(data, receiving=False)
        fingerprint = hashlib.sha256(json.dumps(asdict(data), default=str).encode()).hexdigest()
        # The first submission has no row to lock. Keep unrelated requests independent.
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"submissions:{token}"],
            )
        previous = Submission.objects.filter(token=token).defer("requisition").first()
        if previous:
            if (previous.submitted_by_id, previous.client_id, previous.declaration["input"]) == (
                current.pk,
                client_id,
                fingerprint,
            ):
                return previous
            raise ValidationError(
                gettext_noop("This form was already submitted. Start a new request.")
            )
        choices = Choices(current)
        # freeze accepts only a site the grant covers now (portal_sites); a site-limited grant
        # must name one.
        if not data.site and not choices.allows_no_site:
            raise ValidationError({"site": SITE_REQUIRED})
        client = _client(choices, data)
        _catalog(data)
        copy = freeze(choices, data)
        copy["input"] = fingerprint
        copy["laboratory"] = Lab.objects.values_list("name", flat=True).first() or "Laboratory"
        submission = Submission(
            token=token,
            submitted_by=current,
            submitted_at=timezone.now(),
            client=client,
            organization=client.name,
            sender=_name(current),
            site_id=copy["site"]["id"] if copy["site"] else None,
            site_name=label(copy["site"]),
            reference=copy["reference"],
            declaration=copy,
            number=f"RQ-{next_number(RequestCounter):06d}",
        )
        submission.requisition = pdf.render(submission)
        submission.save(force_insert=True)
        record_event(
            actor=current,
            action="submission.submitted",
            obj=submission,
            after={"number": submission.number, "client": client.pk, "site": submission.site_id},
        )
        return submission


def _accession(actor, submission, actual, data, route, purpose):
    """receive_accession numbers existing subjects first, then new ones.

    Use the existing animal IDs and the new rows' positions respectively. The
    declaration may interleave both kinds in any order.
    """
    species = Species.objects.in_bulk({row["species"]["id"] for row in actual["animals"]})
    known, new = {}, {}
    for animal in actual["animals"]:
        if "match" in animal:
            known[animal["key"]] = animal["match"]["id"]
        else:
            identifiers = []
            if animal["identifier"]:
                identifiers.append((animal["scheme"], animal["identifier"]))
            new[animal["key"]] = {
                "client_id": submission.client_id,
                "name": animal["name"],
                "species": species[animal["species"]["id"]],
                "identifiers": identifiers,
            }
    accession = receive_accession(
        actor=actor,
        submitter_id=submission.client_id,
        submitter_site=actual["site"]["id"] if actual["site"] else None,
        animals=known.values(),
        new_animals=new.values(),
        client_reference=actual["reference"],
        collected_on=data.collected_on,
        route=route,
        purpose=purpose,
    )
    subjects = list(accession.subjects.select_related("animal").order_by("sequence"))
    by_id = {subject.animal_id: subject for subject in subjects}
    mapped = {key: by_id[pk] for key, pk in known.items()}
    mapped.update(zip(new, subjects[len(known) :], strict=True))
    for row in actual["animals"]:
        subject = mapped[row["key"]]
        row.update(subject=subject.pk, number=subject.animal.number)
        for item in row["specimens"]:
            specimen = add_specimen(
                actor=actor,
                accession_id=accession.pk,
                subject=subject,
                specimen_type=item["type"]["id"],
                type_shown=item["type"]["name"],
                containers=item["containers"],
                coolant_state=item["coolant"],
                container_problems=item["problems"],
            )
            item.update(specimen=specimen.pk, code=specimen.code)
    return accession


@transaction.atomic
def receive_request(*, actor, submission_id, data, route, purpose, reason=""):
    """Compare against the original. All specimens await a separate decision and ordering."""
    _read_committed()
    with holding(actor) as current:
        if current is None:
            raise PermissionDenied
        require_receiver(current)
        if type(submission_id) is not int:
            raise ValidationError("Choose a request.")
        submission = (
            Submission.objects.select_for_update().defer("requisition").get(pk=submission_id)
        )
        if Receipt.objects.filter(submission=submission).exists():
            raise ValidationError(ALREADY_RECEIVED)
        check_rows(data, receiving=True)
        reason = clean_text(reason, 1000)
        hold_identifiers(submission.client_id)
        choices = Choices(current, submission)
        _client(choices, data)
        _catalog(data)
        actual = freeze(choices, data)
        changes = differences(submission.declaration, actual)
        if changes and not reason:
            raise ValidationError({"reason": "Give a reason for the differences from the request."})
        accession = _accession(current, submission, actual, data, route, purpose)
        receipt = Receipt.objects.create(
            submission=submission,
            accession=accession,
            received_by=current,
            receiver=_name(current),
            received_at=accession.received_at,
            actual=actual,
            differences=changes,
            reason=reason,
        )
        record_event(
            actor=current,
            action="submission.received",
            obj=submission,
            reason=reason,
            after={"accession": accession.pk, "differences": len(changes)},
        )
        return receipt
