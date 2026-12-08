"""Independent review of sections, specimen types and units (candidate b113872): state changed
between a form being opened and saved, and the lock order across the acting account, a section's
lead and the section, on PostgreSQL with real concurrent transactions.

Synthetic data only. Each test states what it tries.
"""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connections, transaction

import catalog.services as services
from accounts.models import User
from catalog.models import Section, SpecimenType, Unit
from catalog.services import (
    LEAD_REFUSED,
    SECTION_CHANGED,
    create_section,
    create_specimen_type,
    create_unit,
    update_section,
)
from core.models import AuditEvent

WAIT = 15


def other_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def blocked(future, seconds=0.8):
    time.sleep(seconds)
    return not future.done()


def holding(change, locked, release):
    """Run `change` in a transaction and keep it open until `release`."""

    def run():
        with transaction.atomic():
            result = change()
            locked.set()
            assert release.wait(WAIT)
            return result

    return run


def deactivate(user_id):
    account = User.objects.get(pk=user_id)
    account.is_active = False
    account.save()


def remove_role(user_id, role="supervisor"):
    User.objects.get(pk=user_id).groups.remove(Group.objects.get(name=role))


# A lead's account changes while a change naming it is under way --------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("taken_away", [deactivate, remove_role], ids=["deactivated", "role"])
def test_a_lead_losing_access_first_makes_the_change_naming_them_wait_and_refuses_it(
    make_user, taken_away
):
    keeper = make_user("keeper", "supervisor")
    lead = make_user("lead", "supervisor")
    section = Section.objects.create(code="SERO", name="Serology")
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, holding(lambda: taken_away(lead.pk), locked, release))
        assert locked.wait(WAIT)
        second = other_thread(
            pool,
            lambda: update_section(
                actor=keeper, section_id=section.pk, expected_revision=1, reason="x", lead=lead
            ),
        )
        assert blocked(second)
        release.set()
        first.result(WAIT)
        with pytest.raises(ValidationError) as refused:
            second.result(WAIT)
    assert refused.value.message_dict == {"lead": [LEAD_REFUSED]}
    section.refresh_from_db()
    assert section.lead_id is None and section.revision == 1
    assert not AuditEvent.objects.filter(object_type="catalog.section").exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("taken_away", [deactivate, remove_role], ids=["deactivated", "role"])
def test_a_lead_named_first_is_kept_and_taking_their_access_waits_for_the_change(
    make_user, taken_away
):
    keeper = make_user("keeper", "supervisor")
    lead = make_user("lead", "supervisor")
    section = Section.objects.create(code="SERO", name="Serology")
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(
            pool,
            holding(
                lambda: create_section(actor=keeper, code="CLIN", name="Clin path", lead=lead),
                locked,
                release,
            ),
        )
        assert locked.wait(WAIT)
        second = other_thread(pool, lambda: taken_away(lead.pk))
        assert blocked(second)
        release.set()
        first.result(WAIT)
        second.result(WAIT)
    assert Section.objects.get(code="CLIN").lead_id == lead.pk  # kept until someone changes it
    assert section.pk


@pytest.mark.django_db(transaction=True)
def test_the_actor_losing_the_role_first_makes_their_change_wait_and_refuses_it(make_user):
    actor = make_user("actor", "supervisor")
    section = Section.objects.create(code="SERO", name="Serology")
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, holding(lambda: remove_role(actor.pk), locked, release))
        assert locked.wait(WAIT)
        second = other_thread(
            pool,
            lambda: update_section(
                actor=actor, section_id=section.pk, expected_revision=1, reason="x", name="N"
            ),
        )
        assert blocked(second)
        release.set()
        first.result(WAIT)
        with pytest.raises(PermissionDenied):
            second.result(WAIT)
    section.refresh_from_db()
    assert section.revision == 1


# Lock order: crossed pairs and the actor naming themselves --------------------------------------


def paused_between_actor_and_lead(monkeypatch, parties):
    """Every change stops after holding its actor and before holding its lead until `parties`
    changes have reached that point: the interleaving in which a lock-order cycle would show."""
    barrier = threading.Barrier(parties, timeout=WAIT)
    original = services._held_lead

    def held_lead(lead):
        barrier.wait()
        return original(lead)

    monkeypatch.setattr(services, "_held_lead", held_lead)


