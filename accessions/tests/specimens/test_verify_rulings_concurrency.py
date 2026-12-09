"""Verify S-02 and S-03 with normal writes on two PostgreSQL connections."""

import datetime
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue, SimpleQueue
from zoneinfo import ZoneInfo

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, connections, transaction

from accessions import specimens
from accessions.days import laboratory_date
from accessions.models import Accession
from accessions.services import correct_accession
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen, correct_specimen
from core.models import AuditEvent

WAIT = 25
LAB_ZONE = ZoneInfo("America/New_York")
OWN_DAY = datetime.date(2024, 7, 14)
ORIGINAL_RECEIPT = datetime.datetime(2024, 7, 15, 22, 30, tzinfo=LAB_ZONE)
EARLIER_RECEIPT = datetime.datetime(2024, 7, 13, 22, 30, tzinfo=LAB_ZONE)
ACCESSION_REASON = "Read the original collection and receipt details again"


@pytest.fixture
def dated_accession(settings, receive, rex):
    settings.TIME_ZONE = LAB_ZONE.key
    return receive(
        animals=[rex], collected_on=datetime.date(2024, 7, 10), received_at=ORIGINAL_RECEIPT
    )


@pytest.fixture(params=["add", "correct"])
def specimen_write(request, dated_accession, cs, serum):
    accession = dated_accession
    add_values = {
        "actor": cs,
        "accession_id": accession.pk,
        "subject": accession.subjects.get().pk,
        "specimen_type": serum.pk,
        "type_shown": serum.name,
        "coolant_state": "cold",
    }
    date_values = {"collected_on": OWN_DAY, "collected_shown": accession.collected_on}
    if request.param == "add":
        return None, lambda: add_specimen(**add_values, **date_values)

    existing = add_specimen(**add_values)

    def change_date():
        return correct_specimen(
            actor=cs,
            specimen_id=existing.pk,
            expected_revision=existing.revision,
            reason="Record the day on the specimen container",
            **date_values,
        )

    return existing, change_date


def correction_events(obj):
    return AuditEvent.objects.filter(
        action=f"{obj._meta.model_name}.corrected",
        object_type=obj._meta.label_lower,
        object_id=str(obj.pk),
    )


def overlap_accession_lock(first_write, second_write):
    started = Queue(maxsize=1)
    statements = SimpleQueue()

    def record_sql(execute, sql, params, many, context):
        statements.put(sql)
        return execute(sql, params, many, context)

    def worker():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                started.put(cursor.fetchone()[0])
            with connection.execute_wrapper(record_sql):
                return second_write()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic(), connection.cursor() as cursor:
            result = first_write()
            cursor.execute("SELECT pg_backend_pid()")
            holding_pid = cursor.fetchone()[0]
            pending = pool.submit(worker)
            waiting_pid = started.get(timeout=WAIT)
            assert waiting_pid != holding_pid
            deadline = time.monotonic() + WAIT
            while time.monotonic() < deadline:
                cursor.execute("SELECT pg_blocking_pids(%s)", [waiting_pid])
                if holding_pid in cursor.fetchone()[0]:
                    # The blocked statement cannot advance until this transaction ends.
                    # Capture it in the worker because pg_stat_activity can truncate the SQL.
                    query = statements.get_nowait()
                    while not statements.empty():
                        query = statements.get_nowait()
                    assert f'FROM "{Accession._meta.db_table}"' in query, query
                    assert "FOR UPDATE" in query, query
                    break
                assert not pending.done(), "The second operation finished without waiting"
                time.sleep(0.02)
            else:
                pytest.fail("PostgreSQL never reported the second operation waiting for the first")
    return result, pending


def correct_dates(actor, accession, **changes):
    return correct_accession(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason=ACCESSION_REASON,
        **changes,
    )


@pytest.mark.django_db(transaction=True)
def test_receipt_change_waits_for_and_names_a_concurrently_recorded_own_date(
    dated_accession, specimen_write, sup
):
    accession = dated_accession
    _existing, write_specimen = specimen_write
    assert EARLIER_RECEIPT.astimezone(datetime.UTC).date() == OWN_DAY
    assert laboratory_date(EARLIER_RECEIPT) < OWN_DAY

    specimen, waiting = overlap_accession_lock(
        write_specimen, lambda: correct_dates(sup, accession, received_at=EARLIER_RECEIPT)
    )
    with pytest.raises(ValidationError) as refused:
        waiting.result(timeout=WAIT)
    message = " ".join(refused.value.message_dict["received_at"])
    assert specimen.code in message and OWN_DAY.isoformat() in message
    accession.refresh_from_db()
    specimen.refresh_from_db()
    assert (accession.received_at, accession.revision) == (ORIGINAL_RECEIPT, 1)
    assert specimen.collected_on == OWN_DAY
    assert not correction_events(accession).exists()


