"""Independent review of numbering, transaction boundaries and the reads a receipt depends on."""

import datetime as dt
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import OperationalError, connection, transaction
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import (
    cancel_accession,
    correct_accession,
    update_numbering,
)
from accessions.tests.test_database import other_thread
from animals.models import Animal
from animals.services import create_animal, update_animal
from clients.services import update_client
from core.models import AuditEvent


@pytest.mark.django_db(transaction=True)
def test_aborted_receipt_issues_nothing_and_leaves_no_gap(receive, rex):
    # Ruling H01: a number is issued when the receipt commits. A receipt that rolls back issued
    # nothing: it leaves no accession, subject, event or gap, and no two committed accessions
    # share a number.
    with pytest.raises(RuntimeError, match="undo"):
        with transaction.atomic():
            abandoned = receive(animals=[rex.pk]).number
            raise RuntimeError("undo")
    assert not Accession.objects.exists()
    assert not Subject.objects.exists()
    assert not AuditEvent.objects.filter(action="accession.received").exists()
    assert not AccessionCounter.objects.filter(last__gt=0).exists()
    numbers = [receive(animals=[rex.pk]).number for _ in range(3)]
    assert numbers[0] == abandoned
    assert len(set(Accession.objects.values_list("number", flat=True))) == 3
    assert [int(number.split("-")[1]) for number in numbers] == [1, 2, 3]


@pytest.mark.django_db
def test_boundary_year_uses_laboratory_zone_in_a_utc_worker(settings, receive, rex):
    settings.TIME_ZONE = "America/Los_Angeles"
    # A job can activate UTC while working with external timestamps.
    midnight = dt.datetime(2025, 1, 1, 8, tzinfo=dt.UTC)
    with timezone.override("UTC"):
        records = [
            receive(animals=[rex.pk], collected_on=dt.date(2024, 12, 31), received_at=moment)
            for moment in [midnight - dt.timedelta(microseconds=1), midnight]
        ]
    assert [record.number for record in records] == ["24-000001", "25-000001"]


@pytest.mark.django_db
def test_correcting_receipt_across_years_preserves_both_series(cs, receive, rex):
    moment = dt.datetime(2025, 1, 2, 12, tzinfo=dt.UTC)
    args = dict(animals=[rex.pk], collected_on=dt.date(2024, 12, 29))
    record = receive(**args, received_at=moment)
    corrected = correct_accession(
        actor=cs,
        accession_id=record.pk,
        expected_revision=1,
        reason="Correct day",
        received_at=moment - dt.timedelta(days=3),
    )
    assert corrected.number == "25-000001"
    assert receive(**args, received_at=moment).number == "25-000002"
    assert receive(**args, received_at=corrected.received_at).number == "24-000001"


@pytest.mark.django_db
def test_seven_digit_sequence_flows_through_receipt(receive, rex, today):
    AccessionCounter.objects.create(key=str(today.year), last=999999)
    record = receive(animals=[rex.pk])
    assert record.number == f"{today.year % 100:02}-1000000"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("change", ["first_prefix", "existing_prefix", "receiver_role"])
def test_receipt_holds_each_decision_until_commit(change, cs, make_user, receive, rex):
    admin = make_user("prefix-admin", "admin")
    receiver = make_user("named-receiver", "billing")
    if change == "existing_prefix":
        update_numbering(actor=admin, number_prefix="OLD", expected_revision=1, reason="Set up")
    group = receiver.groups.get()

    def concurrent_change():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '500ms'")
            if change == "receiver_role":
                receiver.groups.remove(group)
            else:
                update_numbering(
                    actor=admin,
                    number_prefix="NEW",
                    reason="New stationery",
                    expected_revision=2 if change == "existing_prefix" else 1,
                )

    with ThreadPoolExecutor(1) as pool, transaction.atomic():
        record = receive(animals=[rex.pk], received_by=receiver)
        assert record.number.startswith("OLD") == (change == "existing_prefix")
        with pytest.raises(OperationalError, match="lock timeout"):
            other_thread(pool, concurrent_change).result(10)


@pytest.mark.django_db(transaction=True)
def test_inline_receipts_with_animal_and_client_services(cs, receive, clinic, dog, rex):
    start = threading.Barrier(5)

    def worker(task):
        start.wait(10)
        for n in range(6):
            label = f"Fixture {task}-{n}"
            details = dict(species=dog, name=label, identifiers=[("ear_tag", label)])
            if task in (0, 1):
                receive(animals=[rex.pk], new_animals=[dict(client_id=clinic.pk, **details)])
            elif task == 2:
                create_animal(actor=cs, client_id=clinic.pk, **details)
            elif task == 3:
                update_animal(
                    actor=cs,
                    animal_id=rex.pk,
                    expected_revision=n + 1,
                    reason="Name correction",
                    name=label,
                )
            else:
                update_client(
                    actor=cs,
                    client_id=clinic.pk,
                    expected_revision=n + 1,
                    reason="Update directory",
                    city=label,
                )

    with ThreadPoolExecutor(5) as pool:
        tasks = [other_thread(pool, lambda task=task: worker(task)) for task in range(5)]
        for task in tasks:
            task.result(60)
    assert Accession.objects.count() == 12
    assert Subject.objects.count() == 24
    assert Animal.objects.count() == 19
    assert AccessionCounter.objects.get().last == 12
    assert AuditEvent.objects.filter(action="accession.received").count() == 12


@pytest.mark.django_db
@pytest.mark.parametrize("operation", ["receipt", "correction", "cancel", "numbering"])
def test_audit_failure_rolls_back_entire_transition(
    operation, monkeypatch, receive, rex, cs, dog, clinic, make_user
):
    record = receive(animals=[rex.pk])
    admin = make_user("admin", "admin")

    def fail(*args, **kwargs):
        raise RuntimeError("Audit unavailable")

    monkeypatch.setattr("accessions.services.record_event", fail)
    with pytest.raises(RuntimeError, match="Audit unavailable"):
        if operation == "receipt":
            receive(new_animals=[{"species": dog, "client_id": clinic.pk}])
        elif operation == "correction":
            correct_accession(
                actor=cs,
                accession_id=record.pk,
                expected_revision=1,
                reason="Correct reference",
                client_reference="Changed",
            )
        elif operation == "cancel":
            cancel_accession(
                actor=cs, accession_id=record.pk, expected_revision=1, reason="Duplicate"
            )
        else:
            update_numbering(
                actor=admin, expected_revision=1, number_prefix="X", reason="Set prefix"
            )
    record.refresh_from_db()
    assert (record.revision, record.status, record.client_reference) == (1, "received", "")
    assert (Animal.objects.count(), Subject.objects.count(), Accession.objects.count()) == (1, 1, 1)
    assert not AccessionSettings.objects.exclude(number_prefix="").exists()
    assert list(AuditEvent.objects.values_list("action", flat=True)) == ["accession.received"]


@pytest.mark.django_db
def test_utc_host_clock_and_lab_local_year_agree_at_new_year(settings, monkeypatch, receive, rex):
    import time

    settings.TIME_ZONE = "America/Los_Angeles"
    try:
        with monkeypatch.context() as env, timezone.override(None):
            env.setenv("TZ", "UTC")
            time.tzset()
            moment = dt.datetime(2025, 1, 1, 7, 59, 59, tzinfo=dt.UTC)
            assert time.localtime(moment.timestamp()).tm_year == 2025
            row = receive(animals=[rex.pk], collected_on=dt.date(2024, 12, 31), received_at=moment)
            assert row.number == "24-000001"
    finally:
        time.tzset()