@pytest.mark.django_db(transaction=True)
def test_a_names_b_while_b_names_a_neither_deadlocks(make_user, monkeypatch):
    a = make_user("sup-a", "supervisor")
    b = make_user("sup-b", "supervisor")
    one = Section.objects.create(code="ONE", name="One")
    two = Section.objects.create(code="TWO", name="Two")
    paused_between_actor_and_lead(monkeypatch, 2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(
            pool,
            lambda: update_section(
                actor=a, section_id=one.pk, expected_revision=1, reason="x", lead=b
            ),
        )
        second = other_thread(
            pool,
            lambda: update_section(
                actor=b, section_id=two.pk, expected_revision=1, reason="x", lead=a
            ),
        )
        first.result(WAIT)
        second.result(WAIT)
    assert Section.objects.get(pk=one.pk).lead_id == b.pk
    assert Section.objects.get(pk=two.pk).lead_id == a.pk


@pytest.mark.django_db(transaction=True)
def test_an_actor_naming_themselves_in_two_changes_at_once_does_not_deadlock(
    make_user, monkeypatch
):
    a = make_user("sup-a", "supervisor")
    one = Section.objects.create(code="ONE", name="One")
    two = Section.objects.create(code="TWO", name="Two")
    paused_between_actor_and_lead(monkeypatch, 2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            other_thread(
                pool,
                lambda pk=pk: update_section(
                    actor=a, section_id=pk, expected_revision=1, reason="x", lead=a
                ),
            )
            for pk in (one.pk, two.pk)
        ]
        for future in futures:
            future.result(WAIT)
    assert set(Section.objects.values_list("lead_id", flat=True)) == {a.pk}


@pytest.mark.django_db(transaction=True)
def test_an_actor_naming_themselves_while_being_deactivated_is_refused(make_user):
    a = make_user("sup-a", "supervisor")
    section = Section.objects.create(code="ONE", name="One")
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, holding(lambda: deactivate(a.pk), locked, release))
        assert locked.wait(WAIT)
        second = other_thread(
            pool,
            lambda: update_section(
                actor=a, section_id=section.pk, expected_revision=1, reason="x", lead=a
            ),
        )
        assert blocked(second)
        release.set()
        first.result(WAIT)
        with pytest.raises(PermissionDenied):
            second.result(WAIT)
    assert Section.objects.get().lead_id is None


# The same record changed twice at once, and unique values taken at once ------------------------


@pytest.mark.django_db(transaction=True)
def test_two_saves_of_one_section_the_second_waits_and_is_refused_as_stale(make_user):
    a = make_user("sup-a", "supervisor")
    b = make_user("sup-b", "supervisor")
    section = Section.objects.create(code="ONE", name="One")
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(
            pool,
            holding(
                lambda: update_section(
                    actor=a, section_id=section.pk, expected_revision=1, reason="x", name="A"
                ),
                locked,
                release,
            ),
        )
        assert locked.wait(WAIT)
        second = other_thread(
            pool,
            lambda: update_section(
                actor=b, section_id=section.pk, expected_revision=1, reason="y", name="B"
            ),
        )
        assert blocked(second)
        release.set()
        first.result(WAIT)
        with pytest.raises(ValidationError, match=SECTION_CHANGED):
            second.result(WAIT)
    assert Section.objects.get().name == "A"
    assert AuditEvent.objects.filter(action="section.updated").count() == 1


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("make", "message"),
    [
        (lambda k, n: create_section(actor=k, code="SAME", name=n), "already uses this code"),
        (
            lambda k, n: create_section(actor=k, code=f"C{n}", name="Same name"),
            "Another active section already has this name.",
        ),
        (
            lambda k, n: create_specimen_type(
                actor=k, code=f"C{n}", name="same", coolant="ambient"
            ),
            "Another active specimen type already has this name.",
        ),
        (
            lambda k, n: create_unit(actor=k, code=f"C{n}", symbol="µmol/L"),
            "Another unit already has this symbol.",
        ),
    ],
    ids=["section-code", "section-name", "type-name", "unit-symbol"],
)
def test_a_unique_value_taken_at_once_is_refused_with_its_message(make_user, make, message):
    keeper = make_user("keeper", "supervisor")
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(pool, holding(lambda: make(keeper, "1"), locked, release))
        assert locked.wait(WAIT)
        second = other_thread(pool, lambda: make(keeper, "2"))
        assert blocked(second)
        release.set()
        first.result(WAIT)
        with pytest.raises(ValidationError, match=message):
            second.result(WAIT)
    total = Section.objects.count() + SpecimenType.objects.count() + Unit.objects.count()
    assert total == 1


