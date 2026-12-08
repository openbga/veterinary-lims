"""Cases next to R3-01: an identifier deactivated, and an animal reactivated, by another
transaction between a duplicate notice and its confirmed save, and during that save. Each ends in
a refusal with nothing saved, or in a save whose audit names holders that were all true at one
moment (the identifier lock serializes every change of who holds an identifier)."""

import time
from concurrent.futures import ThreadPoolExecutor
from queue import Queue

import pytest
from django.db import connection

from animals import services
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from animals.services import (
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    update_animal,
    update_identifier,
)
from animals.tests.confirming import confirmed
from animals.tests.test_review_animal_concurrency import worker
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)
TAG = ("ear_tag", "Gate 7")


def state():
    return [
        list(model.objects.order_by("pk").values())
        for model in (Animal, AnimalIdentifier, AnimalNumberCounter, AuditEvent)
    ]


def notice(call):
    with pytest.raises(DuplicateIdentifier) as raised:
        call()
    return raised.value.confirmation


def confirmed_holders(animal):
    tag = animal.identifiers.get()
    event = AuditEvent.objects.get(action="animal_identifier.added", object_id=str(tag.pk))
    return event.after.get("confirmed_duplicate_of")


@pytest.fixture
def herd(keeper, clinic, dog):
    """Two active holders of TAG and one inactive animal that holds it too."""
    first = create_animal(actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG])
    second = confirmed(
        lambda **c: create_animal(
            actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG], **c
        )
    )
    away = confirmed(
        lambda **c: create_animal(
            actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG], **c
        )
    )
    away = update_animal(
        actor=keeper, animal_id=away.pk, expected_revision=1, reason="Away", is_active=False
    )
    return first, second, away


def record(keeper, clinic, dog, **confirmation):
    return create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[TAG], **confirmation
    )


def deactivate_tag(keeper, animal):
    tag = animal.identifiers.get()
    return update_identifier(
        actor=keeper,
        identifier_id=tag.pk,
        expected_revision=tag.revision,
        reason="Tag lost",
        is_active=False,
    )


def reactivate(keeper, animal):
    """Reactivate `animal`, confirming the notice it is shown; None when it is refused again."""
    animal.refresh_from_db()
    try:
        return confirmed(
            lambda **c: update_animal(
                actor=keeper,
                animal_id=animal.pk,
                expected_revision=animal.revision,
                reason="Back",
                is_active=True,
                **c,
            )
        )
    except DuplicateIdentifier:
        return None


# --- Between the notice and the save -------------------------------------------------------------


@pytest.mark.parametrize("change", ["identifier deactivated", "animal reactivated"])
def test_a_change_between_notice_and_save_refuses_with_nothing_saved(
    keeper, clinic, dog, herd, change
):
    first, second, away = herd
    token = notice(lambda: record(keeper, clinic, dog))
    if change == "identifier deactivated":
        deactivate_tag(keeper, second)
    else:
        assert reactivate(keeper, away) is not None
    before = state()
    with pytest.raises(DuplicateIdentifier) as again:
        record(keeper, clinic, dog, confirm_duplicates=True, confirmation=token)
    assert state() == before
    shown = {holder.pk for found in again.value.holders.values() for holder in found}
    expected = {first.pk} if change == "identifier deactivated" else {first.pk, second.pk, away.pk}
    assert shown == expected


# --- During the save ------------------------------------------------------------------------------


def during_save(monkeypatch, pool, change):
    """After the save's first holder read, start `change` in another transaction and wait until
    PostgreSQL shows it waiting for the save. Returns the change's future."""
    lookup = services.identifier_holders
    started = {}

    def read_then_change(*args, **kwargs):
        found = lookup(*args, **kwargs)
        if not started:
            pids = Queue()

            def other():
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    pids.put(cursor.fetchone()[0])
                return change()

            started["future"] = future = pool.submit(worker, other)
            pid = pids.get(timeout=12)
            with connection.cursor() as cursor:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not future.done():
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                    time.sleep(0.01)
            started["waited"] = not future.done()
        return found

    monkeypatch.setattr(services, "identifier_holders", read_then_change)
    return started


@pytest.mark.parametrize("change", ["identifier deactivated", "animal reactivated"])
def test_a_change_during_the_save_waits_for_it_and_the_audit_names_one_moment(
    keeper, clinic, dog, herd, monkeypatch, change
):
    first, second, away = herd
    token = notice(lambda: record(keeper, clinic, dog))
    with ThreadPoolExecutor(max_workers=1) as pool:
        if change == "identifier deactivated":
            started = during_save(monkeypatch, pool, lambda: deactivate_tag(keeper, second))
        else:
            started = during_save(monkeypatch, pool, lambda: reactivate(keeper, away))
        saved = record(keeper, clinic, dog, confirm_duplicates=True, confirmation=token)
        monkeypatch.undo()
        outcome = started["future"].result(timeout=20)
    # The other change waited for the save, so the holders the save read were all true together:
    # those of the notice, as they stood until the save committed.
    assert started["waited"]
    assert confirmed_holders(saved) == sorted([first.number, second.number])
    if change == "identifier deactivated":
        assert not second.identifiers.get().is_active  # committed after the save
    else:
        # The reactivation ran after the save: its own notice named the saved animal among the
        # holders, and its confirmation of that notice is what its audit records.
        assert outcome is not None and outcome.is_active
        event = AuditEvent.objects.filter(action="animal.updated", object_id=str(away.pk)).latest(
            "occurred_at"
        )
        assert saved.number in event.after["confirmed_duplicate_of"]


@pytest.mark.parametrize("change", ["identifier deactivated", "animal reactivated"])
def test_an_add_during_which_holders_change_also_names_one_moment(
    keeper, clinic, dog, herd, monkeypatch, change
):
    first, second, away = herd
    target = create_animal(actor=keeper, client_id=clinic.pk, species=dog)

    def add(**c):
        return add_identifier(actor=keeper, animal_id=target.pk, scheme=TAG[0], value=TAG[1], **c)

    token = notice(add)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if change == "identifier deactivated":
            started = during_save(monkeypatch, pool, lambda: deactivate_tag(keeper, first))
        else:
            started = during_save(monkeypatch, pool, lambda: reactivate(keeper, away))
        tag = add(confirm_duplicates=True, confirmation=token)
        monkeypatch.undo()
        started["future"].result(timeout=20)
    assert started["waited"]
    event = AuditEvent.objects.get(action="animal_identifier.added", object_id=str(tag.pk))
    assert event.after["confirmed_duplicate_of"] == sorted([first.number, second.number])
