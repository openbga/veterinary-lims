"""Independent review of panels (2026-12-11): ordering a panel racing other ordinary operations on
PostgreSQL. Two panels sharing a test; a panel and one of its tests ordered singly; a panel
ordered while it is retired, while the specimen is rejected, while the accession is cancelled.
Every outcome is all of a panel's tests or none. And a stress run of ordinary operations touching
panels, tests and orders with zero deadlocks."""

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import PANEL_NOT_OFFERED, order_panel
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen, is_conflict
from catalog.lab_tests import update_test
from catalog.models import Panel, Test
from catalog.panels import create_panel, update_panel

from .order_fixtures import place, shown
from .test_order_panels import WAIT, in_thread, race, refusal_of

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db(transaction=True)


def ordering(actor, specimen, panel):
    """Order `panel` as a form drawn now would, its claim read before the race starts."""
    current = Panel.objects.select_related("current_revision").get(pk=panel.pk)
    tests = Test.objects.filter(pk__in=current.current_revision.test_ids)
    claim = shown(*tests)
    number = current.current_revision.number
    revision = Specimen.objects.get(pk=specimen.pk).revision
    return lambda: order_panel(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=revision,
        panel=panel.pk,
        panel_revision_shown=number,
        revisions_shown=claim,
    )


def ordering_singly(actor, specimen, *tests):
    claim = shown(*tests)
    revision = Specimen.objects.get(pk=specimen.pk).revision
    return lambda: place(actor, specimen, *tests, revisions_shown=claim, expected_revision=revision)


def whole(specimen):
    """Every panel ordered on the specimen has all its revision's tests open, or none."""
    by_revision = {}
    for order in OrderedTest.objects.filter(specimen=specimen).exclude(
        status=OrderStatus.CANCELLED
    ):
        if order.panel_revision_id:
            by_revision.setdefault(order.panel_revision, set()).add(order.test_id)
    return all(set(rev.test_ids) == ids for rev, ids in by_revision.items())


@pytest.fixture
def first_panel(sup, chem, titre):
    return create_panel(actor=sup, code="PANA", name="Panel A", tests=[chem, titre])


@pytest.fixture
def second_panel(sup, chem, cbc):
    """Shares the chemistry test with the first panel."""
    return create_panel(actor=sup, code="PANB", name="Panel B", tests=[chem, cbc])


def test_two_panels_sharing_a_test_one_waits_and_is_refused_whole(
    cs, tech, specimen, first_panel, second_panel, cbc
):
    first, second = race(
        ordering(cs, specimen, first_panel),
        ordering(tech, specimen, second_panel),
    )
    assert len(first) == 2
    assert isinstance(second, ValidationError)
    assert not OrderedTest.objects.filter(test=cbc).exists()
    assert OrderedTest.objects.count() == 2 and whole(specimen)


def test_two_panels_sharing_a_test_started_together_give_one_whole_panel(
    make_user, add, first_panel, second_panel
):
    one, two = make_user("o1", "technologist"), make_user("o2", "client_services")
    for _round in range(4):
        target = add(decision="accepted")
        start = threading.Barrier(2)
        a, b = ordering(one, target, first_panel), ordering(two, target, second_panel)

        def run(work, start=start):
            start.wait(WAIT)
            return refusal_of(work)()

        with ThreadPoolExecutor(2) as pool:
            outcomes = [
                f.result(WAIT * 2)
                for f in (in_thread(pool, lambda a=a: run(a)), in_thread(pool, lambda b=b: run(b)))
            ]
        won = [o for o in outcomes if not isinstance(o, Exception)]
        assert len(won) == 1, outcomes
        assert OrderedTest.objects.filter(specimen=target).count() == 2 and whole(target)


def test_a_test_ordered_singly_first_makes_the_panel_wait_and_be_refused(
    cs, tech, specimen, first_panel, chem
):
    first, second = race(ordering_singly(cs, specimen, chem), ordering(tech, specimen, first_panel))
    assert len(first) == 1
    assert isinstance(second, ValidationError)
    assert OrderedTest.objects.count() == 1
    assert OrderedTest.objects.get().panel_revision_id is None


def test_a_panel_ordered_first_makes_the_single_order_wait_and_be_refused(
    cs, tech, specimen, first_panel, chem
):
    first, second = race(ordering(cs, specimen, first_panel), ordering_singly(tech, specimen, chem))
    assert len(first) == 2
    assert isinstance(second, ValidationError)
    assert OrderedTest.objects.count() == 2 and whole(specimen)


def test_a_panel_retired_first_makes_the_order_wait_and_be_refused(cs, sup, specimen, first_panel):
    order = ordering(cs, specimen, first_panel)
    first, second = race(
        lambda: update_panel(
            actor=sup,
            panel_id=first_panel.pk,
            expected_revision=first_panel.revision,
            reason="Withdrawn",
            is_active=False,
        ),
        order,
    )
    assert first.is_active is False
    assert isinstance(second, ValidationError)
    assert second.message_dict["panel"] == [PANEL_NOT_OFFERED.format(name=first_panel.name)]
    assert not OrderedTest.objects.exists()


def test_a_panel_ordered_first_makes_its_retirement_wait_and_the_orders_stay(
    cs, sup, specimen, first_panel
):
    first, second = race(
        ordering(cs, specimen, first_panel),
        lambda: update_panel(
            actor=sup,
            panel_id=first_panel.pk,
            expected_revision=first_panel.revision,
            reason="Withdrawn",
            is_active=False,
        ),
    )
    assert len(first) == 2
    assert second.is_active is False
    assert OrderedTest.objects.count() == 2 and whole(specimen)