@pytest.mark.django_db(transaction=True)
def test_reactivating_while_another_takes_the_name_is_refused(make_user):
    keeper = make_user("keeper", "supervisor")
    old = Section.objects.create(code="OLD", name="Serology", is_active=False)
    locked, release = threading.Event(), threading.Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = other_thread(
            pool,
            holding(
                lambda: create_section(actor=keeper, code="NEW", name="serology"), locked, release
            ),
        )
        assert locked.wait(WAIT)
        second = other_thread(
            pool,
            lambda: update_section(
                actor=keeper, section_id=old.pk, expected_revision=1, reason="x", is_active=True
            ),
        )
        assert blocked(second)
        release.set()
        first.result(WAIT)
        with pytest.raises(ValidationError, match="Another active section already has this name"):
            second.result(WAIT)
    old.refresh_from_db()
    assert not old.is_active


# Stress: no deadlock across actors, leads, sections, deactivations and role removals ------------


@pytest.mark.django_db(transaction=True)
def test_concurrent_lead_changes_access_changes_and_section_saves_never_deadlock(make_user):
    """Six workers for a few seconds: supervisors naming each other and themselves as leads of
    four sections, while accounts are deactivated and reactivated and lose and regain the role.
    A refusal (stale revision, a lead refused, a role refused) is expected; a deadlock (40P01) or
    any other database error is not."""
    people = [make_user(f"sup-{n}", "supervisor") for n in range(4)]
    sections = [Section.objects.create(code=f"S{n}", name=f"Section {n}") for n in range(4)]
    supervisor = Group.objects.get(name="supervisor")
    errors, counts = [], {"ok": 0, "refused": 0, "access": 0}
    lock = threading.Lock()
    stop = time.monotonic() + 6

    def change(rng):
        actor = User.objects.get(pk=rng.choice(people).pk)
        section = Section.objects.get(pk=rng.choice(sections).pk)
        lead = rng.choice([None, actor, *people])
        update_section(
            actor=actor,
            section_id=section.pk,
            expected_revision=section.revision,
            reason="stress",
            lead=lead,
            name=f"Section {section.code} {rng.random():.6f}",
        )

    def access(rng):
        person = User.objects.get(pk=rng.choice(people).pk)
        if rng.random() < 0.5:
            person.is_active = not person.is_active
            person.save()
        elif person.groups.filter(pk=supervisor.pk).exists():
            person.groups.remove(supervisor)
        else:
            person.groups.add(supervisor)

    def work(seed):
        rng = random.Random(seed)
        while time.monotonic() < stop:
            try:
                if seed < 2:
                    access(rng)
                    kind = "access"
                else:
                    change(rng)
                    kind = "ok"
            except ValidationError, PermissionDenied:
                kind = "refused"
            except OperationalError as error:  # a deadlock is reported as OperationalError
                with lock:
                    errors.append(repr(error))
                continue
            except Exception as error:  # noqa: BLE001
                with lock:
                    errors.append(repr(error))
                continue
            with lock:
                counts[kind] += 1

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [other_thread(pool, lambda seed=seed: work(seed)) for seed in range(6)]
        for future in futures:
            future.result(60)
    assert errors == [], errors[:5]
    assert counts["ok"] > 0 and counts["access"] > 0, counts
    # Every saved change was audited once.
    assert AuditEvent.objects.filter(action="section.updated").count() == sum(
        s.revision - 1 for s in Section.objects.all()
    )
