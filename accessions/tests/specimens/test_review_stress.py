"""Independent review (2026-12-08, specimens): a wider stress run than the author's, adding new
receipts, cancellations, collection-date corrections of the accession (which lock its animals)
and catalog test saves that hold specimen types FOR SHARE (catalog step 5) to the specimen
operations. REVIEW_STRESS_SECONDS (default 10). Synthetic data only."""

import datetime
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError

from accessions.models import Accession, Status
from accessions.services import cancel_accession, correct_accession, receive_accession
from accessions.specimen_models import RejectionReason, Specimen
from accessions.specimens import add_specimen, correct_specimen, decide_specimen
from accessions.specimens import update_rejection_reason as reword
from catalog.lab_tests import create_test, update_test
from catalog.models import Section, SpecimenType
from catalog.services import update_specimen_type

from .test_specimen_concurrency import in_thread


def _deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) == "40P01"


@pytest.mark.django_db(transaction=True)
def test_wider_ordinary_operations_never_deadlock(make_user, receive, rex, clinic, serum, edta):
    seconds = float(os.environ.get("REVIEW_STRESS_SECONDS", "10"))
    section = Section.objects.create(code="CHEM", name="Chemistry")
    keeper = make_user("keeper", "supervisor")
    lab_test = create_test(
        actor=keeper, code="T1", name="Test one", section=section, specimen_types=[serum]
    )
    pool_accessions = [receive(animals=[rex]).pk for _ in range(3)]
    reasons = [RejectionReason.objects.create(code=f"R{n}", label=f"Reason {n}") for n in range(2)]
    types = [serum.pk, edta.pk]
    staff = [make_user(f"cs{n}", "client_services") for n in range(3)]
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": []}
    lock = threading.Lock()
    stop = time.monotonic() + seconds
    today = datetime.date.today()

    def one(kind, rng):
        accession = Accession.objects.get(pk=rng.choice(pool_accessions))
        actor = rng.choice(staff)
        specimen_type = SpecimenType.objects.get(pk=rng.choice(types))
        reason = RejectionReason.objects.get(pk=rng.choice(reasons).pk)
        if kind == "add":
            add_specimen(
                actor=actor,
                accession_id=accession.pk,
                subject=accession.subjects.get().pk,
                specimen_type=specimen_type.pk,
                type_shown=specimen_type.name,
                coolant_state="cold",
                **rng.choice(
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
                ),
            )
        elif kind == "decide":
            found = Specimen.objects.filter(decision="pending").order_by("?").first()
            if found:
                decide_specimen(
                    actor=actor,
                    specimen_id=found.pk,
                    expected_revision=found.revision,
                    decision="accepted",
                )
        elif kind == "correct":
            found = Specimen.objects.order_by("?").first()
            if found:
                correct_specimen(
                    actor=actor,
                    specimen_id=found.pk,
                    expected_revision=found.revision,
                    reason="Recount",
                    containers=rng.randint(1, 9),
                    specimen_type=specimen_type.pk,
                    type_shown=specimen_type.name,
                )
        elif kind == "dates":
            correct_accession(
                actor=actor,
                accession_id=accession.pk,
                expected_revision=accession.revision,
                reason="Date",
                collected_on=today - datetime.timedelta(days=rng.randint(0, 3)),
            )
        elif kind == "cancel":
            if accession.status != Status.CANCELLED and rng.random() < 0.3:
                cancel_accession(
                    actor=actor,
                    accession_id=accession.pk,
                    expected_revision=accession.revision,
                    reason="Twice",
                )
                fresh = receive_accession(
                    actor=actor,
                    submitter_id=clinic.pk,
                    animals=[rex.pk],
                    collected_on=today,
                    route="courier",
                )
                with lock:
                    pool_accessions[pool_accessions.index(accession.pk)] = fresh.pk
        elif kind == "test":
            current = type(lab_test).objects.get(pk=lab_test.pk)
            update_test(
                actor=keeper,
                test_id=current.pk,
                expected_revision=current.revision,
                reason="Types",
                specimen_types=rng.choice([[serum.pk], [edta.pk], [serum.pk, edta.pk]]),
            )
        elif kind == "type":
            update_specimen_type(
                actor=keeper,
                specimen_type_id=specimen_type.pk,
                expected_revision=specimen_type.revision,
                reason="Container",
                container=f"Tube {rng.randint(1, 10**6)}",
            )
        elif kind == "reason":
            reword(
                actor=keeper,
                reason_id=reason.pk,
                expected_revision=reason.revision,
                reason="Wording",
                label=f"Reason {reason.code} {rng.randint(1, 10**6)}",
            )

    def worker(seed, kinds):
        rng = random.Random(seed)
        while time.monotonic() < stop:
            try:
                one(rng.choice(kinds), rng)
            except ValidationError, PermissionDenied:
                outcome = "refused"
            except OperationalError as error:
                if not _deadlock(error):
                    with lock:
                        counts["errors"].append(repr(error))
                    continue
                outcome = "deadlocks"
            else:
                outcome = "done"
            with lock:
                counts[outcome] += 1

    plans = [
        ("add", "decide", "cancel"),
        ("add", "correct", "dates"),
        ("correct", "test", "type"),
        ("add", "test", "reason"),
        ("decide", "dates", "cancel"),
        ("correct", "type", "reason", "dates"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [in_thread(pool, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 90)
    print(f"review stress {seconds:g}s: {counts}")
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert counts["done"] > 20, counts
    for specimen in Specimen.objects.select_related("accession"):
        assert specimen.code == f"{specimen.accession.number}-{specimen.sequence}"
