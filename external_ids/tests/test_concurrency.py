"""Identifiers of other systems saved at the same moment by several transactions, on PostgreSQL:
one value given to two records at once, a change that waits for a cancellation (and the reverse),
an end against an add of the same value, the system retired or renamed under a change in flight,
and a stress run of ordinary operations with no deadlock.

STRESS_SECONDS (default 5) sets how long the stress run lasts; run it with 20 for a release check.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connection, connections, transaction

from accessions.days import laboratory_today
from accessions.models import Accession
from accessions.services import cancel_accession, receive_accession
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen, correct_specimen, decide_specimen
from animals.models import Animal
from animals.services import update_animal
from core.models import AuditEvent
from external_ids import services
from external_ids.identifiers import identifier_key
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.selectors import kind_of
from external_ids.services import (
    add_identifier,
    correct_identifier,
    end_identifier,
    update_system,
)

from .helpers import KINDS, two_records

WAIT = 15


def in_thread(pool, work):
    def run():
        try:
            return work()
        finally:
            connections.close_all()

    return pool.submit(run)


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def waiting_on_a_lock(pid, seconds=WAIT):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.02)
    return False


def adding(actor, record, system, value):
    return add_identifier(
        actor=actor,
        kind=kind_of(record).value,
        record_id=record.pk,
        system=system.pk,
        value=value,
        system_shown=str(system),
    )


def outcome(work):
    """The result of `work`, or the ValidationError it raised."""
    try:
        return work()
    except ValidationError as error:
        return error


def current(system, key):
    return list(
        ExternalIdentifier.objects.filter(system=system, key=key, ended_at__isnull=True).order_by(
            "kind", "pk"
        )
    )


def collide(holder, waiter):
    """`holder` runs in a transaction kept open; `waiter` starts in another thread and is seen
    waiting on a lock; then the holder commits. Returns (holder's result, waiter's outcome)."""
    held, release = threading.Event(), threading.Event()
    pids = {}

    def hold():
        try:
            with transaction.atomic():
                result = holder()
                held.set()
                assert release.wait(WAIT)
            return result
        finally:
            held.set()

    def wait():
        pids["waiter"] = backend_pid()
        return outcome(waiter)

    with ThreadPoolExecutor(2) as pool:
        first = in_thread(pool, hold)
        assert held.wait(WAIT)
        second = in_thread(pool, wait)
        deadline = time.monotonic() + WAIT
        while "waiter" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["waiter"]), "the change did not wait for the other"
            assert not second.done()
        finally:
            release.set()
        return first.result(WAIT), second.result(WAIT)


@pytest.fixture
def pair(receive, rex, cow, serum, cs):
    return lambda kind: two_records(kind, receive=receive, rex=rex, cow=cow, serum=serum, cs=cs)


@pytest.fixture
def cs2(make_user):
    return make_user("cs2", "client_services")


# --- One value, two records, at once ------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", KINDS)
def test_one_value_saved_on_two_records_at_once_is_held_by_exactly_one(kind, pair, cs, cs2, visits):
    first, second = pair(kind)
    start = threading.Barrier(2)

    def worker(actor, record, value):
        start.wait(WAIT)
        return outcome(lambda: adding(actor, record, visits, value))

    holders = {first.pk: first, second.pk: second}
    with ThreadPoolExecutor(2) as pool:
        for round_ in range(6):
            value = f"VISIT-{round_}"
            results = [
                in_thread(pool, lambda v=value: worker(cs, first, v)),
                in_thread(pool, lambda v=value: worker(cs2, second, v.lower())),
            ]
            done = [r.result(WAIT * 2) for r in results]
            wins = [r for r in done if isinstance(r, ExternalIdentifier)]
            refusals = [r for r in done if isinstance(r, ValidationError)]
            assert len(wins) == 1 and len(refusals) == 1, done
            winner = holders[wins[0].record_id]
            assert services.record_label(kind, winner) in refusals[0].message_dict["value"][0]
            [row] = current(visits, identifier_key(value))
            assert row.pk == wins[0].pk
    assert ExternalIdentifier.objects.count() == 6


@pytest.mark.django_db(transaction=True)
def test_one_value_saved_on_one_record_twice_at_once_is_kept_once(accession, cs, cs2, visits):
    start = threading.Barrier(2)

    def worker(actor):
        start.wait(WAIT)
        return outcome(lambda: adding(actor, accession, visits, "V-1"))

    with ThreadPoolExecutor(2) as pool:
        done = [
            f.result(WAIT * 2) for f in [in_thread(pool, lambda a=a: worker(a)) for a in (cs, cs2)]
        ]
    assert sum(isinstance(r, ExternalIdentifier) for r in done) == 1
    [refusal] = [r for r in done if isinstance(r, ValidationError)]
    assert services.ALREADY_HERE in refusal.message_dict["value"]
    assert ExternalIdentifier.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_a_correction_and_an_add_of_the_same_value_at_once_leave_one_holder(
    accession, rex, cs, cs2, visits
):
    start = threading.Barrier(2)
    seeds = [adding(cs, accession, visits, f"SEED-{n}") for n in range(6)]

    def fix(seed, value):
        start.wait(WAIT)
        return outcome(
            lambda: correct_identifier(
                actor=cs, identifier_id=seed.pk, expected_revision=1, value=value, reason="Typo"
            )
        )

    def add(value):
        start.wait(WAIT)
        return outcome(lambda: adding(cs2, accession, visits, value))

    with ThreadPoolExecutor(2) as pool:
        for n, seed in enumerate(seeds):
            # the seed is corrected to a value another add takes at the same moment (same record
            # here, so the loser is told the record already carries it)
            done = [
                f.result(WAIT * 2)
                for f in (
                    in_thread(pool, lambda s=seed, n=n: fix(s, f"TARGET-{n}")),
                    in_thread(pool, lambda n=n: add(f"target-{n}")),
                )
            ]
            assert sum(isinstance(r, ExternalIdentifier) for r in done) == 1, done
            assert len(current(visits, f"target-{n}")) == 1


# --- A change waits for a cancellation or a deactivation, and the reverse ----------------------


def cancel(cs, accession):
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["accession", "specimen"])
def test_an_add_waits_for_a_cancellation_and_is_refused(kind, pair, cs, visits):
    record, _ = pair(kind)
    accession = getattr(record, "accession", record)
    _, refused = collide(lambda: cancel(cs, accession), lambda: adding(cs, record, visits, "V-1"))
    assert isinstance(refused, ValidationError)
    assert services.CANCELLED in refused.messages
    assert not ExternalIdentifier.objects.exists()
    assert Accession.objects.get(pk=accession.pk).is_cancelled


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["accession", "specimen"])
def test_a_cancellation_waits_for_an_add_and_the_identifier_is_kept(kind, pair, cs, cs2, visits):
    record, _ = pair(kind)
    accession = getattr(record, "accession", record)
    added, cancelled = collide(
        lambda: adding(cs, record, visits, "V-1"), lambda: cancel(cs2, accession)
    )
    assert isinstance(added, ExternalIdentifier) and cancelled is None
    [row] = ExternalIdentifier.objects.all()
    assert row.value == "V-1" and not row.is_ended
    assert Accession.objects.get(pk=accession.pk).is_cancelled


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["accession", "specimen"])
def test_a_correction_waits_for_a_cancellation_and_is_refused_an_end_goes_ahead(
    kind, pair, cs, cs2, visits
):
    record, _ = pair(kind)
    accession = getattr(record, "accession", record)
    held = adding(cs, record, visits, "V-1")
    spare = adding(cs, record, visits, "V-2")
    _, refused = collide(
        lambda: cancel(cs, accession),
        lambda: correct_identifier(
            actor=cs2, identifier_id=held.pk, expected_revision=1, value="V-1A", reason="Typo"
        ),
    )
    assert isinstance(refused, ValidationError) and services.CANCELLED in refused.messages
    assert ExternalIdentifier.objects.get(pk=held.pk).value == "V-1"
    accession = Accession.objects.get(pk=accession.pk)
    assert accession.is_cancelled
    ended = services.end_identifier(
        actor=cs2, identifier_id=spare.pk, expected_revision=1, reason="Moved"
    )
    assert ended.is_ended


@pytest.mark.django_db(transaction=True)
def test_an_end_waits_for_a_cancellation_and_still_goes_ahead(accession, cs, cs2, visits):
    held = adding(cs, accession, visits, "V-1")
    _, ended = collide(
        lambda: cancel(cs, accession),
        lambda: end_identifier(
            actor=cs2, identifier_id=held.pk, expected_revision=1, reason="Moved"
        ),
    )
    assert isinstance(ended, ExternalIdentifier) and ended.is_ended


@pytest.mark.django_db(transaction=True)
def test_deactivating_an_animal_waits_for_an_add_and_an_add_waits_for_it(rex, cow, cs, cs2, visits):
    added, deactivated = collide(
        lambda: adding(cs, rex, visits, "V-1"),
        lambda: update_animal(
            actor=cs2,
            animal_id=rex.pk,
            expected_revision=rex.revision,
            reason="Died",
            is_active=False,
        ),
    )
    assert isinstance(added, ExternalIdentifier) and deactivated is not None
    assert not Animal.objects.get(pk=rex.pk).is_active
    assert ExternalIdentifier.objects.count() == 1
    # the other way: the add waits for the deactivation of the cow and is refused
    _, refused = collide(
        lambda: update_animal(
            actor=cs,
            animal_id=cow.pk,
            expected_revision=cow.revision,
            reason="Died",
            is_active=False,
        ),
        lambda: adding(cs2, cow, visits, "V-2"),
    )
    assert isinstance(refused, ValidationError) and services.ANIMAL_INACTIVE in refused.messages
    assert ExternalIdentifier.objects.count() == 1


# --- An end against an add of the same value ----------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", KINDS)
def test_an_add_of_a_value_waits_for_its_end_and_then_succeeds(kind, pair, cs, cs2, visits):
    first, second = pair(kind)
    held = adding(cs, first, visits, "V-1023")
    ended, added = collide(
        lambda: end_identifier(
            actor=cs, identifier_id=held.pk, expected_revision=1, reason="Wrong record"
        ),
        lambda: adding(cs2, second, visits, "v 1023".replace(" ", "-")),
    )
    assert ended.is_ended and isinstance(added, ExternalIdentifier)
    [row] = current(visits, "v-1023")
    assert row.pk == added.pk and row.record_id == second.pk


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", KINDS)
def test_an_add_of_a_value_waits_for_the_correction_that_frees_it_and_then_succeeds(
    kind, pair, cs, cs2, visits
):
    first, second = pair(kind)
    held = adding(cs, first, visits, "V-1023")
    fixed, added = collide(
        lambda: correct_identifier(
            actor=cs, identifier_id=held.pk, expected_revision=1, value="V-1024", reason="Typo"
        ),
        lambda: adding(cs2, second, visits, "V-1023"),
    )
    assert fixed.value == "V-1024" and isinstance(added, ExternalIdentifier)
    assert [r.record_id for r in current(visits, "v-1023")] == [second.pk]
    assert [r.record_id for r in current(visits, "v-1024")] == [first.pk]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", KINDS)
def test_an_add_of_a_value_waits_for_the_add_in_flight_and_is_refused(kind, pair, cs, cs2, visits):
    first, second = pair(kind)
    held, refused = collide(
        lambda: adding(cs, first, visits, "V-1023"),
        lambda: adding(cs2, second, visits, "v-1023"),
    )
    assert isinstance(held, ExternalIdentifier) and isinstance(refused, ValidationError)
    assert services.record_label(kind, first) in refused.message_dict["value"][0]
    assert len(current(visits, "v-1023")) == 1


# --- The system retired or renamed under a change in flight -------------------------------------


@pytest.mark.django_db(transaction=True)
def test_retiring_a_system_waits_for_an_add_in_flight(accession, cs, sup, visits):
    added, retired = collide(
        lambda: adding(cs, accession, visits, "V-1"),
        lambda: update_system(
            actor=sup, system_id=visits.pk, expected_revision=1, reason="Closed", is_active=False
        ),
    )
    assert isinstance(added, ExternalIdentifier)
    assert isinstance(retired, ExternalSystem) and not retired.is_active
    assert ExternalIdentifier.objects.count() == 1
    assert not ExternalSystem.objects.get(pk=visits.pk).is_active


@pytest.mark.django_db(transaction=True)
def test_an_add_waits_for_the_retirement_and_reads_the_system_retired(accession, cs, sup, visits):
    retired, refused = collide(
        lambda: update_system(
            actor=sup, system_id=visits.pk, expected_revision=1, reason="Closed", is_active=False
        ),
        lambda: adding(cs, accession, visits, "V-1"),
    )
    assert not retired.is_active
    assert isinstance(refused, ValidationError)
    assert services.SYSTEM_NOT_OFFERED in refused.message_dict["system"]
    assert not ExternalIdentifier.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_renaming_a_system_waits_for_an_add_in_flight(accession, cs, sup, visits):
    added, renamed = collide(
        lambda: adding(cs, accession, visits, "V-1"),
        lambda: update_system(
            actor=sup, system_id=visits.pk, expected_revision=1, reason="Renamed", name="Vets"
        ),
    )
    assert isinstance(added, ExternalIdentifier) and renamed.name == "Vets"


@pytest.mark.django_db(transaction=True)
def test_an_add_waits_for_the_rename_and_is_refused_for_its_old_claim(accession, cs, sup, visits):
    shown = str(visits)
    renamed, refused = collide(
        lambda: update_system(
            actor=sup, system_id=visits.pk, expected_revision=1, reason="Renamed", name="Vets"
        ),
        lambda: add_identifier(
            actor=cs,
            kind="accession",
            record_id=accession.pk,
            system=visits.pk,
            value="V-1",
            system_shown=shown,
        ),
    )
    assert renamed.name == "Vets"
    assert isinstance(refused, ValidationError) and "Vets" in refused.message_dict["system"][0]
    assert not ExternalIdentifier.objects.exists()


# --- Stress -------------------------------------------------------------------------------------


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) == "40P01"


@pytest.mark.django_db(transaction=True)
def test_ordinary_operations_at_once_never_deadlock(
    make_user, receive, rex, cow, farm, serum, visits, referral, cs
):
    seconds = float(os.environ.get("STRESS_SECONDS", "5"))
    clerks = [cs, make_user("cs2", "client_services")]
    techs = [make_user("t1", "technologist"), make_user("t2", "technologist")]
    keeper = make_user("keeper", "supervisor")
    third = ExternalSystem.objects.create(code="STATE-REC", name="State records", scheme="Record")
    systems = [visits, referral, third]
    for accession_animal, submitter in ((rex, None), (rex, None), (cow, farm), (cow, farm)):
        receive(animals=[accession_animal], submitter=submitter)
    for accession in Accession.objects.all():
        add_specimen(
            actor=cs,
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            specimen_type=serum.pk,
            type_shown=serum.name,
            coolant_state="cold",
        )
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": []}
    by_operation = {}
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def value(rng):
        text = f"{rng.choice(['V', 'R'])}-{rng.randint(1, 6)}"
        return rng.choice([text, text.lower(), text.replace("-", " - "), f" {text} "])

    def a_record(rng):
        kind = rng.choice(KINDS)
        model = {"accession": Accession, "animal": Animal, "specimen": Specimen}[kind]
        return kind, model.objects.order_by("?").first()

    def a_current(rng):
        # Read with its system, as a page draws it: correcting and ending post the shown revision.
        return (
            ExternalIdentifier.objects.select_related("system")
            .filter(ended_at__isnull=True)
            .order_by("?")
            .first()
        )

    def one(operation, rng):
        actor = rng.choice(clerks)
        if operation == "add":
            kind, record = a_record(rng)
            system = ExternalSystem.objects.get(pk=rng.choice(systems).pk)
            add_identifier(
                actor=actor,
                kind=kind,
                record_id=record.pk,
                system=system.pk,
                value=value(rng),
                system_shown=str(system),
            )
        elif operation == "correct":
            found = a_current(rng)
            if found is not None:
                correct_identifier(
                    actor=actor,
                    identifier_id=found.pk,
                    expected_revision=found.shown_revision,
                    value=value(rng),
                    reason="Typo",
                )
        elif operation == "end":
            found = a_current(rng)
            if found is not None:
                end_identifier(
                    actor=actor,
                    identifier_id=found.pk,
                    expected_revision=found.shown_revision,
                    reason="Moved",
                )
        elif operation == "system":
            system = ExternalSystem.objects.get(pk=rng.choice(systems).pk)
            changes = (
                {"name": f"{system.code} {rng.randint(1, 10**6)}"}
                if rng.random() < 0.8
                else {"is_active": not system.is_active}
            )
            update_system(
                actor=keeper,
                system_id=system.pk,
                expected_revision=system.revision,
                reason="Wording",
                **changes,
            )
        elif operation == "add_specimen":
            accession = Accession.objects.order_by("?").first()
            add_specimen(
                actor=rng.choice(techs),
                accession_id=accession.pk,
                subject=accession.subjects.get().pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
            )
        elif operation == "decide":
            pending = Specimen.objects.filter(decision="pending").order_by("?").first()
            if pending is not None:
                decide_specimen(
                    actor=rng.choice(techs),
                    specimen_id=pending.pk,
                    expected_revision=pending.revision,
                    decision="accepted",
                )
        elif operation == "correct_specimen":
            found = Specimen.objects.exclude(decision="pending").order_by("?").first()
            if found is not None:
                correct_specimen(
                    actor=actor,
                    specimen_id=found.pk,
                    expected_revision=found.revision,
                    reason="Recount",
                    containers=rng.randint(1, 9),
                )
        elif operation == "cancel":
            accession = Accession.objects.exclude(status="cancelled").order_by("?").first()
            if accession is not None:
                cancel(actor, accession)
        elif operation == "receive":
            animal = Animal.objects.order_by("?").first()
            receive_accession(
                actor=actor,
                submitter_id=animal.client_id,
                animals=[animal.pk],
                collected_on=laboratory_today(),
                route="courier",
            )
        elif operation == "animal":
            animal = Animal.objects.order_by("?").first()
            update_animal(
                actor=actor,
                animal_id=animal.pk,
                expected_revision=animal.revision,
                reason="Status",
                is_active=not animal.is_active,
            )

    def worker(seed, operations):
        rng = random.Random(seed)
        while time.monotonic() < stop:
            operation = rng.choice(operations)
            try:
                one(operation, rng)
            except ValidationError, PermissionDenied:
                outcome_ = "refused"
            except OperationalError as error:
                if not _is_deadlock(error):
                    with lock:
                        counts["errors"].append(f"{operation}: {error!r}")
                    continue
                outcome_ = "deadlocks"
            except Exception as error:
                with lock:
                    counts["errors"].append(f"{operation}: {error!r}")
                continue
            else:
                outcome_ = "done"
            with lock:
                counts[outcome_] += 1
                if outcome_ == "done":
                    by_operation[operation] = by_operation.get(operation, 0) + 1

    plans = [
        ("add", "add", "end"),
        ("add", "correct", "end"),
        ("add", "correct", "add_specimen"),
        ("add", "end", "decide", "correct_specimen"),
        ("add", "system", "correct"),
        ("add", "correct", "end", "cancel", "receive"),
        ("add", "animal", "add_specimen", "decide", "receive"),
        ("system", "add", "correct_specimen", "end"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [in_thread(pool, lambda s=s, p=p: worker(s, p)) for s, p in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(  # shown with -rP, for the handoff's counts
        f"stress {seconds:g}s: done {counts['done']}, refused {counts['refused']}, "
        f"deadlocks {counts['deadlocks']}, errors {len(counts['errors'])}; done by operation "
        f"{dict(sorted(by_operation.items()))}"
    )
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert counts["done"] > 20, counts
    assert by_operation.get("add", 0) > 0 and by_operation.get("end", 0) > 0, by_operation
    # What was kept is consistent: one holder per system, kind and key; keys as the rule makes
    # them; the history holds one event per change.
    rows = list(ExternalIdentifier.objects.all())
    holders = [(r.system_id, r.kind, r.key) for r in rows if not r.is_ended]
    assert len(holders) == len(set(holders))
    assert all(r.key == identifier_key(r.value) for r in rows)
    ended = sum(r.is_ended for r in rows)
    corrections = sum(r.revision - 1 for r in rows) - ended

    def events(action):
        return AuditEvent.objects.filter(action=action).count()

    assert events("external_identifier.added") == len(rows)
    assert events("external_identifier.ended") == ended
    assert events("external_identifier.corrected") == corrections
