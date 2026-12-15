"""Derivations competing for a parent and its accession on separate PostgreSQL connections."""

import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError

from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from accessions.specimen_models import Specimen
from accessions.specimens import correct_specimen
from core.models import AuditEvent

from .order_fixtures import cancel, place
from .test_derived_services import derive, edit
from .test_order_concurrency import in_thread, race, reject

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db(transaction=True)


def test_two_derivations_wait_and_receive_consecutive_numbers(cs, tech, specimen, serum):
    first, second = race(lambda: derive(cs, specimen, serum), lambda: derive(tech, specimen, serum))
    assert [first.code, second.code] == [f"{specimen.code}.1", f"{specimen.code}.2"]
    assert AuditEvent.objects.filter(action="specimen.derived").count() == 2


@pytest.mark.parametrize("first_to_write", ["derive", "reject"])
def test_rejection_serializes_with_derivation(cs, tech, specimen, serum, leaked, first_to_write):
    def make_child():
        return derive(tech, specimen, serum)

    def change_parent():
        return reject(cs, specimen, leaked)

    if first_to_write == "derive":
        child, refusal = race(make_child, change_parent)
        assert isinstance(refusal, ValidationError) and "Other specimens" in refusal.messages[0]
        specimen.refresh_from_db()
        assert specimen.is_testable and Specimen.objects.get(parent=specimen) == child
    else:
        parent, refusal = race(change_parent, make_child)
        assert isinstance(refusal, ValidationError) and "changed" in refusal.messages[0]
        assert (
            parent.decision == "rejected" and not Specimen.objects.filter(parent=specimen).exists()
        )


@pytest.mark.parametrize("first_to_write", ["derive", "cancel"])
def test_cancellation_serializes_with_derivation(cs, tech, specimen, serum, first_to_write):
    def make_child():
        return derive(tech, specimen, serum)

    def cancel_submission():
        return cancel_accession(
            actor=cs,
            accession_id=specimen.accession_id,
            expected_revision=1,
            reason="Duplicate submission.",
        )

    if first_to_write == "derive":
        child, accession = race(make_child, cancel_submission)
        assert accession.is_cancelled and Specimen.objects.get(parent=specimen) == child
    else:
        accession, refusal = race(cancel_submission, make_child)
        assert isinstance(refusal, ValidationError) and "cancelled" in refusal.messages[0]
        assert accession.is_cancelled and not Specimen.objects.filter(parent=specimen).exists()


def test_derived_specimen_and_order_writers_run_together(cs, tech, sup, specimen, serum, chem):
    """STRESS_SECONDS=20 for each of the three fleet runs. Unexpected database errors propagate.

    Every writer contends on one accession (each takes its row lock first). A derived correction
    is refused when its parent's revision moved after the page was read
    (accessions.derived.correct_derived_specimen checks `parent_revision` under the lock), and the
    received specimen is corrected in a loop by `change_received`: a correction of `child`, whose
    parent that is, could be refused on every attempt whenever that writer won the lock first, so
    whether it ever saved depended on the scheduling. The correction therefore works on a derived
    specimen of its own, made from `child` (`own`), whose parent's revision only it changes: it
    still queues on the same accession lock as every other writer, and each kind of writer can
    be shown to save at least once whatever the scheduling."""
    seconds = float(os.environ.get("STRESS_SECONDS", "5"))
    child = derive(tech, specimen, serum)
    own = derive(tech, child, serum)  # the correction's own, beside the contended `child`
    start = threading.Barrier(5)

    def derivation(i):
        parent = Specimen.objects.get(pk=child.pk if i % 2 else specimen.pk)
        derive(tech, parent, serum)

    def change_derived(i):
        current = Specimen.objects.select_related("specimen_type", "parent").get(pk=own.pk)
        edit(sup, current, kind="block" if current.kind == "aliquot" else "aliquot")

    def change_received(i):
        current = Specimen.objects.get(pk=specimen.pk)
        correct_specimen(
            actor=cs,
            specimen_id=current,
            expected_revision=current.revision,
            reason="Checked containers.",
            containers=1 if current.containers == 2 else 2,
        )

    def order(i):
        place(tech, child, chem)

    def withdraw(i):
        found = OrderedTest.objects.filter(specimen=child, status="ordered").first()
        if found is None:
            return False
        cancel(cs, found)
        return True

    def run(work):
        counts = Counter()
        start.wait(30)
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            try:
                changed = work(counts.total())
            except ValidationError:
                counts["refused"] += 1
            else:
                counts["saved" if changed is not False else "idle"] += 1
        return counts

    jobs = (derivation, change_derived, change_received, order, withdraw)
    with ThreadPoolExecutor(len(jobs)) as pool:
        tasks = {work.__name__: in_thread(pool, lambda w=work: run(w)) for work in jobs}
        counts = {name: future.result(seconds + 60) for name, future in tasks.items()}
    print(f"Concurrent derivations, specimen corrections and orders over {seconds}s: {counts}")
    assert all(outcomes["saved"] > 0 for outcomes in counts.values()), counts
    assert (
        AuditEvent.objects.filter(action="specimen.derived").count()
        == Specimen.objects.filter(parent__isnull=False).count()
        == counts["derivation"]["saved"] + 2  # `child` and `own`, made before the writers
    )
    assert OrderedTest.objects.count() == counts["order"]["saved"]
    assert (
        AuditEvent.objects.filter(action="specimen.derived_corrected").count()
        == counts["change_derived"]["saved"]
    )
