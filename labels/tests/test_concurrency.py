"""Label prints and label size saves made at the same moment by several transactions, on PostgreSQL:
two prints together, a print against a specimen change, a print against a size save (the print
shares the size row, the save takes it), two first size saves, the reverse of a migration against a
print under way, and a stress run of ordinary operations with no deadlock.

STRESS_SECONDS (default 3) sets how long the stress run lasts; run it with 20 for a release check.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, OperationalError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimen_selectors import accession_specimens
from accessions.specimens import add_specimen, correct_specimen, decide_specimen
from animals.models import Animal
from animals.services import update_animal
from catalog.models import SpecimenType
from catalog.services import update_specimen_type
from core.models import AuditEvent
from labels.models import LabelPrint, LabelSettings, PrintedSpecimen
from labels.services import (
    SIZE_REVISION,
    label_settings,
    print_claim,
    print_labels,
    update_label_size,
)

WAIT = 15

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db(transaction=True)


class RolledBack(Exception):
    pass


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


def wait_for(pids, name):
    deadline = time.monotonic() + WAIT
    while name not in pids and time.monotonic() < deadline:
        time.sleep(0.01)
    return pids[name]


def claim_of(accession):
    return print_claim(accession, list(accession_specimens(accession)), label_settings())


def printing(actor, accession, specimens, shown, copies=1):
    return print_labels(
        actor=actor,
        accession_id=accession.pk,
        specimens=[specimen.pk for specimen in specimens],
        copies=copies,
        shown=shown,
    )


def sizing(actor, revision, width, height="25.4", reason="New stock"):
    return update_label_size(
        actor=actor,
        expected_revision=revision,
        width_mm=width,
        height_mm=height,
        reason=reason,
    )


def refusal(work):
    """The messages of the ValidationError `work` raises, or None when it goes through."""
    try:
        work()
    except ValidationError as error:
        return error.messages
    return None


# --- Prints together ----------------------------------------------------------------------------


def test_two_prints_at_once_both_go_ahead_and_are_recorded(add, accession, cs, tech):
    specimens = [add(), add()]
    shown = claim_of(accession)
    start = threading.Barrier(2)

    def worker(actor):
        start.wait(WAIT)
        return printing(actor, accession, specimens, shown, copies=2)[0].pk

    with ThreadPoolExecutor(2) as pool:
        results = [in_thread(pool, lambda a=a: worker(a)) for a in (cs, tech)]
        pks = [result.result(WAIT * 2) for result in results]
    assert len(set(pks)) == 2
    assert LabelPrint.objects.count() == 2
    assert PrintedSpecimen.objects.count() == 4
    assert {print_.printed_by_id for print_ in LabelPrint.objects.all()} == {cs.pk, tech.pk}
    assert AuditEvent.objects.filter(action="labels.printed").count() == 2


def test_many_prints_at_once_never_deadlock(make_user, add, accession):
    specimens = [add() for _ in range(3)]
    shown = claim_of(accession)
    actors = [make_user(f"p{n}", "technologist") for n in range(6)]
    start = threading.Barrier(len(actors))

    def worker(actor):
        start.wait(WAIT)
        return [printing(actor, accession, specimens[: n + 1], shown)[0].pk for n in range(3)]

    with ThreadPoolExecutor(len(actors)) as pool:
        results = [in_thread(pool, lambda a=a: worker(a)) for a in actors]
        pks = [pk for result in results for pk in result.result(WAIT * 2)]
    assert len(set(pks)) == len(actors) * 3 == LabelPrint.objects.count()


# --- A print against a change to a specimen -----------------------------------------------------


# Ruled (L01): a print decides under the accession's lock and its specimens', so it waits for a
# specimen decision under way and is then refused as changed (before, it went ahead on the old
# claim).
def test_a_print_waits_for_a_specimen_decision_under_way_and_is_then_refused_as_changed(
    add, accession, cs, tech
):
    specimen = add()
    shown = claim_of(accession)
    deciding, release, pids = threading.Event(), threading.Event(), {}

    def decide():
        with transaction.atomic():
            decide_specimen(
                actor=tech,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                decision="accepted",
            )
            deciding.set()
            assert release.wait(WAIT)

    def print_():
        pids["print"] = backend_pid()
        return refusal(lambda: printing(cs, accession, [specimen], shown))

    with ThreadPoolExecutor(2) as pool:
        decision = in_thread(pool, decide)
        assert deciding.wait(WAIT)
        printed = in_thread(pool, print_)
        try:
            assert waiting_on_a_lock(wait_for(pids, "print")), "the print did not wait"
        finally:
            release.set()
        decision.result(WAIT)
        refused = printed.result(WAIT)
    assert refused is not None and specimen.code in refused[0]
    assert refused[0].startswith("A specimen changed")
    assert not LabelPrint.objects.exists()


# Ruled (L01): a rejection or a cancellation waits for a print under way, which is recorded first.
@pytest.mark.parametrize("change", ["reject", "cancel"])
def test_a_rejection_or_cancellation_waits_for_a_print_under_way_and_comes_after_it(
    add, accession, cs, sup, leaked, change
):
    specimen = add()
    shown = claim_of(accession)
    reason = leaked
    printed, release, pids = threading.Event(), threading.Event(), {}

    def print_():
        with transaction.atomic():
            printing(cs, accession, [specimen], shown)
            printed.set()
            assert release.wait(WAIT)

    def alter():
        pids["change"] = backend_pid()
        if change == "cancel":
            return cancel_accession(
                actor=sup,
                accession_id=accession.pk,
                expected_revision=Accession.objects.get(pk=accession.pk).revision,
                reason="Duplicate",
            )
        return decide_specimen(
            actor=sup,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            decision="rejected",
            rejection_reason=reason.pk,
            reason_shown=reason.label,
            rejection_note="Leaking",
        )

    with ThreadPoolExecutor(2) as pool:
        printing_ = in_thread(pool, print_)
        assert printed.wait(WAIT)
        altered = in_thread(pool, alter)
        try:
            assert waiting_on_a_lock(wait_for(pids, "change")), "the change did not wait"
        finally:
            release.set()
        printing_.result(WAIT)
        altered.result(WAIT)
    action = "accession.cancelled" if change == "cancel" else "specimen.decided"
    assert LabelPrint.objects.get().printed_at <= AuditEvent.objects.get(action=action).occurred_at
    with pytest.raises(ValidationError):  # and no label after it
        printing(cs, accession, [specimen], claim_of(accession))
    assert LabelPrint.objects.count() == 1


def _print_against_change(change, specimen, shown, accession, cs, tech):
    """A print of `specimen` and a change to it, started together; the print's refusal (or None)
    and the changed specimen."""
    start = threading.Barrier(2)

    def print_():
        start.wait(WAIT)
        return refusal(lambda: printing(cs, accession, [specimen], shown))

    def alter():
        start.wait(WAIT)
        if change == "decide":
            return decide_specimen(
                actor=tech,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                decision="accepted",
            )
        return correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            reason="Recount",
            containers=4,
        )

    with ThreadPoolExecutor(2) as pool:
        printed = in_thread(pool, print_)
        altered = in_thread(pool, alter)
        refused = printed.result(WAIT * 2)  # any error other than a refusal raises here
        return refused, altered.result(WAIT * 2)


@pytest.mark.parametrize("change", ["decide", "correct"])
def test_a_print_and_a_specimen_change_at_once_never_deadlock(add, accession, cs, tech, change):
    outcomes = {"printed": 0, "changed": 0}
    for _round in range(10):
        specimen = add() if change == "decide" else add(decision="accepted")
        shown = claim_of(accession)
        refused, changed = _print_against_change(change, specimen, shown, accession, cs, tech)
        assert changed.revision == specimen.revision + 1
        if refused is None:
            outcomes["printed"] += 1
        else:
            assert len(refused) == 1 and refused[0].startswith("A specimen changed")
            assert specimen.code in refused[0]
            outcomes["changed"] += 1
    assert LabelPrint.objects.count() == outcomes["printed"]
    assert sum(outcomes.values()) == 10


# --- A print against a size save ----------------------------------------------------------------


def test_a_print_waits_for_a_size_save_under_way_and_is_then_refused_as_changed(
    add, accession, cs, sup
):
    specimen = add()
    sizing(sup, 1, "57")
    shown = claim_of(accession)
    saved, release, pids = threading.Event(), threading.Event(), {}

    def save():
        with transaction.atomic():
            sizing(sup, 2, "60")
            saved.set()
            assert release.wait(WAIT)

    def print_():
        pids["print"] = backend_pid()
        return refusal(lambda: printing(cs, accession, [specimen], shown))

    with ThreadPoolExecutor(2) as pool:
        saving = in_thread(pool, save)
        assert saved.wait(WAIT)
        printed = in_thread(pool, print_)
        try:
            assert waiting_on_a_lock(wait_for(pids, "print")), "the print did not wait"
        finally:
            release.set()
        saving.result(WAIT)
        refused = printed.result(WAIT)
    assert refused is not None and "60 × 25.4 mm" in refused[0]
    assert not LabelPrint.objects.exists()
    assert LabelSettings.objects.get().revision == 3


def test_a_size_save_waits_for_a_print_under_way_which_keeps_the_size_it_read(
    add, accession, cs, sup
):
    specimen = add()
    sizing(sup, 1, "57")
    shown = claim_of(accession)
    printed, release, pids = threading.Event(), threading.Event(), {}

    def print_():
        with transaction.atomic():
            printing(cs, accession, [specimen], shown)
            printed.set()
            assert release.wait(WAIT)

    def save():
        pids["save"] = backend_pid()
        return sizing(sup, 2, "60").revision

    with ThreadPoolExecutor(2) as pool:
        printing_ = in_thread(pool, print_)
        assert printed.wait(WAIT)
        saving = in_thread(pool, save)
        try:
            assert waiting_on_a_lock(wait_for(pids, "save")), "the save did not wait"
        finally:
            release.set()
        printing_.result(WAIT)
        assert saving.result(WAIT) == 3
    stored = LabelPrint.objects.get()
    assert (str(stored.width_mm), str(stored.height_mm)) == ("57.0", "25.4")
    assert LabelSettings.objects.get().width_mm == 60


# Ruled (L02): the label size has a lock of its own (labels.services.SIZE_LOCK) whether or not its
# row was saved: a first size save waits for a print of the default size, which keeps the default
# (the save went ahead before).
def test_a_first_size_save_waits_for_a_print_of_the_default_size(add, accession, cs, sup):
    specimen = add()
    shown = claim_of(accession)  # the default size labels.0001 made, revision 1
    printed, release, pids = threading.Event(), threading.Event(), {}

    def print_():
        with transaction.atomic():
            printing(cs, accession, [specimen], shown)
            printed.set()
            assert release.wait(WAIT)

    def save():
        pids["save"] = backend_pid()
        return sizing(sup, 1, "57").revision

    with ThreadPoolExecutor(2) as pool:
        printing_ = in_thread(pool, print_)
        assert printed.wait(WAIT)
        saving = in_thread(pool, save)
        try:
            assert waiting_on_a_lock(wait_for(pids, "save")), "the save did not wait"
        finally:
            release.set()
        printing_.result(WAIT)
        assert saving.result(WAIT) == 2
    stored = LabelPrint.objects.get()
    assert (str(stored.width_mm), str(stored.height_mm)) == ("50.8", "25.4")
    with pytest.raises(ValidationError) as exc:  # the old claim is stale now
        printing(cs, accession, [specimen], shown)
    assert "size changed" in exc.value.messages[0]


def _two_first_saves(actors):
    start = threading.Barrier(2)

    def save(actor, width):
        start.wait(WAIT)
        return refusal(lambda: sizing(actor, 1, width))

    with ThreadPoolExecutor(2) as pool:
        first = in_thread(pool, lambda: save(actors[0], "57"))
        second = in_thread(pool, lambda: save(actors[1], "60"))
        # An IntegrityError or any other error would be raised by result().
        return [first.result(WAIT * 2), second.result(WAIT * 2)]


def test_two_first_size_saves_at_once_make_one_and_refuse_the_other_as_stale(make_user):
    actors = [make_user("sup-a", "supervisor"), make_user("sup-b", "admin")]
    for round_ in range(8):
        with connection.cursor() as cursor:
            cursor.execute("TRUNCATE labels_labelsettings")  # a first save again, row made anew
        results = _two_first_saves(actors)
        assert sorted(result is None for result in results) == [False, True], (round_, results)
        assert [result for result in results if result] == [[SIZE_REVISION]]
        assert LabelSettings.objects.get().revision == 2
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 8


# --- The reverse of a migration against a print under way ---------------------------------------


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'labels' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


@pytest.fixture
def restore():
    yield
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(executor.loader.graph.leaf_nodes())


def race(write, *, commit):
    """`write` run in a transaction kept open; the reverse of the labels migrations started
    meanwhile and seen waiting for it; then the writer commits or rolls back. Returns the
    reverse's error, or None."""
    written, release, pids = threading.Event(), threading.Event(), {}

    def writer():
        try:
            with transaction.atomic():
                write()
                written.set()
                assert release.wait(WAIT)
                if not commit:
                    raise RolledBack
        except RolledBack:
            pass

    def unapply():
        pids["migrate"] = backend_pid()
        try:
            migrate([("labels", None)])
        except DatabaseError as error:
            return error
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        writing = in_thread(pool, writer)
        assert written.wait(WAIT)
        reverse = in_thread(pool, unapply)
        try:
            assert waiting_on_a_lock(wait_for(pids, "migrate")), "the guard did not wait"
            assert not reverse.done()
        finally:
            release.set()
        writing.result(WAIT)
        return reverse.result(WAIT)