@pytest.mark.django_db(transaction=True)
def test_specimen_write_waits_for_and_uses_a_concurrently_corrected_receipt_day(
    dated_accession, specimen_write, sup
):
    accession = dated_accession
    existing, write_specimen = specimen_write
    _, waiting = overlap_accession_lock(
        lambda: correct_dates(sup, accession, received_at=EARLIER_RECEIPT), write_specimen
    )
    with pytest.raises(ValidationError) as refused:
        waiting.result(timeout=WAIT)
    assert "day the accession was received" in " ".join(refused.value.message_dict["collected_on"])
    accession.refresh_from_db()
    assert (accession.received_at, accession.revision) == (EARLIER_RECEIPT, 2)
    assert correction_events(accession).get().actor_id == sup.pk
    if existing:
        existing.refresh_from_db()
        assert (existing.collected_on, existing.revision) == (None, 1)
        assert not correction_events(existing).exists()
    else:
        assert not Specimen.objects.filter(accession=accession).exists()


@pytest.mark.django_db(transaction=True)
def test_collection_change_clears_own_dates_committed_while_it_waits(
    dated_accession, specimen_write, add, sup
):
    accession = dated_accession
    subject = accession.subjects.get()
    existing, write_specimen = specimen_write
    matches = add(accession_id=accession.pk, subject=subject.pk, collected_on=OWN_DAY)
    different_day = OWN_DAY - datetime.timedelta(days=1)
    keeps = add(accession_id=accession.pk, subject=subject.pk, collected_on=different_day)
    specimen, waiting = overlap_accession_lock(
        write_specimen, lambda: correct_dates(sup, accession, collected_on=OWN_DAY)
    )
    waiting.result(timeout=WAIT)
    accession.refresh_from_db()
    assert (accession.collected_on, accession.revision) == (OWN_DAY, 2)
    assert correction_events(accession).get().actor_id == sup.pk
    for cleared, revision in ((matches, 2), (specimen, 3 if existing else 2)):
        cleared.refresh_from_db()
        assert (cleared.collected_on, cleared.collection_date, cleared.revision) == (
            None,
            OWN_DAY,
            revision,
        )
        event = correction_events(cleared).get(actor=sup)
        assert event.before["collected_on"] == OWN_DAY.isoformat()
        assert event.after["collected_on"] is None
        assert ACCESSION_REASON in event.reason
    keeps.refresh_from_db()
    assert (keeps.collected_on, keeps.revision) == (different_day, 1)
    assert not correction_events(keeps).exists()

    next_date = OWN_DAY - datetime.timedelta(days=2)
    correct_dates(sup, accession, collected_on=next_date)
    for follows in (matches, specimen):
        follows.refresh_from_db()
        assert follows.collection_date == next_date
        assert correction_events(follows).filter(actor=sup).count() == 1
    keeps.refresh_from_db()
    assert keeps.collection_date == different_day


@pytest.mark.django_db(transaction=True)
def test_specimen_correction_rechecks_revision_after_accession_clears_its_own_date(
    dated_accession, add, cs, sup
):
    accession = dated_accession
    specimen = add(
        accession_id=accession.pk, subject=accession.subjects.get().pk, collected_on=OWN_DAY
    )

    def change_containers():
        return correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            containers=2,
            reason="Correct the container count",
        )

    _, waiting = overlap_accession_lock(
        lambda: correct_dates(sup, accession, collected_on=OWN_DAY), change_containers
    )
    with pytest.raises(ValidationError, match="This specimen changed"):
        waiting.result(timeout=WAIT)
    specimen.refresh_from_db()
    assert (
        specimen.collected_on,
        specimen.collection_date,
        specimen.containers,
        specimen.revision,
    ) == (None, OWN_DAY, 1, 2)
    assert correction_events(specimen).get().actor_id == sup.pk


@pytest.mark.django_db
def test_specimen_audit_failure_rolls_back_the_whole_accession_date_correction(
    dated_accession, add, sup, monkeypatch
):
    accession = dated_accession
    subject = accession.subjects.get()
    first, second = [
        add(accession_id=accession.pk, subject=subject.pk, collected_on=OWN_DAY) for _ in range(2)
    ]
    real_audit = specimens.record_event
    observed = []

    def fail_on_second_specimen(**event):
        observed.append(event["obj"].pk)
        if event["obj"].pk == second.pk:
            raise RuntimeError("Simulated failure recording the second specimen audit event")
        return real_audit(**event)

    original_date = accession.collected_on
    monkeypatch.setattr(specimens, "record_event", fail_on_second_specimen)
    with pytest.raises(RuntimeError, match="Simulated failure"):
        correct_dates(sup, accession, collected_on=OWN_DAY)

    assert observed == [first.pk, second.pk]
    accession.refresh_from_db()
    assert (accession.collected_on, accession.revision) == (original_date, 1)
    assert not correction_events(accession).exists()
    for specimen in (first, second):
        specimen.refresh_from_db()
        assert (specimen.collected_on, specimen.revision) == (OWN_DAY, 1)
        assert not correction_events(specimen).exists()
