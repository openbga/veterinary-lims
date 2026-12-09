"""Code maps saved at the same moment, on PostgreSQL with real concurrent transactions: the key's
lock decides overlapping maps one after the other, an import and a single save of one key never
both win, different keys never wait for each other, and ordinary operations made at once never
deadlock.

Each thread has its own connection and closes it. To make one transaction really hold the key's
lock while another asks for it, `_refuse_overlap` (called by the services holding the key's lock)
is wrapped so that the first caller waits on an event. Synthetic data only. Days come from
`services.today()`.
"""

import csv
import io
import itertools
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, connection, connections, transaction

from core.models import AuditEvent
from terminology import importing, services
from terminology.models import CodeMap

pytestmark = pytest.mark.django_db(transaction=True)

WAIT = 20
STRESS_SECONDS = 10
WORKERS = 4
SYSTEM = "Example terms"


def in_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def waiting_for_a_key_lock(seconds=WAIT):
    """Whether some backend of this database is seen waiting for an advisory lock."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND wait_event_type = 'Lock' AND wait_event = 'advisory'"
            )
            if cursor.fetchone()[0]:
                return True
        time.sleep(0.05)
    return False


def is_deadlock(error):
    cause = getattr(error, "__cause__", None)
    return getattr(cause, "sqlstate", None) == "40P01" or "deadlock detected" in str(error)


class Pause:
    """Makes the first transaction to reach the overlap check after `arm()` wait, holding the
    key's lock, until `release` is set. Disarmed, it waits for nothing (the setup of a test)."""

    def __init__(self, monkeypatch):
        self.locked = threading.Event()
        self.release = threading.Event()
        self.holder_pid = None
        self._mutex = threading.Lock()
        self._taken = True
        real = services._refuse_overlap

        def wrapper(code_map):
            with self._mutex:
                first, self._taken = not self._taken, True
            if first:
                self.holder_pid = backend_pid()
                self.locked.set()
                assert self.release.wait(WAIT), "the held transaction was never released"
            return real(code_map)

        monkeypatch.setattr(services, "_refuse_overlap", wrapper)

    def arm(self):
        self._taken = False


@pytest.fixture
def pause(monkeypatch):
    held = Pause(monkeypatch)
    yield held
    held.release.set()  # never leave a thread waiting if a test fails


@pytest.fixture
def keepers(make_user):
    return [make_user(f"keeper-{n}", "supervisor") for n in range(WORKERS)]


def values(day, **given):
    return {
        "local_kind": "species",
        "local_code": "DOG",
        "system": SYSTEM,
        "code": "EX-1",
        "valid_from": day - timedelta(days=30),
        **given,
    }


