"""Independent review (2026-12-08, specimens): the database rules of migration 0004 against rows
written without the services (queryset.update, raw SQL, upserts, MERGE), and identifiers.
Synthetic data only."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import add_specimen

from .test_specimen_concurrency import WAIT, in_thread


@pytest.fixture
def specimen(add):
    return add()


def refused(work):
    """True when the database refuses `work` (run in its own savepoint)."""
    try:
        with transaction.atomic():
            work()
            # deferred constraints too
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    except IntegrityError, DatabaseError:
        return True
    return False


def sql(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


@pytest.mark.django_db
def test_identity_identifier_accession_and_subject_fixed_by_update_and_sql(
    add, specimen, receive, rex, cs
):
    other = receive(animals=[rex])
    foreign_subject = other.subjects.get()
    rows = Specimen.objects.filter(pk=specimen.pk)
    for change in (
        {"code": "X-1"},
        {"sequence": 5},
        {"accession": other},
        {"subject": foreign_subject},
        {"created_by": None},
    ):
        assert refused(lambda c=change: rows.update(**c)), change
    # accession and subject moved together, consistent with each other: still refused
    assert refused(lambda: rows.update(accession=other, subject=foreign_subject))
    assert refused(
        lambda: sql("UPDATE accessions_specimen SET id = id + 1000 WHERE id = %s", [specimen.pk])
    )
    assert refused(lambda: sql("DELETE FROM accessions_specimen"))
    assert refused(lambda: Specimen.objects.all().delete())


@pytest.mark.django_db
def test_decision_fields_kept_consistent_by_update(specimen, leaked, cs):
    rows = Specimen.objects.filter(pk=specimen.pk)
    for change in (
        {"decision": "accepted"},  # no decided_at/by
        {"decision": "rejected", "decided_by": cs},
        {"rejection_reason": leaked},  # pending with a reason
        {"deviation": "d"},  # pending with deviation text
        {"client_asked": True},
        {"decision": "nonsense"},
        {"containers": 0},
        {"containers": 100},
        {"coolant_state": "lukewarm"},
        {"container_problems": ["broken", "eaten"]},
    ):
        assert refused(lambda c=change: rows.update(**c)), change


@pytest.mark.django_db
def test_raw_inserts_upserts_and_merge_keep_identifier_place_and_accession(
    specimen, receive, rex, serum, cs
):
    accession = specimen.accession
    subject = specimen.subject
    cols = (
        "accession_id, subject_id, sequence, code, specimen_type_id, containers, coolant_state, "
        "container_problems, decision, deviation, client_consulted, client_asked, "
        "report_statement, rejection_note, revision, created_at, created_by_id"
    )
    vals = "%s, %s, %s, %s, %s, 1, 'cold', '{}', 'pending', '', false, false, '', '', 1, now(), %s"

    def insert(sequence, code, accession_id=accession.pk, subject_id=subject.pk, tail=""):
        sql(
            f"INSERT INTO accessions_specimen ({cols}) VALUES ({vals}) {tail}",
            [accession_id, subject_id, sequence, code, serum.pk, cs.pk],
        )

    assert refused(lambda: insert(2, "WRONG-2"))
    assert refused(lambda: insert(1, f"{accession.number}-1"))  # place taken / not after
    other = receive(animals=[rex])
    assert refused(lambda: insert(2, f"{accession.number}-2", subject_id=other.subjects.get().pk))
    # upsert onto the existing row, moving its place or accession
    assert refused(
        lambda: insert(
            1,
            f"{accession.number}-1",
            tail="ON CONFLICT (code) DO UPDATE SET sequence = 7",
        )
    )
    assert refused(
        lambda: insert(
            1,
            f"{accession.number}-1",
            tail=f"ON CONFLICT (code) DO UPDATE SET accession_id = {other.pk}",
        )
    )
    # MERGE (PostgreSQL 15+) fires the same row triggers
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version_num")
        version = int(cursor.fetchone()[0])
    if version >= 150000:
        assert refused(
            lambda: sql(
                "MERGE INTO accessions_specimen AS s USING (SELECT %s::bigint AS id) AS src "
                "ON s.id = src.id WHEN MATCHED THEN UPDATE SET code = 'MERGED-1'",
                [specimen.pk],
            )
        )
        assert refused(
            lambda: sql(
                "MERGE INTO accessions_specimen AS s USING (SELECT %s::bigint AS id) AS src "
                "ON s.id = src.id WHEN MATCHED THEN DELETE",
                [specimen.pk],
            )
        )
    stored = Specimen.objects.get()
    assert (stored.code, stored.sequence, stored.accession_id) == (
        f"{accession.number}-1",
        1,
        accession.pk,
    )


@pytest.mark.django_db
def test_a_cancelled_accessions_specimens_are_frozen_against_every_path(add, specimen, cs, leaked):
    accession = specimen.accession
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="twice"
    )
    rows = Specimen.objects.filter(pk=specimen.pk)
    assert refused(lambda: rows.update(containers=4))
    assert refused(lambda: rows.update(revision=9))
    assert refused(
        lambda: sql(
            "UPDATE accessions_specimen SET coolant_state = 'warm' WHERE id = %s", [specimen.pk]
        )
    )


@pytest.mark.django_db
def test_rejection_reasons_keep_code_and_are_never_deleted(leaked):
    rows = RejectionReason.objects.filter(pk=leaked.pk)
    assert refused(lambda: rows.update(code="OTHER"))
    assert refused(lambda: rows.delete())
    assert refused(
        lambda: sql(
            "INSERT INTO accessions_rejectionreason (code, label, is_active, revision, created_at) "
            "VALUES ('LEAKED', 'x', true, 1, now()) ON CONFLICT (code) DO UPDATE SET code = 'L2'"
        )
    )
    assert refused(lambda: rows.update(code="bad code"))  # format check
    assert refused(lambda: rows.update(label="   "))


# --- Identifiers --------------------------------------------------------------------------------


@pytest.mark.django_db
def test_more_than_99_places_keep_the_format(add, accession):
    codes = [add().code for _ in range(101)]
    assert codes[98:] == [f"{accession.number}-{n}" for n in (99, 100, 101)]
    assert len(set(codes)) == 101


@pytest.mark.django_db
def test_a_rolled_back_place_is_given_by_the_next_commit_and_a_kept_one_never_again(add, accession):
    first = add()
    with pytest.raises(RuntimeError), transaction.atomic():
        add()
        raise RuntimeError
    second = add()
    assert (first.sequence, second.sequence) == (1, 2)


@pytest.mark.django_db(transaction=True)
def test_adds_on_two_accessions_at_once_do_not_wait_for_each_other(make_user, receive, rex, serum):
    one = receive(animals=[rex])
    two = receive(animals=[rex])
    actors = [make_user(f"r{n}", "client_services") for n in range(4)]
    start = threading.Barrier(4)

    def worker(actor, accession):
        start.wait(WAIT)
        subject = accession.subjects.get()
        return [
            add_specimen(
                actor=actor,
                accession_id=accession.pk,
                subject=subject.pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
            ).code
            for _ in range(5)
        ]

    with ThreadPoolExecutor(4) as pool:
        futures = [
            in_thread(pool, lambda a=a, acc=acc: worker(a, acc))
            for a, acc in zip(actors, (one, two, one, two), strict=True)
        ]
        codes = [code for f in futures for code in f.result(60)]
    expected = {f"{a.number}-{n}" for a in (one, two) for n in range(1, 11)}
    assert set(codes) == expected and len(codes) == 20
    for specimen in Specimen.objects.select_related("accession"):
        assert specimen.code == f"{specimen.accession.number}-{specimen.sequence}"
