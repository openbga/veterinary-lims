"""Cross-statement and concurrent checks for the accession review rulings."""

import datetime as dt
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import (
    cancel_accession,
    correct_accession,
    receive_accession,
    update_numbering,
)
from animals.services import update_animal
from core.models import AuditEvent

from .test_database import other_thread
from .test_review_database import add_subject


def change_by(method, table, pk, assignments, args):
    if method == "update":
        sql = f"UPDATE {table} AS t SET {assignments} WHERE t.id = %s"
        params = [*args, pk]
    elif method == "upsert":
        sql = f"""INSERT INTO {table} AS t SELECT * FROM {table} WHERE id = %s
                  ON CONFLICT (id) DO UPDATE SET {assignments}"""
        params = [pk, *args]
    else:
        sql = f"""MERGE INTO {table} AS t USING (VALUES (%s::bigint)) s(id)
                  ON t.id = s.id WHEN MATCHED THEN UPDATE SET {assignments}"""
        params = [pk, *args]
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["update", "upsert", "merge"])
@pytest.mark.parametrize("kind", ["accession", "subject", "settings", "counter"])
def test_ids_remain_fixed_across_statement_forms(receive, rex, method, kind):
    row = receive(animals=[rex.pk])
    record = {
        "accession": row,
        "subject": row.subjects.get(),
        "settings": AccessionSettings.objects.get(),
        "counter": AccessionCounter.objects.get(),
    }[kind]
    with (
        pytest.raises(IntegrityError, match="keeps its id|keeps its accession"),
        transaction.atomic(),
    ):
        change_by(method, record._meta.db_table, record.pk, "id = t.id + 10000", [])
    record.refresh_from_db()


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["update", "upsert", "merge"])
@pytest.mark.parametrize("case", ["reference", "blank", "unicode_blank", "allowed"])
def test_cancel_fields_and_reason_across_statement_forms(cs, receive, rex, method, case):
    row = receive(animals=[rex.pk])
    assignment = (
        "status='cancelled', cancelled_by_id=%s, cancelled_at=now(), "
        "cancel_reason=%s, revision=t.revision+1"
    )
    args = [
        cs.pk,
        {"blank": " \t\n", "unicode_blank": "\u00a0\u2003"}.get(case, "Duplicate submission"),
    ]
    if case == "reference":
        assignment += ", client_reference='Different'"
    if case == "allowed":
        change_by(method, row._meta.db_table, row.pk, assignment, args)
        row.refresh_from_db()
        assert row.status == "cancelled" and row.revision == 2
    else:
        with pytest.raises(IntegrityError), transaction.atomic():
            change_by(method, row._meta.db_table, row.pk, assignment, args)
        row.refresh_from_db()
        assert row.status == "received" and row.revision == 1


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["insert", "upsert", "merge"])
@pytest.mark.parametrize(
    ("number", "sequence", "valid"),
    [
        ("RE24-000088", 88, True),
        ("RE24-0000088", 88, False),
        ("RE24-1000000", 1000000, True),
        ("RE24-01000000", 1000000, False),
    ],
)
def test_first_insert_uses_exact_formatter(method, number, sequence, valid, receive, rex):
    row = receive(animals=[rex.pk])
    cols = [f.column for f in Accession._meta.concrete_fields if not f.primary_key]
    values = ["%s" if c in {"number", "year", "sequence"} else f"s.{c}" for c in cols]
    # Column order is defined by the model. Rebind only the three numbering columns.
    numbers = {"number": number, "year": 2024, "sequence": sequence}
    params = [numbers[c] for c in cols if c in numbers]
    names = ", ".join(cols)
    expr = ", ".join(values)
    table = Accession._meta.db_table
    if method == "merge":
        sql = f"""MERGE INTO {table} AS t USING (SELECT * FROM {table} WHERE id=%s) AS s
                  ON FALSE WHEN NOT MATCHED THEN INSERT ({names}) VALUES ({expr})"""
        params = [row.pk, *params]
    else:
        sql = f"INSERT INTO {table} ({names}) SELECT {expr} FROM {table} s WHERE s.id=%s"
        params.append(row.pk)
        if method == "upsert":
            sql += " ON CONFLICT (number) DO UPDATE SET route=EXCLUDED.route"
    with connection.cursor() as cursor:
        if valid:
            cursor.execute(sql, params)
            assert Accession.objects.get(number=number).sequence == sequence
        else:
            with pytest.raises(IntegrityError, match="year and sequence"), transaction.atomic():
                cursor.execute(sql, params)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_concurrent_owner_correction_rechecks_new_subject(isolation, receive, cs, rex, farm, cow):
    row = receive(animals=[rex.pk], owner=farm)
    with ThreadPoolExecutor(1) as pool:
        try:
            with transaction.atomic(), connection.cursor() as cur:
                cur.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                assert row.subjects.count() == 1
                other_thread(pool, lambda: add_subject(row, cow)).result(10)
                correct_accession(
                    actor=cs,
                    accession_id=row.pk,
                    expected_revision=1,
                    reason="Reconciled ownership",
                    owner=None,
                )
        except IntegrityError, ValidationError:
            pass
        except DatabaseError as error:
            assert error.__cause__.sqlstate == "40001"
    row.refresh_from_db()
    assert set(row.subjects.values_list("animal__client_id", flat=True)) <= {
        row.submitter_id,
        row.owner_id,
    }


