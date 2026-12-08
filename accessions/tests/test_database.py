"""The database's own rules for accessions, their subjects, the numbering settings and the counter
(migration 0002 and the model constraints), tried with SQL that skips accessions.services; and
accessions received at the same moment by several transactions, within a year and across the
turn of a year."""

import datetime
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import DataError, IntegrityError, connection, connections, transaction
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import cancel_accession, receive_accession, update_numbering
from animals.models import Animal, Species
from clients.models import Client, ClientContact, ClientSite


def refused(sql, params=(), match=None):
    """Run `sql` in its own savepoint and expect the database to refuse it."""
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


def run(sql, params=()):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.fixture
def accession(receive, rex):
    return receive(animals=[rex.pk])


# --- Accessions ---------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("column", "value"),
    [("number", "26-000099"), ("year", 2027), ("sequence", 99)],
)
def test_an_accession_number_never_changes(accession, column, value):
    refused(
        f"UPDATE accessions_accession SET {column} = %s WHERE id = %s",
        [value, accession.pk],
        match="never changes",
    )


@pytest.mark.django_db
def test_the_submitter_never_changes(accession, other):
    refused(
        "UPDATE accessions_accession SET submitter_id = %s WHERE id = %s",
        [other.pk, accession.pk],
        match="submitting organization",
    )


@pytest.mark.django_db
def test_an_accession_is_never_deleted(accession):
    refused("DELETE FROM accessions_accession WHERE id = %s", [accession.pk], match="never deleted")
    refused("DELETE FROM accessions_subject", match="never deleted")


@pytest.mark.django_db
def test_a_cancelled_accession_is_not_changed_or_added_to(cs, accession, cow, farm):
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="x")
    refused(
        "UPDATE accessions_accession SET client_reference = 'X' WHERE id = %s",
        [accession.pk],
        match="cancelled",
    )
    refused(
        "UPDATE accessions_accession SET status = 'received', cancel_reason = '', "
        "cancelled_at = NULL, cancelled_by_id = NULL WHERE id = %s",
        [accession.pk],
        match="cancelled",
    )
    refused(
        "UPDATE accessions_subject SET age_text = '1 day' WHERE accession_id = %s",
        [accession.pk],
        match="cancelled",
    )


INSERT = (
    "INSERT INTO accessions_accession (number, year, sequence, submitter_id, submitter_site_id, "
    "veterinarian_id, veterinarian_licence, owner_id, owner_name, bill_to_id, client_reference, "
    "purpose, collected_on, received_at, received_by_id, route, priority, history, status, "
    "cancel_reason, revision, created_at) VALUES (%s, %s, %s, %s, %s, %s, '', NULL, '', %s, '', "
    "'diagnostic', current_date, now(), %s, 'courier', 'routine', '', 'received', '', 1, now())"
)


def insert(number, year, sequence, submitter, receiver, *, site=None, vet=None):
    run(INSERT, [number, year, sequence, submitter.pk, site, vet, submitter.pk, receiver.pk])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("number", "year", "sequence"),
    [("26-000002", 2026, 1), ("25-000001", 2026, 1), ("VD26-000001", 2025, 1)],
)
def test_the_number_shows_its_year_and_sequence(cs, clinic, number, year, sequence):
    with pytest.raises(IntegrityError, match="year and sequence"), transaction.atomic():
        insert(number, year, sequence, clinic, cs)


@pytest.mark.django_db
@pytest.mark.parametrize("number", ["26-00001", "ABCDE26-000001", "vd26-000001", "26_000001"])
def test_the_number_format_is_checked(cs, clinic, number):
    with pytest.raises(IntegrityError), transaction.atomic():
        insert(number, 2026, 1, clinic, cs)


@pytest.mark.django_db
def test_two_accessions_of_a_year_never_share_a_sequence_whatever_the_prefix(cs, clinic):
    insert("26-000001", 2026, 1, clinic, cs)
    with pytest.raises(IntegrityError), transaction.atomic():
        insert("VD26-000001", 2026, 1, clinic, cs)
    insert("VD27-000001", 2027, 1, clinic, cs)
    insert("26-1000000", 2026, 1000000, clinic, cs)