def file_of(day, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(importing.NAMES)
    for row in rows:
        merged = {
            "kind": "species",
            "local_code": "DOG",
            "system": SYSTEM,
            "code": "EX-1",
            "display": "",
            "release": "",
            "valid_from": (day - timedelta(days=30)).isoformat(),
            "valid_to": "",
            "note": "",
            **row,
        }
        writer.writerow([merged[name] for name in importing.NAMES])
    return out.getvalue().encode()


def outcome(future):
    """The result of a thread's work, or the exception that ended it."""
    try:
        return future.result(WAIT)
    except Exception as error:  # noqa: BLE001 - the test inspects it
        return error


# (a) two overlapping maps for one key, saved at once --------------------------------------------


def test_two_overlapping_maps_saved_at_once_leave_exactly_one(keepers, day, pause):
    first, second = keepers[:2]
    barrier = threading.Barrier(2)
    pause.arm()

    def save(actor, **given):
        barrier.wait(WAIT)
        return services.create_map(actor=actor, **values(day, **given))

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = in_thread(pool, lambda: save(first, code="EX-A"))
        two = in_thread(
            pool, lambda: save(second, code="EX-B", valid_from=day - timedelta(days=10))
        )
        assert pause.locked.wait(WAIT)  # one of them holds the key's lock
        assert waiting_for_a_key_lock(), "the other did not wait for the key's lock"
        assert not (one.done() and two.done())
        pause.release.set()
        results = [outcome(one), outcome(two)]
    saved = [r for r in results if isinstance(r, CodeMap)]
    refused = [r for r in results if isinstance(r, ValidationError)]
    assert len(saved) == 1 and len(refused) == 1, results
    assert "already has a map" in " ".join(refused[0].messages)
    assert CodeMap.objects.count() == 1 and CodeMap.objects.get().code == saved[0].code
    assert AuditEvent.objects.filter(action="codemap.created").count() == 1


def test_two_maps_that_touch_saved_at_once_are_both_saved(keepers, day, pause):
    middle = day + timedelta(days=10)
    barrier = threading.Barrier(2)
    pause.arm()

    def save(actor, **given):
        barrier.wait(WAIT)
        return services.create_map(actor=actor, **values(day, **given))

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = in_thread(pool, lambda: save(keepers[0], valid_to=middle))
        two = in_thread(pool, lambda: save(keepers[1], valid_from=middle, code="EX-B"))
        assert pause.locked.wait(WAIT)
        assert waiting_for_a_key_lock()
        pause.release.set()
        results = [outcome(one), outcome(two)]
    assert all(isinstance(r, CodeMap) for r in results), results
    assert CodeMap.objects.count() == 2


def test_a_system_in_other_capitals_waits_for_the_same_key(keepers, day, pause):
    barrier = threading.Barrier(2)
    pause.arm()

    def save(actor, **given):
        barrier.wait(WAIT)
        return services.create_map(actor=actor, **values(day, **given))

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = in_thread(pool, lambda: save(keepers[0], system="Example terms"))
        two = in_thread(pool, lambda: save(keepers[1], system="EXAMPLE TERMS", code="EX-B"))
        assert pause.locked.wait(WAIT)
        assert waiting_for_a_key_lock(), "the same key in other capitals did not wait"
        pause.release.set()
        results = [outcome(one), outcome(two)]
    assert sorted(type(r).__name__ for r in results) == ["CodeMap", "ValidationError"]
    assert CodeMap.objects.count() == 1


def test_moving_an_end_and_adding_the_map_it_would_run_into_leave_exactly_one(
    keepers, add_map, day, pause
):
    """The update and the creation take the same key lock: whichever is second sees the first."""
    middle = day + timedelta(days=10)
    existing = add_map(valid_to=middle)
    barrier = threading.Barrier(2)

    def move():
        barrier.wait(WAIT)
        return services.update_map(
            actor=keepers[0],
            map_id=existing.pk,
            expected_revision=1,
            reason="Longer",
            valid_to=middle + timedelta(days=10),
        )

    def add():
        barrier.wait(WAIT)
        return services.create_map(actor=keepers[1], **values(day, valid_from=middle, code="EX-B"))

    pause.arm()
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = in_thread(pool, move)
        two = in_thread(pool, add)
        assert pause.locked.wait(WAIT)
        assert waiting_for_a_key_lock()
        pause.release.set()
        results = [outcome(one), outcome(two)]
    saved = [r for r in results if isinstance(r, CodeMap)]
    refused = [r for r in results if isinstance(r, ValidationError)]
    assert len(saved) == 1 and len(refused) == 1, results
    assert "already has a map" in " ".join(refused[0].messages)
    assert CodeMap.objects.count() in (1, 2)
    maps = list(CodeMap.objects.all())
    assert not any(services.overlaps(a, b) for a, b in itertools.combinations(maps, 2)), (
        "two maps of one key are in use on the same day"
    )


def test_two_raw_inserts_of_overlapping_maps_are_decided_by_the_trigger(make_user, day):
    """The database's own check, with no service: the second insert waits for the first
    transaction's lock and then sees what it committed."""
    keeper = make_user("keeper", "supervisor")
    inserted, release = threading.Event(), threading.Event()
    sql = (
        "INSERT INTO terminology_codemap (local_kind, local_code, system, code, display, "
        "system_release, valid_from, valid_to, note, is_demo, revision, created_at, "
        "created_by_id) VALUES ('species', 'DOG', %s, %s, '', '', %s, NULL, '', false, 1, "
        "now(), %s)"
    )

    def first():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, [SYSTEM, "EX-A", day - timedelta(days=30), keeper.pk])
            inserted.set()
            assert release.wait(WAIT)

    def second():
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(sql, ["EXAMPLE TERMS", "EX-B", day - timedelta(days=10), keeper.pk])

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = in_thread(pool, first)
        assert inserted.wait(WAIT)
        two = in_thread(pool, second)
        try:
            assert waiting_for_a_key_lock(), "the second insert did not wait"
            assert not two.done()
        finally:
            release.set()
        one.result(WAIT)
        error = outcome(two)
    assert isinstance(error, IntegrityError), error
    assert "in use on some of the same days" in str(error)
    assert CodeMap.objects.get().code == "EX-A"


