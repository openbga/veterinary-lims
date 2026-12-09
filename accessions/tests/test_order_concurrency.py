"""Orders saved at the same moment by several transactions, on PostgreSQL: two orders of one test on
one specimen, an order against a rejection of its specimen, against the cancellation of its
accession and against a change to its test, the database's own rules racing a service, and a stress
run of ordinary operations with no deadlock.

Each interleaving is forced: the first change is kept open in a thread, the second is started and
seen waiting on a lock, then the first commits.

STRESS_SECONDS (default 8) sets how long the stress run lasts; run it with 20 for a release check.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, connection, connections, transaction

from accessions.days import laboratory_today
from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import (
    ALREADY_ORDERED,
    CANCELLED_ACCESSION,
    ORDER_CHANGED,
    SPECIMEN_CHANGED,
    SPECIMEN_HAS_ORDERS,
    cancel_order,
    follow_orders,
    order_tests,
    status_from_orders,
)
from accessions.services import cancel_accession, correct_accession, receive_accession
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen, correct_specimen
from catalog.lab_tests import add_component, update_test
from catalog.models import ResultKind, Test
from core.models import AuditEvent

from .order_fixtures import (
    place,
    shown,
)

pytest_plugins = ["accessions.tests.order_fixtures"]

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


def refusal(work):
    """Run `work`; return what it returned, or the ValidationError or PermissionDenied it raised
    (any other error, an IntegrityError above all, is not a refusal and propagates)."""

    def run():
        try:
            return work()
        except (ValidationError, PermissionDenied) as error:
            return error

    return run


def race(first, second, during=None):
    """Run `first` in a transaction kept open, `second` meanwhile in another until it is seen
    waiting on a lock, then let `first` commit. `during`, when given, is called here (a third
    connection) once `second` is seen waiting. Returns (first's result, second's result); a
    ValidationError or PermissionDenied raised by either is returned in its place."""
    held, release = threading.Event(), threading.Event()
    pids, failed = {}, []

    def hold():
        try:
            with transaction.atomic():
                result = first()
                held.set()
                assert release.wait(WAIT), "the first change was never released"
            return result
        except (ValidationError, PermissionDenied) as error:
            failed.append(error)
            return error
        finally:
            held.set()

    def next_in_line():
        pids["second"] = backend_pid()
        return refusal(second)()

    with ThreadPoolExecutor(2) as pool:
        opener = in_thread(pool, hold)
        assert held.wait(WAIT)
        assert not failed, f"the first change was refused: {failed}"
        follower = in_thread(pool, next_in_line)
        deadline = time.monotonic() + WAIT
        while "second" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["second"]), "the second change did not wait"
            if during is not None:
                during()
        finally:
            release.set()
        return opener.result(WAIT), follower.result(WAIT)


def reject(actor, specimen, reason):
    return correct_specimen(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        reason="Rejected at the bench",
        decision="rejected",
        rejection_reason=reason.pk,
        reason_shown=reason.label,
        rejection_note="Empty on arrival.",
    )


def consistent(specimen):
    """The one outcome a specimen and its orders may reach: rejected with nothing open, or still
    taking tests."""
    row = Specimen.objects.get(pk=specimen.pk)
    open_orders = OrderedTest.objects.filter(specimen_id=row.pk).exclude(status="cancelled").count()
    assert not (row.decision == "rejected" and open_orders), "rejected with an open order"
    return row.decision, open_orders


# --- Two orders of one test -----------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_second_order_of_a_test_waits_and_is_refused_with_the_message(cs, tech, specimen, chem):
    args = {"specimen": specimen, "tests": (chem,)}
    first, second = race(
        lambda: place(cs, args["specimen"], *args["tests"]),
        lambda: place(tech, args["specimen"], *args["tests"]),
    )
    assert len(first) == 1
    assert isinstance(second, ValidationError)
    assert second.message_dict["tests"] == [ALREADY_ORDERED.format(names="Chemistry panel")]
    assert OrderedTest.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_orders_of_one_test_started_together_give_one_order_and_messages(
    make_user, add, chem, titre
):
    actors = [make_user(f"o{n}", "technologist") for n in range(4)]
    for _round in range(3):
        target = add(decision="accepted")
        claim = shown(chem, titre)
        start = threading.Barrier(len(actors))

        def worker(actor, target=target, claim=claim, start=start):
            start.wait(WAIT)
            return refusal(
                lambda: order_tests(
                    actor=actor,
                    specimen_id=target.pk,
                    expected_revision=target.revision,
                    tests=[chem.pk],
                    revisions_shown=claim,
                )
            )()

        with ThreadPoolExecutor(len(actors)) as pool:
            results = [in_thread(pool, lambda a=a: worker(a)) for a in actors]
            outcomes = [result.result(60) for result in results]
        won = [outcome for outcome in outcomes if not isinstance(outcome, Exception)]
        lost = [outcome for outcome in outcomes if isinstance(outcome, ValidationError)]
        assert len(won) == 1 and len(lost) == len(actors) - 1, outcomes
        assert all(
            error.message_dict["tests"] == [ALREADY_ORDERED.format(names="Chemistry panel")]
            for error in lost
        )
        assert OrderedTest.objects.filter(specimen=target).count() == 1


@pytest.mark.django_db(transaction=True)
def test_two_cancellations_of_one_order_cancel_it_once(cs, sup, specimen, chem):
    (order,) = place(cs, specimen, chem)
    first, second = race(
        lambda: cancel_order(actor=cs, order_id=order.pk, expected_revision=1, reason="Wrong dog"),
        lambda: cancel_order(actor=sup, order_id=order.pk, expected_revision=1, reason="Wrong dog"),
    )
    assert first.status == OrderStatus.CANCELLED
    assert isinstance(second, ValidationError) and messages_of(second) == [ORDER_CHANGED]
    assert AuditEvent.objects.filter(action="orderedtest.cancelled").count() == 1


def messages_of(error):
    return error.messages


# --- An order against a rejection of its specimen -------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_an_order_placed_first_makes_the_rejection_wait_and_be_refused(
    cs, tech, specimen, chem, leaked
):
    claim = shown(chem)
    first, second = race(
        lambda: order_tests(
            actor=tech,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
        lambda: reject(cs, specimen, leaked),
    )
    assert len(first) == 1
    assert isinstance(second, ValidationError)
    assert second.messages[0].startswith(SPECIMEN_HAS_ORDERS.split("{")[0])
    assert consistent(specimen) == ("accepted", 1)


@pytest.mark.django_db(transaction=True)
def test_a_rejection_made_first_makes_the_order_wait_and_be_refused(
    cs, tech, specimen, chem, leaked
):
    claim, revision = shown(chem), specimen.revision
    first, second = race(
        lambda: reject(cs, specimen, leaked),
        lambda: order_tests(
            actor=tech,
            specimen_id=specimen.pk,
            expected_revision=revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
    )
    assert first.decision == "rejected"
    assert isinstance(second, ValidationError) and second.messages == [SPECIMEN_CHANGED]
    assert consistent(specimen) == ("rejected", 0)
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_rejection_waits_for_a_cancellation_under_way_and_then_goes_ahead(
    cs, specimen, chem, leaked
):
    (order,) = place(cs, specimen, chem)
    first, second = race(
        lambda: cancel_order(
            actor=cs, order_id=order.pk, expected_revision=1, reason="Wrong tube drawn."
        ),
        lambda: reject(cs, specimen, leaked),
    )
    assert first.is_cancelled and second.decision == "rejected"
    assert consistent(specimen) == ("rejected", 0)


@pytest.mark.django_db(transaction=True)
def test_orders_and_rejections_started_together_never_both_win(make_user, cs, add, chem, leaked):
    orderer = make_user("racer", "technologist")
    wins = {"order": 0, "reject": 0}
    for _round in range(6):
        target = add(decision="accepted")
        claim = shown(chem)
        start = threading.Barrier(2)

        def ordering(target=target, claim=claim, start=start):
            start.wait(WAIT)
            return refusal(
                lambda: order_tests(
                    actor=orderer,
                    specimen_id=target.pk,
                    expected_revision=target.revision,
                    tests=[chem.pk],
                    revisions_shown=claim,
                )
            )()

        def rejecting(target=target, start=start):
            start.wait(WAIT)
            return refusal(lambda: reject(cs, target, leaked))()

        with ThreadPoolExecutor(2) as pool:
            ordered, rejected = (
                future.result(60)
                for future in (in_thread(pool, ordering), in_thread(pool, rejecting))
            )
        assert isinstance(ordered, Exception) != isinstance(rejected, Exception), (
            ordered,
            rejected,
        )
        decision, open_orders = consistent(target)
        if isinstance(ordered, Exception):
            wins["reject"] += 1
            assert (decision, open_orders) == ("rejected", 0)
        else:
            wins["order"] += 1
            assert (decision, open_orders) == ("accepted", 1)
    print(f"order against rejection, six rounds: {wins}")


# --- The database's own rules against each other --------------------------------------------------


def _insert_sql(specimen, test, actor):
    return (
        "INSERT INTO accessions_orderedtest (accession_id, specimen_id, test_id, test_revision_id, "
        "priority, requested_by, outside_rule, outside_reason, status, cancel_reason, revision, "
        "ordered_at, ordered_by_id) VALUES (%s, %s, %s, %s, 'routine', 'submitter', false, '', "
        "'ordered', '', 1, now(), %s)",
        [specimen.accession_id, specimen.pk, test.pk, test.current_revision_id, actor.pk],
    )


def _sql(sql, params):
    def run():
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(sql, params)
        except IntegrityError as error:
            return error
        return None

    return run


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("who_first", ["insert", "reject"])
def test_a_raw_insert_and_a_raw_rejection_never_both_commit(cs, specimen, chem, leaked, who_first):
    insert = _insert_sql(specimen, chem, cs)
    rejection = (
        "UPDATE accessions_specimen SET decision = 'rejected', rejection_reason_id = %s, "
        "rejection_note = 'Empty' WHERE id = %s",
        [leaked.pk, specimen.pk],
    )

    def held(sql, params):
        def run():
            with connection.cursor() as cursor:
                cursor.execute(sql, params)

        return run

    first_sql, second_sql = (insert, rejection) if who_first == "insert" else (rejection, insert)
    _, outcome = race(held(*first_sql), _sql(*second_sql))
    assert isinstance(outcome, IntegrityError), "the second statement was not refused"
    text = str(outcome)
    assert "Tests are ordered" in text if who_first == "insert" else "accepted specimen" in text
    expected = ("accepted", 1) if who_first == "insert" else ("rejected", 0)
    assert consistent(specimen) == expected


@pytest.mark.django_db(transaction=True)
def test_a_raw_insert_waits_for_a_cancellation_of_the_accession_and_is_refused(cs, specimen, chem):
    insert = _insert_sql(specimen, chem, cs)
    first, outcome = race(
        lambda: cancel_accession(
            actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Twice"
        ),
        _sql(*insert),
    )
    assert first.status == Status.CANCELLED
    assert isinstance(outcome, IntegrityError) and "cancelled accession" in str(outcome)
    assert not OrderedTest.objects.exists()


# --- An order against the cancellation of its accession -------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_cancellation_of_the_accession_first_refuses_the_order(cs, tech, specimen, chem):
    claim = shown(chem)
    first, second = race(
        lambda: cancel_accession(
            actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Twice"
        ),
        lambda: order_tests(
            actor=tech,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
    )
    assert first.status == Status.CANCELLED
    assert isinstance(second, ValidationError) and second.messages == [CANCELLED_ACCESSION]
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_an_order_placed_first_is_kept_as_it_was_when_the_accession_is_cancelled(
    cs, tech, specimen, chem
):
    claim = shown(chem)
    first, second = race(
        lambda: order_tests(
            actor=tech,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
        lambda: cancel_accession(
            actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Twice"
        ),
    )
    assert len(first) == 1 and second.status == Status.CANCELLED
    order = OrderedTest.objects.get()
    assert order.status == OrderStatus.ORDERED and order.revision == 1
    assert Accession.objects.get(pk=specimen.accession_id).status == Status.CANCELLED


@pytest.mark.django_db(transaction=True)
def test_cancelling_an_order_waits_for_the_cancellation_of_its_accession_and_is_refused(
    cs, specimen, chem
):
    (order,) = place(cs, specimen, chem)
    first, second = race(
        lambda: cancel_accession(
            actor=cs, accession_id=specimen.accession_id, expected_revision=1, reason="Twice"
        ),
        lambda: cancel_order(actor=cs, order_id=order.pk, expected_revision=1, reason="Wrong dog"),
    )
    assert first.status == Status.CANCELLED
    assert isinstance(second, ValidationError) and second.messages == [CANCELLED_ACCESSION]
    assert OrderedTest.objects.get().status == OrderStatus.ORDERED


# --- An order against a change to its test --------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_catalog_change_made_first_makes_the_order_wait_and_be_refused_as_changed(
    cs, sup, specimen, chem
):
    claim = shown(chem)
    first, second = race(
        lambda: update_test(
            actor=sup,
            test_id=chem.pk,
            expected_revision=chem.revision,
            reason="Rename",
            name="Chemistry panel, large",
        ),
        lambda: order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
    )
    assert first.name == "Chemistry panel, large"
    assert isinstance(second, ValidationError)
    assert "changed in the catalog" in second.messages[0] and "large" in second.messages[0]
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_a_catalog_change_waits_for_an_order_being_placed_and_the_order_keeps_the_old_revision(
    cs, sup, specimen, chem
):
    claim = shown(chem)
    revision = chem.current_revision_id
    first, second = race(
        lambda: order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
        lambda: update_test(
            actor=sup,
            test_id=chem.pk,
            expected_revision=chem.revision,
            reason="Rename",
            name="Chemistry panel, large",
        ),
    )
    assert len(first) == 1 and second.name == "Chemistry panel, large"
    assert OrderedTest.objects.get().test_revision_id == revision
    assert Test.objects.get(pk=chem.pk).current_revision_id != revision


@pytest.mark.django_db(transaction=True)
def test_a_retirement_of_the_test_made_first_refuses_the_order(cs, sup, specimen, chem):
    claim = shown(chem)
    first, second = race(
        lambda: update_test(
            actor=sup,
            test_id=chem.pk,
            expected_revision=chem.revision,
            reason="Gone",
            is_active=False,
        ),
        lambda: order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk],
            revisions_shown=claim,
        ),
    )
    assert first.is_active is False
    assert isinstance(second, ValidationError) and "not offered for ordering" in second.messages[0]


# --- Lock order ------------------------------------------------------------------------------


def free(model, *pks):
    """Whether every row of `model` with these ids can be locked FOR UPDATE at once without
    waiting: that nobody else holds it, a waiting change above all."""
    table = connection.ops.quote_name(model._meta.db_table)
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                f"SELECT id FROM {table} WHERE id = ANY(%s) FOR UPDATE NOWAIT", [list(pks)]
            )
    except OperationalError:
        return False
    return True


def hold_accession(accession_id):
    """What a change to the accession does first: lock it, until the transaction ends."""

    def hold():
        return Accession.objects.select_for_update().get(pk=accession_id)

    return hold


@pytest.mark.django_db(transaction=True)
def test_a_cancellation_waits_for_the_accession_before_it_takes_the_order(cs, specimen, chem):
    """The lock order (accession, then order): holding the order while it waits for the accession
    would deadlock with any change that holds the accession and then reaches for the order."""
    (order,) = place(cs, specimen, chem)
    seen = {}
    _, outcome = race(
        hold_accession(specimen.accession_id),
        lambda: cancel_order(actor=cs, order_id=order.pk, expected_revision=1, reason="Twice"),
        during=lambda: seen.update(order=free(OrderedTest, order.pk)),
    )
    assert outcome.is_cancelled
    assert seen == {"order": True}, "the cancellation held the order while it waited"


@pytest.mark.django_db(transaction=True)
def test_an_order_waits_for_the_accession_before_it_takes_the_specimen_or_the_test(
    cs, specimen, chem, titre
):
    claim = shown(chem, titre)
    seen = {}

    def during():
        seen["specimen"] = free(Specimen, specimen.pk)
        seen["tests"] = free(Test, chem.pk, titre.pk)

    _, outcome = race(
        hold_accession(specimen.accession_id),
        lambda: order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk, titre.pk],
            revisions_shown=claim,
        ),
        during=during,
    )
    assert len(outcome) == 2
    assert seen == {"specimen": True, "tests": True}, "the order held rows while it waited"


@pytest.mark.django_db(transaction=True)
def test_an_order_holds_the_accession_the_specimen_and_its_tests_until_it_commits(
    cs, tech, specimen, chem, titre
):
    """Whatever the order decided from is held until it commits: no other change to the
    accession, the specimen or the tests gets in between the reading and the write."""
    claim = shown(chem, titre)
    seen = {}

    def during():
        seen["accession"] = free(Accession, specimen.accession_id)
        seen["specimen"] = free(Specimen, specimen.pk)
        seen["chem"] = free(Test, chem.pk)
        seen["titre"] = free(Test, titre.pk)

    first, _ = race(
        lambda: order_tests(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            tests=[chem.pk, titre.pk],
            revisions_shown=claim,
        ),
        lambda: place(tech, specimen, chem),
        during=during,
    )
    assert len(first) == 2
    assert seen == {"accession": False, "specimen": False, "chem": False, "titre": False}


# --- Stress ---------------------------------------------------------------------------------------


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) in ("40P01",)


@pytest.mark.django_db(transaction=True)
def test_ordinary_operations_at_once_never_deadlock(
    make_user, receive, rex, cs, serum, edta, leaked, chem, titre, cbc
):
    seconds = float(os.environ.get("STRESS_SECONDS", "8"))
    technologists = [make_user(f"t{n}", "technologist") for n in range(2)]
    desk = [cs, make_user("c1", "client_services")]
    keeper = make_user("keeper", "supervisor")
    tests = [chem, titre, cbc]
    for _ in range(3):
        accession = receive(animals=[rex])
        for _ in range(2):
            add_specimen(
                actor=cs,
                accession_id=accession.pk,
                subject=accession.subjects.get().pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
                decision="accepted",
            )
    types = [serum, edta]
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": [], "by_kind": {}}
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def pick(queryset, rng, nearest=4):
        """One of the first few rows of `queryset` by id: the same few records are asked for by
        every worker, so changes to one record meet each other often."""
        rows = list(queryset.order_by("pk")[:nearest])
        return rng.choice(rows) if rows else None

    def open_accession(rng):
        return pick(Accession.objects.exclude(status=Status.CANCELLED), rng)

    def one(kind, rng):
        if kind == "order":
            found = pick(
                Specimen.objects.filter(decision="accepted").exclude(
                    accession__status=Status.CANCELLED
                ),
                rng,
            )
            if found is None:
                return
            test = Test.objects.get(pk=rng.choice(tests).pk)
            values = {"outside_reason": "Stress run."} if test.code == "CBC" else {}
            order_tests(
                actor=rng.choice(technologists + desk),
                specimen_id=found.pk,
                expected_revision=found.revision,
                tests=[test.pk],
                revisions_shown={test.pk: test.current_revision.number},
                priority=rng.choice(["routine", "stat"]),
                **values,
            )
        elif kind == "cancel_order":
            found = pick(OrderedTest.objects.filter(status="ordered"), rng, nearest=3)
            if found is not None:
                cancel_order(
                    actor=rng.choice(desk),
                    order_id=found.pk,
                    expected_revision=found.revision,
                    reason="Stress run.",
                )
        elif kind == "results":
            # What result entry will do: the accession's lock, then the order, then the status.
            with transaction.atomic():
                locked = open_accession(rng)
                if locked is None:
                    return
                locked = Accession.objects.select_for_update().get(pk=locked.pk)
                order = (
                    OrderedTest.objects.select_for_update(of=("self",))
                    .filter(accession_id=locked.pk, status="ordered")
                    .first()
                )
                if order is None or locked.status == Status.CANCELLED:
                    return
                OrderedTest.objects.filter(pk=order.pk).update(status="in_progress")
                follow_orders(locked, actor=cs, cause="Stress run")
        elif kind == "accession":
            found = open_accession(rng)
            if found is not None:
                correct_accession(
                    actor=rng.choice(desk),
                    accession_id=found.pk,
                    expected_revision=found.revision,
                    reason="Reference",
                    client_reference=f"REF-{rng.randint(1, 10**6)}",
                )
        elif kind == "specimen":
            found = (
                Specimen.objects.filter(decision__in=["accepted", "deviation"])
                .order_by("?")
                .first()
            )
            if found is None:
                return
            changes = rng.choice(
                [
                    {"containers": rng.randint(1, 9)},
                    {"containers": rng.randint(1, 9)},
                    {"specimen_type": (chosen := rng.choice(types)).pk, "type_shown": chosen.name},
                    {
                        "decision": "rejected",
                        "rejection_reason": leaked.pk,
                        "reason_shown": leaked.label,
                        "rejection_note": "Empty",
                    },
                ]
            )
            correct_specimen(
                actor=rng.choice(desk),
                specimen_id=found.pk,
                expected_revision=found.revision,
                reason="Bench check",
                **changes,
            )
        elif kind == "add":
            found = open_accession(rng)
            if found is not None:
                add_specimen(
                    actor=rng.choice(technologists),
                    accession_id=found.pk,
                    subject=found.subjects.get().pk,
                    specimen_type=serum.pk,
                    type_shown=serum.name,
                    coolant_state="cold",
                    decision="accepted",
                )
        elif kind == "cancel_accession":
            found = open_accession(rng)
            if found is not None and rng.random() < 0.25:
                cancel_accession(
                    actor=rng.choice(desk),
                    accession_id=found.pk,
                    expected_revision=found.revision,
                    reason="Received twice",
                )
        elif kind == "receive":
            fresh = receive_accession(
                actor=rng.choice(desk),
                submitter_id=rex.client_id,
                animals=[rex.pk],
                collected_on=laboratory_today(),
                route="courier",
            )
            add_specimen(
                actor=cs,
                accession_id=fresh.pk,
                subject=fresh.subjects.get().pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
                decision="accepted",
            )
        elif kind == "catalog":
            test = Test.objects.get(pk=rng.choice(tests).pk)
            change = rng.choice(["rename", "retire", "component"])
            if change == "rename":
                update_test(
                    actor=keeper,
                    test_id=test.pk,
                    expected_revision=test.revision,
                    reason="Rename",
                    name=f"{test.code} {rng.randint(1, 10**6)}",
                )
            elif change == "retire":
                update_test(
                    actor=keeper,
                    test_id=test.pk,
                    expected_revision=test.revision,
                    reason="Toggle",
                    is_active=not test.is_active,
                )
            else:
                add_component(
                    actor=keeper,
                    test_id=test.pk,
                    code=f"X{rng.randint(1, 10**9)}",
                    name="Extra",
                    kind=ResultKind.TEXT,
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
            except Exception as error:
                with lock:
                    counts["errors"].append(repr(error))
                continue
            else:
                outcome = "done"
            with lock:
                counts[outcome] += 1
                if outcome == "done":
                    counts["by_kind"][kind] = counts["by_kind"].get(kind, 0) + 1

    plans = [
        ("order", "cancel_order"),
        ("order", "specimen"),
        ("order", "results", "cancel_order"),
        ("accession", "add", "order"),
        ("cancel_accession", "receive", "order"),
        ("catalog", "order", "catalog"),
        ("specimen", "cancel_order", "accession", "catalog"),
        ("receive", "order", "cancel_order", "specimen"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [in_thread(pool, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(f"stress {seconds:g}s: {counts}")  # shown with -rP, for the handoff's counts
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert counts["done"] > 20, counts
    assert counts["by_kind"].get("order", 0) > 0, counts

    # What the run left is consistent.
    assert not (
        OrderedTest.objects.exclude(status="cancelled").exclude(
            specimen__decision__in=("accepted", "deviation")
        )
    ).exists(), "an open order on a specimen that takes no test"
    for stored in Accession.objects.exclude(status=Status.CANCELLED):
        statuses = OrderedTest.objects.filter(accession=stored).values_list("status", flat=True)
        assert stored.status == status_from_orders(list(statuses)), stored
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == (
        OrderedTest.objects.count()
    )
    assert AuditEvent.objects.filter(action="orderedtest.cancelled").count() == (
        OrderedTest.objects.filter(status="cancelled").count()
    )