@pytest.mark.django_db
def test_site_and_veterinarian_are_the_submitters(cs, clinic, other):
    site = ClientSite.objects.create(client=other, name="Elsewhere")
    vet = ClientContact.objects.create(client=other, name="Synthetic Other", phone="1")
    with pytest.raises(IntegrityError, match="site"), transaction.atomic():
        insert("26-000001", 2026, 1, clinic, cs, site=site.pk)
    with pytest.raises(IntegrityError, match="veterinarian"), transaction.atomic():
        insert("26-000001", 2026, 1, clinic, cs, vet=vet.pk)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    [
        "status = 'lost'",
        "purpose = 'curiosity'",
        "route = 'pigeon'",
        "priority = 'urgent'",
        "veterinarian_licence = 'SYN-1'",  # no veterinarian named
        "status = 'cancelled'",  # without who, when and why
        "cancel_reason = 'x'",  # a reason on a received accession
    ],
)
def test_the_constraints_hold_against_sql(accession, assignment):
    refused(f"UPDATE accessions_accession SET {assignment} WHERE id = %s", [accession.pk])


@pytest.mark.django_db
def test_an_owner_organization_and_an_owner_name_are_not_both_kept(accession, farm):
    refused(
        "UPDATE accessions_accession SET owner_id = %s, owner_name = 'Pat' WHERE id = %s",
        [farm.pk, accession.pk],
    )


@pytest.mark.django_db
def test_the_owner_keeps_its_animals_on_the_accession(receive, rex, cow, farm, other):
    accession = receive(animals=[rex.pk, cow.pk], owner=farm)
    refused(
        "UPDATE accessions_accession SET owner_id = %s WHERE id = %s",
        [other.pk, accession.pk],
        match="animals",
    )


# --- Subjects -----------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "assignment",
    ["sex = 'female'", "breed_text = 'Cross'", "sequence = 9", "kind = 'animal', species_id = %s"],
)
def test_the_copy_taken_at_receipt_never_changes(accession, cattle, assignment):
    params = [cattle.pk] if "%s" in assignment else []
    refused(
        f"UPDATE accessions_subject SET {assignment} WHERE accession_id = %s",
        [*params, accession.pk],
    )


@pytest.mark.django_db
def test_a_subject_keeps_its_accession_and_animal(receive, accession, rex, clinic, dog):
    second = receive(animals=[rex.pk])
    refused(
        "UPDATE accessions_subject SET accession_id = %s WHERE accession_id = %s",
        [second.pk, accession.pk],
    )
    another = Animal.objects.create(number="AN-000990", client=clinic, species=dog)
    refused(
        "UPDATE accessions_subject SET animal_id = %s WHERE accession_id = %s",
        [another.pk, accession.pk],
    )


@pytest.mark.django_db
def test_the_age_alone_may_move(accession):
    run(
        "UPDATE accessions_subject SET age_days = age_days + 1, age_text = '6 years' "
        "WHERE accession_id = %s",
        [accession.pk],
    )


INSERT_SUBJECT = (
    "INSERT INTO accessions_subject (accession_id, sequence, kind, animal_id, species_id, "
    "breed_id, breed_text, sex, age_days, age_estimated, age_text, created_at) "
    "VALUES (%s, %s, 'animal', %s, %s, %s, '', 'unknown', NULL, false, '', now())"
)


@pytest.mark.django_db
def test_a_subject_is_an_animal_of_the_submitter_or_the_owner(accession, cow):
    refused(
        INSERT_SUBJECT,
        [accession.pk, 2, cow.pk, cow.species_id, None],
        match="submitter's or the owner's",
    )


@pytest.mark.django_db
def test_an_animal_is_on_an_accession_once_and_a_subject_names_one(accession, rex):
    refused(INSERT_SUBJECT, [accession.pk, 2, rex.pk, rex.species_id, None])
    refused(INSERT_SUBJECT, [accession.pk, 2, None, rex.species_id, None])