# (b) an import against a single save of the same key ---------------------------------------


@pytest.mark.parametrize("import_first", [True, False], ids=["import-first", "single-first"])
def test_an_import_and_a_single_save_of_one_key_never_both_win(keepers, day, pause, import_first):
    importer, single = keepers[:2]
    data = file_of(day, [{"code": "EX-FILE"}, {"local_code": "CAT", "code": "EX-FILE-2"}])
    token = importing.preview_file(actor=importer, data=data).token
    assert token
    pause.arm()

    def run_import():
        return importing.commit_file(actor=importer, data=data, token=token)

    def run_single():
        return services.create_map(
            actor=single, **values(day, code="EX-SINGLE", valid_from=day - timedelta(days=5))
        )

    first, second = (run_import, run_single) if import_first else (run_single, run_import)
    with ThreadPoolExecutor(max_workers=2) as pool:
        held = in_thread(pool, first)
        assert pause.locked.wait(WAIT)
        waiter = in_thread(pool, second)
        try:
            assert waiting_for_a_key_lock(), "the second did not wait for the key"
            assert not waiter.done()
        finally:
            pause.release.set()
        results = {"import": None, "single": None}
        which = ("import", "single") if import_first else ("single", "import")
        results[which[0]] = outcome(held)
        results[which[1]] = outcome(waiter)
    winner, loser = ("import", "single") if import_first else ("single", "import")
    assert not isinstance(results[winner], Exception), results
    assert isinstance(results[loser], ValidationError), results
    message = " ".join(results[loser].messages)
    if loser == "single":
        assert "already has a map" in message
        assert CodeMap.objects.filter(local_code="DOG").count() == 1
        assert CodeMap.objects.filter(local_code="DOG").get().code == "EX-FILE"
        assert CodeMap.objects.count() == 2  # the file's two rows
        assert AuditEvent.objects.filter(action="codemap.file_imported").count() == 1
    else:
        assert message == importing.STALE
        assert CodeMap.objects.count() == 1  # only the single save: nothing of the file
        assert CodeMap.objects.get().code == "EX-SINGLE"
        assert not AuditEvent.objects.filter(action="codemap.file_imported").exists()


# (c) an import and a single save of different keys --------------------------------------------


@pytest.mark.parametrize("import_first", [True, False], ids=["import-held", "single-held"])
@pytest.mark.parametrize("same_actor", [False, True], ids=["two-keepers", "one-keeper"])
def test_an_import_and_a_single_save_of_different_keys_both_succeed_without_waiting(
    keepers, day, pause, import_first, same_actor
):
    importer = keepers[0]
    single = keepers[0] if same_actor else keepers[1]
    data = file_of(day, [{"local_code": "CAT", "code": "EX-FILE"}])
    token = importing.preview_file(actor=importer, data=data).token
    pause.arm()

    def run_import():
        return importing.commit_file(actor=importer, data=data, token=token)

    def run_single():
        return services.create_map(actor=single, **values(day, local_code="DOG"))

    first, second = (run_import, run_single) if import_first else (run_single, run_import)
    with ThreadPoolExecutor(max_workers=2) as pool:
        held = in_thread(pool, first)
        assert pause.locked.wait(WAIT)
        other = in_thread(pool, second)
        try:
            # The other transaction does not wait for the held one: it finishes while the
            # first still holds its key.
            other_result = other.result(WAIT)
            assert not held.done()
        finally:
            pause.release.set()
        held_result = held.result(WAIT)
    assert other_result and held_result
    assert sorted(CodeMap.objects.values_list("local_code", flat=True)) == ["CAT", "DOG"]
    assert AuditEvent.objects.filter(action="codemap.file_imported").count() == 1