@pytest.mark.django_db(transaction=True)
def test_mixed_lock_order_stress(receive, cs, make_user, clinic, farm, dog, rex):
    admin = make_user("number-admin", "admin")
    supervisor = make_user("receiver-two", "supervisor")
    moment = dt.datetime(2025, 7, 20, 16, tzinfo=dt.UTC)
    dates = dict(collected_on=moment.date(), received_at=moment)
    corrections = [receive(animals=[rex.pk], **dates) for _ in range(8)]
    cancellations = [receive(animals=[rex.pk], **dates) for _ in range(8)]
    start = threading.Barrier(6)

    def worker(i):
        start.wait(15)
        for n in range(8):
            if i in (0, 1):
                actor, receiver, owners = (
                    (cs, supervisor, [clinic, farm]) if i == 0 else (supervisor, cs, [farm, clinic])
                )
                rows = [
                    dict(client_id=c.pk, species=dog, identifiers=[("ear_tag", f"R{i}-{n}-{c.pk}")])
                    for c in owners
                ]
                receive_accession(
                    actor=actor,
                    received_by=receiver,
                    submitter_id=clinic.pk,
                    owner=farm,
                    animals=[rex.pk],
                    new_animals=rows,
                    route="mail",
                    **dates,
                )
            elif i == 2:
                correct_accession(
                    actor=supervisor,
                    accession_id=corrections[n].pk,
                    expected_revision=1,
                    received_by=cs,
                    collected_on=moment.date() - dt.timedelta(days=1),
                    reason="Paper form",
                )
            elif i == 3:
                cancel_accession(
                    actor=cs,
                    accession_id=cancellations[n].pk,
                    expected_revision=1,
                    reason="Duplicate",
                )
            elif i == 4:
                update_numbering(
                    actor=admin,
                    number_prefix=("QA" if n % 2 == 0 else "QB"),
                    expected_revision=n + 1,
                    reason="Number series",
                )
            else:
                update_animal(
                    actor=supervisor,
                    animal_id=rex.pk,
                    expected_revision=n + 1,
                    name=f"Patient {n}",
                    reason="Correct label",
                )

    with ThreadPoolExecutor(6) as pool:
        futures = [other_thread(pool, lambda i=i: worker(i)) for i in range(6)]
        for future in futures:
            future.result(60)
    assert Accession.objects.count() == 32
    assert AccessionCounter.objects.get().last == 32
    assert Subject.objects.count() == 64
    assert Accession.objects.filter(status="cancelled").count() == 8
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 8
    assert AuditEvent.objects.filter(action="accession_numbering.updated").count() == 8


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("operation", ["receive", "correct"])
def test_receiver_account_deactivation_waits_for_commit(cs, make_user, receive, rex, operation):
    receiver = make_user("named-receiver", "billing")
    initial = receive(animals=[rex.pk])

    def deactivate():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '500ms'")
            receiver.is_active = False
            receiver.save(update_fields=["is_active"])

    with ThreadPoolExecutor(1) as pool, transaction.atomic():
        if operation == "receive":
            record = receive(animals=[rex.pk], received_by=receiver)
        else:
            record = correct_accession(
                actor=cs,
                accession_id=initial.pk,
                expected_revision=1,
                reason="Correct intake",
                received_by=receiver,
            )
        with pytest.raises(DatabaseError) as blocked:
            other_thread(pool, deactivate).result(8)
        assert blocked.value.__cause__.sqlstate == "55P03"
    deactivate()
    with pytest.raises(ValidationError) as refused:
        receive(animals=[rex.pk], received_by=receiver)
    assert "received_by" in refused.value.message_dict
    record.refresh_from_db()
    assert record.received_by_id == receiver.pk
