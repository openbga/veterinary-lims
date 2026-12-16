"""Atomic history, PostgreSQL guards and overlapping transfers using real authenticated requests."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client

from accessions.services import cancel_accession
from core import signoffs
from core.audit import record_event
from core.models import AuditEvent, SignOff, SignOffMeaning
from custody import services
from custody.chain import STALE, facts, read_chains
from custody.models import CustodyEvent, LegalCase

from .examples import handover, moment, signed, transfer, url

pytestmark = [pytest.mark.django_db, pytest.mark.confirmation]


def test_database_refuses_changes_to_case_entry_and_signature(client, marked, cs, specimen):
    client.force_login(cs)
    event = signed(client, url("record", marked, specimen))
    for record, values in (
        (marked, {"marked_name": "Changed"}),
        (event, {"handed_by": "Rewritten"}),
        (event.signature, {"signer_name": "Rewritten"}),
    ):
        rows = type(record).objects.filter(pk=record.pk)
        with (
            pytest.raises(DatabaseError, match="cannot be updated or deleted"),
            transaction.atomic(),
        ):
            rows.update(**values)
        with (
            pytest.raises(DatabaseError, match="cannot be updated or deleted"),
            transaction.atomic(),
        ):
            rows._raw_delete(rows.db)
    assert LegalCase.objects.count() == CustodyEvent.objects.count() == SignOff.objects.count() == 1


@pytest.mark.parametrize("failure", ["signature", "audit"])
def test_rollback_consumes_no_entry_number_or_signature(
    client, marked, cs, specimen, monkeypatch, failure
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    data = transfer(client, path)

    def fail(**kwargs):
        raise DatabaseError("Simulated write failure")

    with monkeypatch.context() as patch:
        if failure == "signature":
            patch.setattr(signoffs, "sign", fail)
        else:
            patch.setattr(services, "record_event", fail)
        with pytest.raises(DatabaseError, match="Simulated write failure"):
            client.post(path, data)
    assert not CustodyEvent.objects.exists()
    assert not SignOff.objects.exists()
    assert not AuditEvent.objects.filter(action="custody.recorded").exists()
    assert client.post(path, data).status_code == 302
    assert CustodyEvent.objects.get().number == 1


def test_postgres_checks_accession_specimen_links_sequence_and_signature(
    client, marked, cs, specimen, receive, rex
):
    client.force_login(cs)
    event = signed(client, url("record", marked, specimen))
    other = receive(animals=[rex])
    other_case = services.mark_case(
        actor=cs, accession_id=other.pk, shown=services.claim(cs, other)
    )
    fields = {
        "number": 2,
        "transfer": 2,
        "handed_by": event.handed_to,
        "handed_to": "Sam Example",
        "occurred_at": event.occurred_at,
        "seal": "EX-35",
        "recorded_by": cs,
        "specimen": specimen,
        "signature": event.signature,
        "case": marked,
    }
    for change, message in (
        ({"case": other_case}, "specimen of a legal case"),
        ({"number": 5}, "numbered in order"),
        ({"transfer": 3}, "Transfers are numbered in order"),
        ({"handed_by": "Different Example"}, "prior transfer"),
        (
            {
                "transfer": 1,
                "corrects": event,
                "handed_to": event.handed_to,
                "handed_by": event.handed_by,
                "seal": event.seal,
                "reason": "No change",
            },
            "current entry",
        ),
        ({}, "own signature"),
    ):
        with pytest.raises(DatabaseError, match=message), transaction.atomic():
            CustodyEvent.objects.create(**(fields | change))
    cancel_accession(
        actor=cs,
        accession_id=marked.pk,
        expected_revision=marked.accession.revision,
        reason="Duplicate",
    )
    with pytest.raises(DatabaseError, match="open accession"), transaction.atomic():
        CustodyEvent.objects.create(**fields)


def signed_correction(case, specimen, actor, target, **changes):
    """Insert a correction of `target`, signed as the service signs it, without its checks."""
    latest = (
        CustodyEvent.objects.filter(specimen=specimen)
        .select_related("signature")
        .order_by("-number")
        .first()
    )
    event = CustodyEvent(
        case=case,
        specimen=specimen,
        number=latest.number + 1,
        transfer=target.transfer,
        corrects=target,
        handed_by=target.handed_by,
        handed_to=target.handed_to,
        occurred_at=target.occurred_at,
        seal=target.seal,
        reason="Misspelled the recipient",
        recorded_by=actor,
    )
    for name, value in changes.items():
        setattr(event, name, value)
    with connection.cursor() as cursor:
        cursor.execute("SELECT nextval(pg_get_serial_sequence('custody_custodyevent', 'id'))")
        event.pk = cursor.fetchone()[0]
    event.signature = signoffs.sign(
        signer=actor,
        meaning=SignOffMeaning.APPROVED,
        record_type="custody.custodyevent",
        record_id=event.pk,
        facts=facts(case.accession, specimen, event, latest.signature.checksum),
    )
    event.save(force_insert=True)
    return event


def test_postgres_refuses_a_lone_correction_that_breaks_the_chain_at_commit(
    client, marked, cs, specimen
):
    client.force_login(cs)
    path = url("record", marked, specimen)
    first = signed(client, path, handed_to="Lee Exmple")
    second = signed(
        client, path, handed_by="Lee Exmple", handed_to="Jo Example", occurred_at=moment(hour=12)
    )
    renamed = {"handed_to": "Lee Example"}
    # Accepted when inserted, refused when the transaction commits.
    with (
        pytest.raises(DatabaseError, match="following transfer naming another party"),
        transaction.atomic(),
    ):
        signed_correction(marked, specimen, cs, first, **renamed)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS custody_handover IMMEDIATE")
    # Half of a handover correction is followed at once by the correction of the next transfer.
    with (
        pytest.raises(DatabaseError, match="corrects the following transfer next"),
        transaction.atomic(),
    ):
        signed_correction(marked, specimen, cs, first, **renamed)
        CustodyEvent.objects.create(
            case=marked,
            specimen=specimen,
            number=4,
            transfer=3,
            handed_by=second.handed_to,
            handed_to="Sam Example",
            occurred_at=second.occurred_at,
            seal="EX-35",
            recorded_by=cs,
            signature=second.signature,
        )
    # Both halves, inserted together, agree when the transaction commits.
    with transaction.atomic():
        third = signed_correction(marked, specimen, cs, first, **renamed)
        signed_correction(marked, specimen, cs, second, handed_by=third.handed_to)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS custody_handover IMMEDIATE")
    chain = read_chains(marked.accession, specimen)[specimen.pk]
    assert [entry.handed_to for entry in chain.transfers.values()] == ["Lee Example", "Jo Example"]
    assert CustodyEvent.objects.count() == 4


@pytest.mark.django_db(transaction=True)
def test_competing_signers_have_one_commit_and_one_stale_form(
    marked, specimen, cs, tech, monkeypatch
):
    # Both requests passed their password checks before either reaches the accession lock.
    gate = Barrier(2, timeout=20)
    lock = services._accession

    def together(pk):
        gate.wait()
        return lock(pk)

    monkeypatch.setattr(services, "_accession", together)
    path = url("record", marked, specimen)
    requests = []
    for user in (cs, tech):
        client = Client()
        client.force_login(user)
        requests.append((client, transfer(client, path)))

    def send(args):
        try:
            client, data = args
            return client.post(path, data)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        responses = sorted(pool.map(send, requests), key=lambda answer: answer.status_code)
    assert [result.status_code for result in responses] == [200, 302]
    assert STALE in responses[0].content.decode()
    assert SignOff.objects.count() == CustodyEvent.objects.count() == 1
    assert AuditEvent.objects.filter(action="custody.recorded").count() == 1


@pytest.mark.django_db(transaction=True)
def test_migration_refuses_reverse_while_case_exists(marked):
    executor = MigrationExecutor(connection)
    with pytest.raises(DatabaseError, match="Custody records or their history exist"):
        executor.migrate([("custody", None)])
    assert ("custody", "0001_legal_cases") in MigrationExecutor(
        connection
    ).loader.applied_migrations
    assert LegalCase.objects.get().pk == marked.pk


@pytest.mark.django_db(transaction=True)
def test_history_alone_blocks_custody_rollback(cs):
    with transaction.atomic():
        note = record_event(actor=cs, action="custody.marked", obj=LegalCase(pk=99_999))
    assert not LegalCase.objects.exists() and not CustodyEvent.objects.exists()
    with pytest.raises(DatabaseError, match="Custody records or their history exist"):
        MigrationExecutor(connection).migrate([("custody", None)])
    assert ("custody", "0001_legal_cases") in MigrationExecutor(
        connection
    ).loader.applied_migrations
    assert AuditEvent.objects.get(pk=note.pk).object_id == "99999"


@pytest.mark.django_db(transaction=True)
def test_a_handover_correction_and_a_new_transfer_race_to_one_commit(
    marked, specimen, cs, sup, monkeypatch
):
    setup = Client()
    setup.force_login(cs)
    record = url("record", marked, specimen)
    first = signed(setup, record, handed_to="Lee Exmple")
    signed(
        setup, record, handed_by="Lee Exmple", handed_to="Jo Example", occurred_at=moment(hour=12)
    )
    gate = Barrier(2, timeout=20)
    lock = services._accession

    def together(pk):
        gate.wait()
        return lock(pk)

    renaming, recording = Client(), Client()
    renaming.force_login(cs)
    recording.force_login(sup)
    path = url("handover", marked, specimen, first)
    requests = [
        (renaming, path, handover(renaming, path)),
        (
            recording,
            record,
            transfer(
                recording,
                record,
                handed_by="Jo Example",
                handed_to="Sam Example",
                occurred_at=moment(hour=14),
            ),
        ),
    ]
    monkeypatch.setattr(services, "_accession", together)

    def send(args):
        try:
            client, target, data = args
            return client.post(target, data)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        responses = sorted(pool.map(send, requests), key=lambda answer: answer.status_code)
    assert [result.status_code for result in responses] == [200, 302]
    assert STALE in responses[0].content.decode()
    outcome = (
        CustodyEvent.objects.count(),
        AuditEvent.objects.filter(action="custody.handover_corrected").count(),
        AuditEvent.objects.filter(action="custody.recorded").count(),
    )
    # Either both corrections committed (and the commit-time check accepted them), or the transfer.
    assert outcome in ((4, 2, 2), (3, 0, 3))
    assert SignOff.objects.count() == outcome[0]
    read_chains(marked.accession)