def test_two_imports_of_different_keys_both_succeed(keepers, day, pause):
    one_file = file_of(day, [{"local_code": "CAT"}, {"local_code": "PIG"}])
    two_file = file_of(day, [{"local_code": "OWL"}, {"local_code": "EEL"}])
    tokens = [
        importing.preview_file(actor=keepers[0], data=one_file).token,
        importing.preview_file(actor=keepers[1], data=two_file).token,
    ]
    pause.arm()
    with ThreadPoolExecutor(max_workers=2) as pool:
        held = in_thread(
            pool, lambda: importing.commit_file(actor=keepers[0], data=one_file, token=tokens[0])
        )
        assert pause.locked.wait(WAIT)
        other = in_thread(
            pool, lambda: importing.commit_file(actor=keepers[1], data=two_file, token=tokens[1])
        )
        try:
            other.result(WAIT)
            assert not held.done()
        finally:
            pause.release.set()
        held.result(WAIT)
    assert CodeMap.objects.count() == 4


def test_two_imports_that_share_a_key_in_opposite_orders_do_not_deadlock(keepers, day):
    """The files name their keys in opposite orders: each import takes every key's lock in
    ascending lock-key order before its first row, so neither waits on the other in a circle."""
    rows = [{"local_code": code} for code in ("DOG", "CAT", "PIG", "OWL")]
    one = file_of(day, rows)
    two = file_of(
        day,
        [
            {**row, "code": "EX-2", "valid_from": (day - timedelta(days=60)).isoformat(),
             "valid_to": (day - timedelta(days=45)).isoformat()}
            for row in reversed(rows)
        ],
    )  # fmt: skip
    tokens = [
        importing.preview_file(actor=keepers[0], data=one).token,
        importing.preview_file(actor=keepers[1], data=two).token,
    ]
    barrier = threading.Barrier(2)

    def run(actor, data, token):
        barrier.wait(WAIT)
        return importing.commit_file(actor=actor, data=data, token=token)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            in_thread(pool, lambda: run(keepers[0], one, tokens[0])),
            in_thread(pool, lambda: run(keepers[1], two, tokens[1])),
        ]
        results = [outcome(f) for f in futures]
    assert not any(isinstance(r, OperationalError) for r in results), results
    # Whichever commits second finds the other's maps on the keys it previewed: stale.
    assert sorted(type(r).__name__ for r in results) == ["Preview", "ValidationError"], results
    stale = next(r for r in results if isinstance(r, ValidationError))
    assert stale.messages == [importing.STALE]
    assert CodeMap.objects.count() == 4


# (d) a stress run of ordinary operations ------------------------------------------------------


