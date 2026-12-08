"""PostgreSQL contract checks using the same synthetic records as the repository tests."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction

from accessions.models import Accession, Subject
from accessions.services import cancel_accession, correct_accession
from accessions.tests.test_database import INSERT, insert, other_thread

pytestmark = pytest.mark.django_db(transaction=True)


def add_subject(accession, animal, **overrides):
    fields = dict(
        accession=accession,
        sequence=2,
        animal=animal,
        sex=animal.sex,
        breed_id=animal.breed_id,
        breed_text=animal.breed_text,
        species=animal.species,
    )
    return Subject.objects.create(**(fields | overrides))


@pytest.mark.parametrize(
    "field", ["submitter", "owner", "bill_to", "submitter_site", "veterinarian", "animal"]
)
def test_new_references_must_be_active(field, receive, rex, cs, clinic, farm, site, vet, cow):
    # Ruling M03: that a newly chosen party or animal is active is a service rule taken under
    # lock; the database enforces identity and consistency, not workflow state. So the service
    # refuses it, and nothing is kept.
    targets = dict(
        submitter=clinic,
        owner=farm,
        bill_to=farm,
        submitter_site=site,
        veterinarian=vet,
        animal=cow,
    )
    target = targets[field]
    type(target).objects.filter(pk=target.pk).update(is_active=False)
    chosen = {
        "animal": {"animals": [rex.pk, cow.pk], "owner": farm},
        "submitter": {"animals": [rex.pk]},
    }.get(field, {"animals": [rex.pk], field: target})
    with pytest.raises(ValidationError) as refused:
        receive(**chosen)
    assert {"animal": "animals"}.get(field, field) in refused.value.message_dict
    assert not Accession.objects.exists() and not Subject.objects.exists()


def test_new_subject_copies_the_actual_species(cs, cow, farm, dog):
    with pytest.raises(IntegrityError), transaction.atomic():
        insert("24-000001", 2024, 1, farm, cs)
        row = Accession.objects.get(number="24-000001")
        add_subject(row, cow, sequence=1, species=dog)


def test_received_subject_set_stays_fixed(receive, rex, cow, farm):
    # Ruling H02 (a): which animals an accession has is a service rule (no service adds one after
    # receipt; later items add theirs through services), so the database accepts a consistent
    # subject added later, and still refuses one outside the submitter and the owner.
    row = receive(animals=[rex.pk], owner=farm)
    add_subject(row, cow)
    assert row.subjects.count() == 2
    with pytest.raises(IntegrityError, match="submitter's or the owner's"), transaction.atomic():
        other = Accession.objects.create(
            number="24-000001",
            year=2024,
            sequence=1,
            submitter=row.submitter,
            bill_to=row.submitter,
            collected_on=row.collected_on,
            received_at=row.received_at,
            received_by=row.received_by,
            route="courier",
        )
        add_subject(other, cow, sequence=1)


def test_subject_age_changes_only_on_date_correction(receive, rex):
    # Ruling M05: no change. The age moves with a collection-date correction, a service rule; the
    # database keeps the copied basis fixed and leaves the age worked from it to the service.
    row = receive(animals=[rex.pk])
    row.subjects.update(age_estimated=True)
    for change in ("birth_date = '2021-01-01'", "estimated_age_unit = 'days'"):
        with pytest.raises(IntegrityError, match="copy taken at receipt"), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    f"UPDATE accessions_subject SET {change} WHERE accession_id = %s", [row.pk]
                )


def test_number_has_the_canonical_padding_for_its_sequence(clinic, cs):
    with pytest.raises(IntegrityError), transaction.atomic():
        insert("24-0000001", 2024, 1, clinic, cs)


def test_database_cancellation_requires_nonblank_reason(receive, rex, cs):
    row = receive(animals=[rex.pk])
    with pytest.raises(IntegrityError), transaction.atomic():
        Accession.objects.filter(pk=row.pk).update(
            status="cancelled", cancelled_at=row.received_at, cancelled_by=cs, cancel_reason="   "
        )


def test_cancellation_cannot_rewrite_the_receipt_in_the_same_save(receive, rex, cs):
    row = receive(animals=[rex.pk], client_reference="Original")
    with pytest.raises(IntegrityError), transaction.atomic():
        Accession.objects.filter(pk=row.pk).update(
            status="cancelled",
            cancelled_at=row.received_at,
            cancelled_by=cs,
            cancel_reason="Duplicate",
            client_reference="Replaced",
        )


def test_cancelled_accession_refuses_another_valid_subject(cs, receive, rex, cow, farm):
    row = receive(animals=[rex.pk], owner=farm)
    cancel_accession(actor=cs, accession_id=row.pk, expected_revision=1, reason="Duplicate")
    with pytest.raises(IntegrityError, match="cancelled"), transaction.atomic():
        add_subject(row, cow)


@pytest.mark.parametrize("method", ["upsert", "merge"])
def test_counter_rejects_decrease_through_bulk_statement(receive, rex, method):
    row = receive(animals=[rex.pk])
    if method == "upsert":
        sql = """INSERT INTO accessions_accessioncounter (key, last) VALUES (%s, 0)
                ON CONFLICT (key) DO UPDATE SET last = EXCLUDED.last"""
    else:
        sql = """MERGE INTO accessions_accessioncounter AS t USING (VALUES (%s::text)) AS s(k)
                ON t.key = s.k WHEN MATCHED THEN UPDATE SET last = 0"""
    with (
        pytest.raises(IntegrityError, match="only grows"),
        transaction.atomic(),
        connection.cursor() as c,
    ):
        c.execute(sql, [str(row.year)])


def test_upsert_refuses_change_to_frozen_accession(receive, cs, clinic, rex):
    row = receive(animals=[rex.pk])
    cancel_accession(actor=cs, accession_id=row.pk, expected_revision=1, reason="Duplicate")
    sql = (
        INSERT + " ON CONFLICT (number) DO UPDATE SET client_reference = EXCLUDED.client_reference"
    )
    with (
        pytest.raises(IntegrityError, match="cancelled"),
        transaction.atomic(),
        connection.cursor() as c,
    ):
        c.execute(
            sql, [row.number, row.year, row.sequence, clinic.pk, None, None, clinic.pk, cs.pk]
        )


def test_subject_and_owner_commits_agree(receive, rex, cow, farm, cs):
    row = receive(animals=[rex.pk], owner=farm)

    # One connection adds a subject while another corrects the owner. Both operations
    # would be valid against the initial record. They cannot both be valid at commit.
    def change_owner():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '700ms'")
            correct_accession(
                actor=cs,
                accession_id=row.pk,
                expected_revision=1,
                reason="Submitter owns these animals",
                owner=None,
            )

    with ThreadPoolExecutor(1) as pool:
        try:
            with transaction.atomic():
                add_subject(row, cow)
                try:
                    other_thread(pool, change_owner).result(10)
                except OperationalError as exc:
                    assert exc.__cause__.sqlstate == "55P03"
                except IntegrityError, ValidationError:
                    pass
        except IntegrityError:
            pass
    row.refresh_from_db()
    assert not row.subjects.exclude(animal__client_id__in=[row.submitter_id, row.owner_id]).exists()
