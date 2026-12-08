"""Committed PostgreSQL interleavings between normal domain operations."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, connections, transaction

from animals.models import Animal, AnimalIdentifier, Species
from animals.services import (
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    update_animal,
    update_breed,
    update_identifier,
    update_species,
)
from clients.models import OrganizationType
from clients.services import update_client
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)


def worker(call):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SET statement_timeout = '15s'")
        return call()
    finally:
        connections.close_all()


def after_pending_change(change, save):
    """Commit change after PostgreSQL reports the other transaction waiting for this one."""
    pids = Queue()

    def saving():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pids.put(cursor.fetchone()[0])
        return save()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            change()
            future = pool.submit(worker, saving)
            pid = pids.get(timeout=12)
            with connection.cursor() as cursor:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0] or future.done():
                        break
                    time.sleep(0.01)
                else:
                    pytest.fail("worker did not reach the pending transaction")
        return future.result(timeout=18)


def test_owner_edit_after_practice_becomes_a_producer(keeper, clinic, dog):
    clinic.organization_type = OrganizationType.COMPANION_PRACTICE
    clinic.save()
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)

    def change():
        update_client(
            actor=keeper,
            client_id=clinic.pk,
            expected_revision=clinic.revision,
            reason="Correct organization type",
            organization_type=OrganizationType.PRODUCER,
        )
        # Hold the subsequent species check, too, so a plain earlier reading of the
        # organization cannot finish its edit before the new organization type commits.
        Species.objects.select_for_update().get(pk=dog.pk)

    with pytest.raises(ValidationError, match="practice"):
        after_pending_change(
            change,
            lambda: update_animal(
                actor=keeper,
                animal_id=animal.pk,
                expected_revision=1,
                reason="Record supplied owner",
                owner_name="Invented Owner",
            ),
        )
    animal.refresh_from_db()
    assert animal.owner_name == "" and animal.revision == 1


@pytest.mark.parametrize("pending", ["species", "breed", "organization", "animal", "role"])
def test_pending_retirement_or_role_removal_refuses_save(keeper, clinic, dog, beagle, pending):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)

    def change():
        common = dict(actor=keeper, expected_revision=1, reason="Retire", is_active=False)
        if pending == "organization":
            update_client(client_id=clinic.pk, **common)
        elif pending == "species":
            update_species(species_id=dog.pk, **common)
        elif pending == "breed":
            update_breed(breed_id=beagle.pk, **common)
        elif pending == "animal":
            update_animal(animal_id=animal.pk, **common)
        else:
            keeper.groups.clear()

    def save():
        if pending == "animal":
            return add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value="T21")
        return create_animal(actor=keeper, client_id=clinic.pk, species=dog, breed=beagle)

    with pytest.raises(PermissionDenied if pending == "role" else ValidationError):
        after_pending_change(change, save)
    assert Animal.objects.count() == 1 and not AnimalIdentifier.objects.exists()


@pytest.mark.parametrize("reactivate", ["animal", "identifier"])
def test_pending_equivalent_tag_prevents_reactivation(keeper, clinic, dog, reactivate):
    def new(**kwargs):
        return create_animal(actor=keeper, client_id=clinic.pk, species=dog, **kwargs)

    first = new(identifiers=[("ear_tag", "Tag 7A")])
    other = new()
    subject = first if reactivate == "animal" else first.identifiers.get()
    change = update_animal if reactivate == "animal" else update_identifier
    args = {"actor": keeper, f"{reactivate}_id": subject.pk, "reason": "Status change"}
    change(**args, expected_revision=1, is_active=False)
    with pytest.raises(DuplicateIdentifier) as refusal:
        after_pending_change(
            lambda: add_identifier(
                actor=keeper, animal_id=other.pk, scheme="ear_tag", value="t ag7a"
            ),
            lambda: change(**args, expected_revision=2, is_active=True),
        )
    assert other.number in str(refusal.value)
    subject.refresh_from_db()
    assert not subject.is_active and subject.revision == 2


def test_six_service_lock_orders_under_load(keeper, clinic, dog):
    first = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    tag = add_identifier(actor=keeper, animal_id=first.pk, scheme="ear_tag", value="toggle")
    rounds = 12
    start = threading.Barrier(6, timeout=20)

    def series(operation):
        for i in range(rounds):
            start.wait()
            common = dict(actor=keeper, expected_revision=i + 1, reason="Synthetic stress run")
            if operation == "create":
                create_animal(
                    actor=keeper,
                    client_id=clinic.pk,
                    species=dog,
                    identifiers=[("ear_tag", f"created {i}")],
                )
            elif operation == "animal":
                update_animal(animal_id=first.pk, name=f"Patient {i}", **common)
            elif operation == "add":
                add_identifier(actor=keeper, animal_id=first.pk, scheme="ear_tag", value=f"new {i}")
            elif operation == "identifier":
                update_identifier(identifier_id=tag.pk, is_active=bool(i % 2), **common)
            elif operation == "client":
                update_client(client_id=clinic.pk, name=f"Clinic {i}", **common)
            else:
                update_species(species_id=dog.pk, common_name=f"Dog {i}", **common)

    actions = ["create", "animal", "add", "identifier", "client", "species"]
    before = AuditEvent.objects.count()
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(worker, lambda op=op: series(op)) for op in actions]
        for future in futures:
            future.result(timeout=90)
    assert AuditEvent.objects.count() == before + 7 * rounds
    assert Animal.objects.count() == 1 + rounds


def test_allocator_shares_rollback_with_outer_transaction_and_isolates_series():
    from animals.models import AnimalNumberCounter
    from core.numbering import next_number

    def take(key):
        return next_number(AnimalNumberCounter, key=key)

    with transaction.atomic():
        assert take("alpha") == 1
        assert take("beta") == 1
    with pytest.raises(RuntimeError, match="outer transaction cancelled"):
        with transaction.atomic():
            assert take("alpha") == 2
            with transaction.atomic():
                assert take("beta") == 2
            raise RuntimeError("outer transaction cancelled")
    with transaction.atomic():
        assert take("alpha") == 2
        assert take("alpha") == 3
        assert take("beta") == 2
    assert dict(AnimalNumberCounter.objects.values_list("key", "last")) == {"alpha": 3, "beta": 2}


def test_concurrent_creation_with_equivalent_tags_allocates_one_committed_number(
    keeper, clinic, dog
):
    barrier = threading.Barrier(2, timeout=12)

    def record(value):
        barrier.wait()
        try:
            return create_animal(
                actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", value)]
            ).number
        except DuplicateIdentifier as exc:
            return [held.number for animals in exc.holders.values() for held in animals]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [
            pool.submit(worker, lambda value=value: record(value)) for value in ("Y 735", "y7 35")
        ]
        outcomes = [result.result(timeout=18) for result in results]
    assert "AN-000001" in outcomes and ["AN-000001"] in outcomes
    assert Animal.objects.count() == AnimalIdentifier.objects.count() == 1
    assert AuditEvent.objects.count() == 2