def test_ordinary_operations_made_at_once_never_deadlock(keepers, day):  # noqa: C901
    """For about ten seconds, four sessions create, end, correct and import maps of a few
    overlapping keys. A refusal (an overlap, a stale revision, a stale preview, an end that can no
    longer move) is an answer; a deadlock, or any other database error, fails the test."""
    keys = [
        ("species", "DOG", "Example terms"),
        ("species", "DOG", "EXAMPLE TERMS"),  # the same key, in other capitals
        ("species", "CAT", "Example terms"),
        ("species", "PIG", "Example terms"),
        ("species", "OWL", "Example terms"),
        ("breed", "DOG/BEAGLE", "Example terms"),
        ("test", "CBC", "LOINC"),
    ]
    deadlocks, unexpected = [], []
    counts = Counter()
    guard = threading.Lock()
    stop = time.monotonic() + STRESS_SECONDS
    sequence = itertools.count(1)

    def note(name):
        with guard:
            counts[name] += 1

    def create(actor, rng):
        kind, code, system = rng.choice(keys)
        start = day + timedelta(days=rng.randint(-20, 20))
        end = start + timedelta(days=rng.randint(1, 8)) if rng.random() < 0.8 else None
        services.create_map(
            actor=actor,
            local_kind=kind,
            local_code=code,
            system=system,
            code=f"EX-{next(sequence)}",
            valid_from=start,
            valid_to=end,
        )

    def end_one(actor, rng):
        rows = list(CodeMap.objects.values_list("pk", "revision"))
        if not rows:
            return create(actor, rng)
        pk, revision = rng.choice(rows)
        services.update_map(
            actor=actor,
            map_id=pk,
            expected_revision=revision,
            reason="Ended",
            valid_to=day + timedelta(days=rng.randint(0, 25)),
        )

    def correct(actor, rng):
        rows = list(CodeMap.objects.values_list("pk", "revision"))
        if not rows:
            return create(actor, rng)
        pk, revision = rng.choice(rows)
        services.update_map(
            actor=actor,
            map_id=pk,
            expected_revision=revision,
            reason="Corrected",
            display=f"Display {next(sequence)}",
        )

    def import_some(actor, rng):
        chosen = rng.sample(keys, rng.randint(1, 2))
        rows = []
        for kind, code, system in chosen:
            start = day + timedelta(days=rng.randint(-20, 20))
            rows.append(
                {
                    "kind": kind,
                    "local_code": code,
                    "system": system,
                    "code": f"EX-{next(sequence)}",
                    "valid_from": start.isoformat(),
                    "valid_to": (start + timedelta(days=rng.randint(1, 8))).isoformat()
                    if rng.random() < 0.8
                    else "",
                }
            )
        data = file_of(day, rows)
        preview = importing.preview_file(actor=actor, data=data)
        if rng.random() < 0.3:
            time.sleep(rng.random() * 0.05)  # let another change land between the two
        if not preview.token:
            raise ValidationError("The preview issued no token.")
        importing.commit_file(actor=actor, data=data, token=preview.token)

    operations = [create, create, create, end_one, correct, import_some, import_some, import_some]

    def worker(n):
        rng = random.Random(1000 + n)
        actor = keepers[n]
        try:
            while time.monotonic() < stop:
                operation = rng.choice(operations)
                try:
                    operation(actor, rng)
                except ValidationError:
                    note("refused")
                except OperationalError as error:
                    with guard:
                        (deadlocks if is_deadlock(error) else unexpected).append(repr(error))
                except Exception as error:  # noqa: BLE001 - anything else is a failure
                    with guard:
                        unexpected.append(f"{operation.__name__}: {error!r}")
                else:
                    note(operation.__name__)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(worker, n) for n in range(WORKERS)]
        for future in futures:
            future.result(STRESS_SECONDS + WAIT * 3)
    print(f"stress run: {dict(counts)}")
    assert not deadlocks, f"deadlocks: {deadlocks[:3]}"
    assert not unexpected, f"unexpected errors ({len(unexpected)}): {unexpected[:3]}"
    assert counts["create"] + counts["import_some"] > 0 and counts["refused"] > 0, counts

    # What was saved is consistent: no two maps of a key in use on the same day, one creation
    # event for every map, one update event for every revision after the first.
    by_key = {}
    for code_map in CodeMap.objects.all():
        by_key.setdefault(
            (code_map.local_kind, code_map.local_code, code_map.system.lower()), []
        ).append(code_map)
    for found in by_key.values():
        for a, b in itertools.combinations(found, 2):
            assert not services.overlaps(a, b), (a.pk, b.pk)
    events = AuditEvent.objects.filter(object_type="terminology.codemap")
    assert events.filter(action="codemap.created").count() == CodeMap.objects.count()
    updated = Counter(events.filter(action="codemap.updated").values_list("object_id", flat=True))
    for code_map in CodeMap.objects.all():
        assert updated[str(code_map.pk)] == code_map.revision - 1, code_map.pk
    summaries = AuditEvent.objects.filter(action="codemap.file_imported").count()
    assert summaries == counts["import_some"]