def rejecting(sup, specimen, leaked):
    revision = Specimen.objects.get(pk=specimen.pk).revision
    return lambda: correct_specimen(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=revision,
        reason="Leaked, found on unpacking.",
        decision="rejected",
        rejection_reason=leaked.pk,
        reason_shown=leaked.label,
        rejection_note="Container cracked.",
    )


def test_a_specimen_rejected_first_makes_the_panel_wait_and_be_refused(
    cs, sup, specimen, first_panel, leaked
):
    order = ordering(cs, specimen, first_panel)
    first, second = race(rejecting(sup, specimen, leaked), order)
    assert not isinstance(first, Exception)
    assert isinstance(second, ValidationError)
    assert not OrderedTest.objects.exists()


def test_a_panel_ordered_first_and_a_rejection_after_it_leave_the_panel_whole(
    cs, sup, specimen, first_panel, leaked
):
    first, second = race(ordering(cs, specimen, first_panel), rejecting(sup, specimen, leaked))
    assert len(first) == 2
    # The rejection is refused (the form's revision is stale) or applied; the panel stays whole.
    assert OrderedTest.objects.count() == 2 and whole(specimen)


def cancelling(cs, accession):
    revision = Accession.objects.get(pk=accession.pk).revision
    return lambda: cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=revision, reason="Sent in error."
    )


def test_an_accession_cancelled_first_makes_the_panel_wait_and_be_refused(
    cs, tech, accession, specimen, first_panel
):
    order = ordering(tech, specimen, first_panel)
    first, second = race(cancelling(cs, accession), order)
    assert Accession.objects.get(pk=accession.pk).status == Status.CANCELLED
    assert isinstance(second, ValidationError)
    assert not OrderedTest.objects.exists()


def test_a_panel_ordered_first_and_the_accession_cancelled_after_leave_the_panel_whole(
    cs, tech, accession, specimen, first_panel
):
    first, second = race(ordering(tech, specimen, first_panel), cancelling(cs, accession))
    assert len(first) == 2
    assert OrderedTest.objects.count() == 2 and whole(specimen)


# --- Stress: ordinary operations with zero deadlocks --------------------------------------------

SECONDS = 20


def test_ordinary_panel_test_and_order_operations_never_deadlock(
    make_user, sup, add, chem, titre, cbc, first_panel, second_panel
):
    """For SECONDS: panels renamed and their tests changed, tests renamed, panels and tests
    ordered and orders cancelled, from four threads. A refusal (stale revision, already ordered)
    is ordinary; a deadlock is not."""
    actors = [make_user(f"st{n}", "supervisor") for n in range(4)]
    specimens = [add(decision="accepted") for _ in range(6)]
    panels = [first_panel, second_panel]
    tests = [chem, titre, cbc]
    deadlocks, other = [], []
    stop = time.monotonic() + SECONDS
    counts = {"ok": 0, "refused": 0}

    def step(actor, rng):
        kind = rng.randrange(5)
        if kind == 0:
            panel = Panel.objects.get(pk=rng.choice(panels).pk)
            return update_panel(
                actor=actor,
                panel_id=panel.pk,
                expected_revision=panel.revision,
                reason="Stress",
                name=f"{panel.code} {rng.randrange(10**6)}",
            )
        if kind == 1:
            panel = Panel.objects.get(pk=rng.choice(panels).pk)
            chosen = rng.sample(tests, rng.randrange(1, 4))
            return update_panel(
                actor=actor,
                panel_id=panel.pk,
                expected_revision=panel.revision,
                reason="Stress",
                tests=chosen,
            )
        if kind == 2:
            test = Test.objects.get(pk=rng.choice(tests).pk)
            return update_test(
                actor=actor,
                test_id=test.pk,
                expected_revision=test.revision,
                reason="Stress",
                name=f"{test.code} {rng.randrange(10**6)}",
            )
        if kind == 3:
            return ordering(actor, rng.choice(specimens), rng.choice(panels))()
        order = (
            OrderedTest.objects.filter(specimen__in=specimens)
            .exclude(status=OrderStatus.CANCELLED)
            .order_by("?")
            .first()
        )
        if order is None:
            return None
        from accessions.orders import cancel_order

        return cancel_order(
            actor=actor, order_id=order.pk, expected_revision=order.revision, reason="Stress"
        )

    def worker(actor, seed):
        from django.db import connections

        rng = random.Random(seed)
        try:
            while time.monotonic() < stop:
                try:
                    step(actor, rng)
                    counts["ok"] += 1
                except ValidationError, PermissionDenied:
                    counts["refused"] += 1
                except DatabaseError as exc:
                    if is_conflict(exc) and "deadlock" in str(exc).lower():
                        deadlocks.append(str(exc))
                    else:
                        other.append(repr(exc))
        finally:
            connections.close_all()

    with ThreadPoolExecutor(len(actors)) as pool:
        futures = [pool.submit(worker, actor, n) for n, actor in enumerate(actors)]
        for future in futures:
            future.result(SECONDS + 120)
    assert deadlocks == [], deadlocks[:3]
    assert other == [], other[:3]
    assert counts["ok"] > 20, counts
    print("stress", counts, OrderedTest.objects.count(), "orders")
    for order in OrderedTest.objects.filter(panel_revision__isnull=False):
        assert order.test_id in order.panel_revision.test_ids