@pytest.fixture
def writers(add, accession, cs, sup):
    specimen = add()
    shown = claim_of(accession)
    return {
        "print": lambda: printing(cs, accession, [specimen], shown),
        "size": lambda: sizing(sup, 1, "57"),
    }


@pytest.mark.parametrize("kind", ["print", "size"])
def test_a_record_committed_while_the_guard_waits_refuses_the_reverse(restore, writers, kind):
    outcome = race(writers[kind], commit=True)
    assert outcome is not None and "manage.py migrate" in str(outcome)
    assert applied() == ["0001_label_size_and_prints", "0002_label_database_rules"]
    assert LabelPrint.objects.count() == (kind == "print")
    assert (LabelSettings.objects.get().revision > 1) == (kind == "size")


@pytest.mark.parametrize("kind", ["print", "size"])
def test_a_record_rolled_back_while_the_guard_waits_lets_the_reverse_go_ahead(
    restore, writers, kind
):
    assert race(writers[kind], commit=False) is None
    assert applied() == []
    assert "labels_labelprint" not in connection.introspection.table_names()


# --- Stress -------------------------------------------------------------------------------------


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) in ("40P01",)


def test_ordinary_operations_at_once_never_deadlock(make_user, receive, rex, cs, serum, edta):
    seconds = float(os.environ.get("STRESS_SECONDS", "3"))
    reason = RejectionReason.objects.create(code="LEAKED", label="Container leaked in transit")
    recorders = [make_user(f"t{n}", "technologist") for n in range(2)]
    correctors = [make_user(f"c{n}", "client_services") for n in range(2)]
    printers = [*recorders, *correctors, make_user("printer-sup", "supervisor")]
    keepers = [make_user("keeper", "supervisor"), make_user("boss", "admin")]
    types = [serum, edta]

    def new_accession():
        accession = receive(animals=[rex])
        subject = accession.subjects.get()
        for number in range(3):
            add_specimen(
                actor=cs,
                accession_id=accession.pk,
                subject=subject.pk,
                specimen_type=types[number % 2].pk,
                # The type's name as it stands: the run renames the types (as a form shows it).
                type_shown=SpecimenType.objects.get(pk=types[number % 2].pk).name,
                coolant_state="cold",
                **({"decision": "accepted"} if number == 1 else {}),
            )
        return accession.pk

    pool_ids = [new_accession() for _ in range(5)]
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": []}
    done_by = {}
    lock = threading.Lock()
    stop = time.monotonic() + seconds
    sizes = [("50.8", "25.4"), ("57", "25.4"), ("60", "30"), ("76.2", "50.8"), ("100", "50")]

    def one(kind, rng):
        with lock:
            accession_id = rng.choice(pool_ids)
        accession = Accession.objects.get(pk=accession_id)
        if kind == "print":
            specimens = list(accession_specimens(accession))
            chosen = rng.sample(specimens, rng.randint(1, len(specimens)))
            shown = print_claim(accession, specimens, label_settings())
            print_labels(
                actor=rng.choice(printers),
                accession_id=accession.pk,
                specimens=[specimen.pk for specimen in chosen],
                copies=rng.randint(1, 3),
                shown=shown,
            )
        elif kind == "decide":
            pending = Specimen.objects.filter(decision="pending").order_by("?").first()
            if pending is not None:
                rejecting = rng.random() < 0.25
                decide_specimen(
                    actor=rng.choice(recorders),
                    specimen_id=pending.pk,
                    expected_revision=pending.revision,
                    **(
                        {
                            "decision": "rejected",
                            "rejection_reason": reason.pk,
                            "reason_shown": reason.label,
                            "rejection_note": "Leaked",
                        }
                        if rejecting
                        else {"decision": "accepted"}
                    ),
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
                )
        elif kind == "size":
            current = label_settings()
            width, height = rng.choice(sizes)
            update_label_size(
                actor=rng.choice(keepers),
                expected_revision=current.revision,
                width_mm=width,
                height_mm=height,
                reason="Stock",
            )
        elif kind == "cancel":
            if rng.random() < 0.15 and not accession.is_cancelled:
                cancel_accession(
                    actor=rng.choice(correctors),
                    accession_id=accession.pk,
                    expected_revision=accession.revision,
                    reason="Entered twice",
                )
        elif kind == "receive":
            created = new_accession()
            with lock:
                pool_ids.append(created)
        elif kind == "rename":
            # A print holds the animal and the specimen type FOR SHARE (L01, L04): renames of both.
            if rng.random() < 0.5:
                animal = Animal.objects.get(pk=rex.pk)
                update_animal(
                    actor=cs,
                    animal_id=animal.pk,
                    expected_revision=animal.revision,
                    reason="Synthetic rename",
                    name=rng.choice(["Rex", "Rexford"]),
                )
            else:
                kind_of = SpecimenType.objects.get(pk=rng.choice(types).pk)
                update_specimen_type(
                    actor=keepers[0],
                    specimen_type_id=kind_of.pk,
                    expected_revision=kind_of.revision,
                    reason="Synthetic rename",
                    name=rng.choice([f"{kind_of.code} sample", f"{kind_of.code} tube"]),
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
                if not _is_deadlock(error):
                    with lock:
                        counts["errors"].append(f"{kind}: {error!r}")
                    continue
                outcome = "deadlocks"
            except Exception as error:  # noqa: BLE001 - any other error is a finding
                with lock:
                    counts["errors"].append(f"{kind}: {error!r}")
                continue
            else:
                outcome = "done"
                with lock:
                    done_by[kind] = done_by.get(kind, 0) + 1
            with lock:
                counts[outcome] += 1

    plans = [
        ("print", "decide"),
        ("print", "correct"),
        ("print", "size"),
        ("print", "print", "cancel", "receive"),
        ("size", "correct", "decide"),
        ("print", "receive", "size"),
        ("print", "rename", "decide"),  # Ruled (L01): renames under way against prints
    ]
    with ThreadPoolExecutor(len(plans)) as executor:
        futures = [in_thread(executor, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(f"stress {seconds:g}s: {counts} done by kind: {done_by}")  # shown with -rP
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert counts["done"] > 20, counts
    assert done_by.get("print", 0) > 0, done_by
    # What was recorded is consistent: one audit event per print, each with its items in place.
    prints = list(LabelPrint.objects.prefetch_related("items"))
    events = {
        event.object_id: event for event in AuditEvent.objects.filter(action="labels.printed")
    }
    assert len(prints) == len(events) == done_by.get("print", 0)
    for label_print in prints:
        items = list(label_print.items.all())
        assert items and [item.position for item in items] == list(range(1, len(items) + 1))
        after = events[str(label_print.pk)].after
        assert after["specimens"] == [item.code for item in items]
        assert after["labels"] == len(items) * label_print.copies
    assert LabelSettings.objects.count() <= 1
    if LabelSettings.objects.exists():
        revision = LabelSettings.objects.get().revision
        assert AuditEvent.objects.filter(action="labels.size_set").count() == revision - 1


@pytest.mark.parametrize("first", ["order", "print"])
def test_order_and_print_wait_for_each_other_then_both_commit(
    first, add, accession, cs, tech, chem
):
    from accessions.tests.order_fixtures import place
    from accessions.tests.test_order_concurrency import race as race_order

    specimen = add(decision="accepted")
    shown = claim_of(accession)

    def order():
        return place(cs, specimen, chem)

    def print_specimen():
        return printing(tech, accession, [specimen], shown)

    if first == "order":
        race_order(order, print_specimen)
    else:
        race_order(print_specimen, order)
    assert OrderedTest.objects.get(specimen=specimen).test_id == chem.pk
    assert PrintedSpecimen.objects.get(specimen=specimen).label_print.printed_by_id == tech.pk
