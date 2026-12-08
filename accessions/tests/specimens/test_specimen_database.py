"""The database's own rules for specimens and rejection reasons (migration 0004 and the model
constraints), tried with SQL that skips accessions.specimens; and the refusal of a save at an
isolation stricter than READ COMMITTED, by the service and by the database."""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import ISOLATION


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.fixture
def specimen(add):
    return add(decision="accepted")


INSERT = """
INSERT INTO accessions_specimen (
    accession_id, subject_id, sequence, code, specimen_type_id, containers, coolant_state,
    container_problems, decision, deviation, client_consulted, client_asked, report_statement,
    rejection_note, revision, created_at, created_by_id
) VALUES (%s, %s, %s, %s, %s, 1, 'cold', '{}', 'pending', '', false, false, '', '', 1, now(), %s)
"""


def insert(accession, subject, sequence, code, specimen_type, actor):
    run(INSERT, [accession.pk, subject.pk, sequence, code, specimen_type.pk, actor.pk])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("column", "value"),
    [("sequence", 9), ("code", "26-999999-1"), ("created_at", "2001-01-01T00:00:00Z")],
)
def test_a_specimen_keeps_its_place_identifier_and_recording(specimen, column, value):
    refused(
        f"UPDATE accessions_specimen SET {column} = %s WHERE id = %s",
        [value, specimen.pk],
        match="keeps its accession",
    )


@pytest.mark.django_db
def test_a_specimen_keeps_its_accession_and_who_recorded_it(specimen, receive, rex, make_user):
    other = receive(animals=[rex])
    refused(
        "UPDATE accessions_specimen SET accession_id = %s WHERE id = %s", [other.pk, specimen.pk]
    )
    someone = make_user("someone", "supervisor")
    refused(
        "UPDATE accessions_specimen SET created_by_id = %s WHERE id = %s",
        [someone.pk, specimen.pk],
    )


@pytest.mark.django_db
def test_specimens_and_reasons_are_never_deleted(specimen, leaked):
    refused("DELETE FROM accessions_specimen WHERE id = %s", [specimen.pk], match="never deleted")
    refused(
        "DELETE FROM accessions_rejectionreason WHERE id = %s", [leaked.pk], match="never deleted"
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Specimen.objects.all().delete()


@pytest.mark.django_db
def test_a_reason_keeps_its_code(leaked):
    refused(
        "UPDATE accessions_rejectionreason SET code = 'OTHER' WHERE id = %s",
        [leaked.pk],
        match="keeps its id and code",
    )
    run("UPDATE accessions_rejectionreason SET label = 'Leaked' WHERE id = %s", [leaked.pk])


@pytest.mark.django_db
def test_a_new_specimen_takes_a_place_after_every_place_given(specimen, subject, serum, cs):
    accession = specimen.accession
    number = accession.number
    refused(INSERT, [accession.pk, subject.pk, 1, f"{number}-1", serum.pk, cs.pk])
    refused(
        INSERT,
        [accession.pk, subject.pk, 3, f"{number}-4", serum.pk, cs.pk],
        match="number, a hyphen and its place",
    )
    insert(accession, subject, 5, f"{number}-5", serum, cs)
    refused(
        INSERT,
        [accession.pk, subject.pk, 4, f"{number}-4", serum.pk, cs.pk],
        match="after every place",
    )


@pytest.mark.django_db
def test_a_specimen_is_of_its_accessions_animal(specimen, receive, rex, serum, cs):
    other = receive(animals=[rex])
    foreign = other.subjects.get()
    accession = specimen.accession
    refused(
        INSERT,
        [accession.pk, foreign.pk, 2, f"{accession.number}-2", serum.pk, cs.pk],
        match="accession's animals",
    )
    refused(
        "UPDATE accessions_specimen SET subject_id = %s WHERE id = %s", [foreign.pk, specimen.pk]
    )


@pytest.mark.django_db
def test_a_cancelled_accession_takes_and_changes_no_specimen(specimen, subject, serum, cs):
    accession = specimen.accession
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    refused(
        INSERT,
        [accession.pk, subject.pk, 2, f"{accession.number}-2", serum.pk, cs.pk],
        match="cancelled accession",
    )
    refused(
        "UPDATE accessions_specimen SET containers = 2 WHERE id = %s",
        [specimen.pk],
        match="cancelled accession",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "containers = 0",
        "containers = 100",
        "coolant_state = 'frozen'",
        "container_problems = '{cracked}'",
        "decision = 'maybe'",
        "decision = 'pending'",  # still carries who decided and when
        "decided_at = NULL",
        "deviation = 'Haemolysed'",  # not for an accepted specimen
        "client_asked = true",
        "decision = 'deviation'",  # without its text and statement
        "decision = 'rejected', rejection_note = 'Empty'",  # without a reason
    ],
)
def test_the_constraints_hold_against_sql(specimen, assignment):
    refused(f"UPDATE accessions_specimen SET {assignment} WHERE id = %s", [specimen.pk])


@pytest.mark.django_db
def test_a_complete_rejection_is_accepted_by_the_database(specimen, leaked):
    # The database holds consistency, not workflow: a raw write naming a retired reason passes.
    RejectionReason.objects.filter(pk=leaked.pk).update(is_active=False)
    run(
        "UPDATE accessions_specimen SET decision = 'rejected', rejection_reason_id = %s, "
        "rejection_note = 'Empty' WHERE id = %s",
        [leaked.pk, specimen.pk],
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_saving_at_a_stricter_isolation_is_refused_by_service_and_database(
    add, subject, serum, cs, isolation
):
    specimen = add()
    with transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        with pytest.raises(ValidationError) as exc:
            add()
        assert ISOLATION in exc.value.messages
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        run("UPDATE accessions_specimen SET containers = 2 WHERE id = %s", [specimen.pk])
    assert Specimen.objects.count() == 1
    assert add().sequence == 2  # at READ COMMITTED it goes ahead
