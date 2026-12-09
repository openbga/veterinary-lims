"""Specimens saved at the same moment by several transactions, on PostgreSQL: places on one
accession taken in turn, a cancellation of the accession against a specimen being saved, the
reference records a save holds, and a stress run of ordinary operations with no deadlock.

STRESS_SECONDS (default 8) sets how long the stress run lasts; run it with 20 for a release check.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, connection, connections, transaction

from accessions.models import Accession
from accessions.services import cancel_accession, correct_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import CANCELLED, add_specimen, correct_specimen, decide_specimen
from accessions.specimens import update_rejection_reason as reword
from catalog.models import SpecimenType
from catalog.services import update_specimen_type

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


def adding(actor, accession, subject, specimen_type, **values):
    return add_specimen(
        actor=actor,
        accession_id=accession.pk,
        subject=subject.pk,
        specimen_type=specimen_type.pk,
        type_shown=specimen_type.name,
        coolant_state="cold",
        **values,
    )


@pytest.mark.django_db(transaction=True)
def test_specimens_saved_at_once_take_distinct_consecutive_places(
    make_user, accession, subject, serum
):
    actors = [make_user(f"rec{n}", "technologist") for n in range(4)]
    start = threading.Barrier(len(actors))

    def worker(actor):
        start.wait(WAIT)
        return [adding(actor, accession, subject, serum).code for _ in range(5)]

    with ThreadPoolExecutor(len(actors)) as pool:
        results = [in_thread(pool, lambda a=a: worker(a)) for a in actors]
        codes = [code for result in results for code in result.result(60)]
    expected = {f"{accession.number}-{n}" for n in range(1, 21)}
    assert set(codes) == expected and len(codes) == 20
    assert sorted(Specimen.objects.values_list("sequence", flat=True)) == list(range(1, 21))


@pytest.mark.django_db(transaction=True)
def test_a_specimen_saved_while_the_accession_is_being_cancelled_waits_and_is_refused(
    cs, tech, accession, subject, serum
):
    cancelled, release = threading.Event(), threading.Event()

    def cancel():
        with transaction.atomic():
            cancel_accession(
                actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice"
            )
            cancelled.set()
            assert release.wait(WAIT)

    pids = {}

    def add():
        pids["add"] = backend_pid()
        try:
            adding(tech, accession, subject, serum)
        except ValidationError as error:
            return error.messages
        return None

    with ThreadPoolExecutor(2) as pool:
        canceller = in_thread(pool, cancel)
        assert cancelled.wait(WAIT)
        adder = in_thread(pool, add)
        deadline = time.monotonic() + WAIT
        while "add" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["add"]), "the specimen did not wait for the cancellation"
        finally:
            release.set()
        canceller.result(WAIT)
        assert adder.result(WAIT) == [CANCELLED]
    assert not Specimen.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_cancellation_waits_for_a_specimen_being_saved_and_keeps_it(
    cs, tech, accession, subject, serum
):
    added, release = threading.Event(), threading.Event()
    pids = {}

    def add():
        with transaction.atomic():
            adding(tech, accession, subject, serum, decision="accepted")
            added.set()
            assert release.wait(WAIT)

    def cancel():
        pids["cancel"] = backend_pid()
        cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")

    with ThreadPoolExecutor(2) as pool:
        adder = in_thread(pool, add)
        assert added.wait(WAIT)
        canceller = in_thread(pool, cancel)
        deadline = time.monotonic() + WAIT
        while "cancel" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["cancel"]), "the cancellation did not wait"
        finally:
            release.set()
        adder.result(WAIT)
        canceller.result(WAIT)
    specimen = Specimen.objects.get()
    assert specimen.code == f"{accession.number}-1"
    assert Accession.objects.get(pk=accession.pk).is_cancelled


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("record", ["type", "reason"])
def test_retiring_or_rewording_waits_for_a_save_that_chose_it(
    record, sup, tech, accession, subject, serum, leaked
):
    def change():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '300ms'")
            if record == "type":
                update_specimen_type(
                    actor=sup,
                    specimen_type_id=serum.pk,
                    expected_revision=1,
                    reason="Gone",
                    is_active=False,
                )
            else:
                reword(
                    actor=sup, reason_id=leaked.pk, expected_revision=1, reason="x", label="Leak"
                )

    with ThreadPoolExecutor(1) as pool, transaction.atomic():
        adding(
            tech,
            accession,
            subject,
            serum,
            decision="rejected",
            rejection_reason=leaked.pk,
            reason_shown=leaked.label,
            rejection_note="Empty",
        )
        with pytest.raises(OperationalError, match="lock timeout"):
            in_thread(pool, change).result(WAIT)


# --- Stress -------------------------------------------------------------------------------------


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) in ("40P01",)


@pytest.mark.django_db(transaction=True)
def test_ordinary_operations_at_once_never_deadlock(make_user, receive, rex, cs, serum, edta):
    seconds = float(os.environ.get("STRESS_SECONDS", "8"))
    accessions = [receive(animals=[rex]) for _ in range(2)]
    reasons = [RejectionReason.objects.create(code=f"R{n}", label=f"Reason {n}") for n in range(2)]
    types = [serum, edta]
    recorders = [make_user(f"t{n}", "technologist") for n in range(2)]
    correctors = [make_user(f"c{n}", "client_services") for n in range(2)]
    keeper = make_user("keeper", "supervisor")
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": []}
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def one(kind, rng):
        accession = Accession.objects.get(pk=rng.choice(accessions).pk)
        subject = accession.subjects.get()
        specimen_type = SpecimenType.objects.get(pk=rng.choice(types).pk)
        reason = RejectionReason.objects.get(pk=rng.choice(reasons).pk)
        if kind == "add":
            values = rng.choice(
                [
                    {},
                    {"decision": "accepted"},
                    {
                        "decision": "rejected",
                        "rejection_reason": reason.pk,
                        "reason_shown": reason.label,
                        "rejection_note": "Empty",
                    },
                ]
            )
            adding(rng.choice(recorders), accession, subject, specimen_type, **values)
        elif kind == "decide":
            pending = Specimen.objects.filter(decision="pending").order_by("?").first()
            if pending is not None:
                decide_specimen(
                    actor=rng.choice(recorders),
                    specimen_id=pending.pk,
                    expected_revision=pending.revision,
                    decision="rejected",
                    rejection_reason=reason.pk,
                    reason_shown=reason.label,
                    rejection_note="Leaked",
                )
        elif kind == "correct":
            found = Specimen.objects.exclude(decision="pending").order_by("?").first()
            if found is not None:
                correct_specimen(
                    actor=rng.choice(correctors),
                    specimen_id=found.pk,
                    expected_revision=found.revision,
                    reason="Recount",
                    containers=rng.randint(1, 9),
                    specimen_type=specimen_type.pk,
                    type_shown=specimen_type.name,
                )
        elif kind == "accession":
            correct_accession(
                actor=rng.choice(correctors),
                accession_id=accession.pk,
                expected_revision=accession.revision,
                reason="Reference",
                client_reference=f"REF-{rng.randint(1, 10**6)}",
            )
        elif kind == "reason":
            reword(
                actor=keeper,
                reason_id=reason.pk,
                expected_revision=reason.revision,
                reason="Wording",
                label=f"Reason {reason.code} {rng.randint(1, 10**6)}",
            )
        elif kind == "type":
            update_specimen_type(
                actor=keeper,
                specimen_type_id=specimen_type.pk,
                expected_revision=specimen_type.revision,
                reason="Container",
                container=f"Tube {rng.randint(1, 10**6)}",
            )

    def worker(seed, kinds):
        rng = random.Random(seed)
        while time.monotonic() < stop:
            kind = rng.choice(kinds)
            try:
                one(kind, rng)
            except ValidationError, PermissionDenied:
                outcome = "refused"
            except OperationalError as error:
                outcome = "deadlocks" if _is_deadlock(error) else "errors"
                if outcome == "errors":
                    with lock:
                        counts["errors"].append(repr(error))
                    continue
            else:
                outcome = "done"
            with lock:
                counts[outcome] += 1

    plans = [
        ("add", "decide"),
        ("add", "correct"),
        ("correct", "accession"),
        ("decide", "reason"),
        ("add", "type"),
        ("correct", "type", "reason", "accession"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [in_thread(pool, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(f"stress {seconds:g}s: {counts}")  # shown with -rP, for the handoff's counts
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert counts["done"] > 20, counts
    codes = list(Specimen.objects.values_list("accession_id", "sequence"))
    assert len(codes) == len(set(codes))