@pytest.mark.django_db
def test_a_subjects_breed_is_of_its_species(accession, clinic, cattle, beagle):
    calf = Animal.objects.create(number="AN-000991", client=clinic, species=cattle)
    refused(
        INSERT_SUBJECT,
        [accession.pk, 2, calf.pk, cattle.pk, beagle.pk],
        match="species' breeds",
    )


# --- Settings and counter -----------------------------------------------------------------------


@pytest.mark.django_db
def test_the_settings_are_one_row_with_a_prefix_of_letters(make_user):
    update_numbering(
        actor=make_user("adm", "admin"), expected_revision=1, number_prefix="VD", reason="x"
    )
    refused(
        "INSERT INTO accessions_accessionsettings (id, number_prefix, revision) "
        "VALUES (2, '', 1)"
    )
    refused("UPDATE accessions_accessionsettings SET number_prefix = 'V1'")
    with pytest.raises(DataError), transaction.atomic():
        run("UPDATE accessions_accessionsettings SET number_prefix = 'ABCDE'")
    refused("DELETE FROM accessions_accessionsettings", match="never deleted")


@pytest.mark.django_db
def test_the_counter_only_grows(accession):
    refused("UPDATE accessions_accessioncounter SET last = last - 1", match="only grows")
    refused("UPDATE accessions_accessioncounter SET key = '1999'", match="only grows")
    refused("DELETE FROM accessions_accessioncounter", match="never deleted")


# --- Receipts at the same moment ----------------------------------------------------------------


def other_thread(pool, work):
    """Run `work` on a pool thread with its own database connection, closed after."""

    def wrapped():
        try:
            return work()
        finally:
            connections.close_all()

    return pool.submit(wrapped)


def _world(make_user, receivers=4):
    actors = [make_user(f"cs{n}", "client_services") for n in range(receivers)]
    clinic = Client.objects.create(name="Example Clinic", organization_type="companion_practice")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    animals = [
        Animal.objects.create(number=f"AN-90{n:04d}", client=clinic, species=dog, name=f"D{n}")
        for n in range(4)
    ]
    return actors, clinic, dog, animals


@pytest.mark.django_db(transaction=True)
def test_many_receipts_at_once_get_distinct_consecutive_numbers(make_user):
    actors, clinic, dog, animals = _world(make_user)
    start = threading.Barrier(8)
    today = timezone.localdate()

    def worker(n):
        start.wait(15)
        numbers = []
        for i in range(3):
            new = (
                [
                    {
                        "client_id": clinic.pk,
                        "species": dog,
                        "identifiers": [("ear_tag", f"T{n}-{i}")],
                    }
                ]
                if i == 1
                else []
            )
            numbers.append(
                receive_accession(
                    actor=actors[n % 4],
                    submitter_id=clinic.pk,
                    animals=[animals[n % 4].pk],
                    new_animals=new,
                    collected_on=today,
                    route="courier",
                ).number
            )
        return numbers

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [other_thread(pool, lambda n=n: worker(n)) for n in range(8)]
        numbers = [number for future in futures for number in future.result(90)]
    year = today.year % 100
    expected = [f"{year:02d}-{n:06d}" for n in range(1, 25)]
    assert sorted(numbers) == expected
    assert sorted(Accession.objects.values_list("number", flat=True)) == expected
    assert AccessionCounter.objects.get().last == 24
    assert Subject.objects.count() == 32
    # The animals recorded on receipt took consecutive numbers of their own counter too.
    assert Animal.objects.count() == 12


@pytest.mark.django_db(transaction=True)
def test_receipts_on_both_sides_of_new_year_take_their_own_years_series(make_user):
    actors, clinic, _dog, animals = _world(make_user)
    december = timezone.make_aware(datetime.datetime(2025, 12, 31, 23, 58))
    january = timezone.make_aware(datetime.datetime(2026, 1, 1, 0, 1))
    start = threading.Barrier(8)

    def worker(n):
        start.wait(15)
        moment = december if n % 2 else january
        return [
            receive_accession(
                actor=actors[n % 4],
                submitter_id=clinic.pk,
                animals=[animals[n % 4].pk],
                collected_on=datetime.date(2025, 12, 31),
                received_at=moment,
                route="courier",
            ).number
            for _ in range(3)
        ]

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [other_thread(pool, lambda n=n: worker(n)) for n in range(8)]
        numbers = [number for future in futures for number in future.result(90)]
    assert sorted(n for n in numbers if n.startswith("25-")) == [
        f"25-{n:06d}" for n in range(1, 13)
    ]
    assert sorted(n for n in numbers if n.startswith("26-")) == [
        f"26-{n:06d}" for n in range(1, 13)
    ]
    assert dict(AccessionCounter.objects.values_list("key", "last")) == {"2025": 12, "2026": 12}


@pytest.mark.django_db(transaction=True)
def test_a_receipt_that_fails_after_its_number_gives_it_back_to_the_one_waiting(make_user):
    actors, clinic, dog, animals = _world(make_user, receivers=2)
    today = timezone.localdate()
    numbered, release = threading.Event(), threading.Event()

    def failing():
        with transaction.atomic():
            receive_accession(
                actor=actors[0],
                submitter_id=clinic.pk,
                animals=[animals[0].pk],
                collected_on=today,
                route="courier",
            )
            numbered.set()
            release.wait(15)
            raise RuntimeError("the receipt's later work failed")

    def waiting():
        numbered.wait(15)
        timer = threading.Timer(0.5, release.set)
        timer.start()
        return receive_accession(
            actor=actors[1],
            submitter_id=clinic.pk,
            animals=[animals[1].pk],
            collected_on=today,
            route="courier",
        ).number

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, failing)
        two = other_thread(pool, waiting)
        with pytest.raises(RuntimeError):
            one.result(30)
        number = two.result(30)
    assert number.endswith("-000001")
    assert list(Accession.objects.values_list("number", flat=True)) == [number]


@pytest.mark.django_db(transaction=True)
def test_a_prefix_change_waits_for_a_receipt_that_read_the_old_one(make_user):
    actors, clinic, _dog, animals = _world(make_user, receivers=1)
    admin = make_user("adm", "admin")
    today = timezone.localdate()
    numbered, release = threading.Event(), threading.Event()
    update_numbering(actor=admin, expected_revision=1, number_prefix="OLD", reason="x")

    def receipt():
        with transaction.atomic():
            accession = receive_accession(
                actor=actors[0],
                submitter_id=clinic.pk,
                animals=[animals[0].pk],
                collected_on=today,
                route="courier",
            )
            numbered.set()
            release.wait(15)
            return accession.number

    def change():
        numbered.wait(15)
        threading.Timer(0.5, release.set).start()
        update_numbering(actor=admin, expected_revision=2, number_prefix="NEW", reason="x")
        return AccessionSettings.objects.get().number_prefix

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, receipt)
        second = other_thread(pool, change)
        number = first.result(30)
        assert second.result(30) == "NEW"
    assert number.startswith("OLD")
    later = receive_accession(
        actor=actors[0],
        submitter_id=clinic.pk,
        animals=[animals[0].pk],
        collected_on=today,
        route="courier",
    )
    assert later.number.startswith("NEW") and later.number.endswith("-000002")


@pytest.mark.django_db(transaction=True)
def test_deactivating_an_animal_waits_for_the_receipt_that_chose_it(make_user):
    from animals.services import update_animal

    actors, clinic, _dog, animals = _world(make_user, receivers=1)
    supervisor = make_user("sup", "supervisor")
    today = timezone.localdate()
    numbered, release = threading.Event(), threading.Event()
    order = []

    def receipt():
        with transaction.atomic():
            receive_accession(
                actor=actors[0],
                submitter_id=clinic.pk,
                animals=[animals[0].pk],
                collected_on=today,
                route="courier",
            )
            numbered.set()
            release.wait(15)
            order.append("received")

    def deactivate():
        numbered.wait(15)
        threading.Timer(0.5, release.set).start()
        update_animal(
            actor=supervisor,
            animal_id=animals[0].pk,
            expected_revision=1,
            reason="Sold",
            is_active=False,
        )
        order.append("deactivated")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, receipt)
        second = other_thread(pool, deactivate)
        first.result(30)
        second.result(30)
    assert order == ["received", "deactivated"]
