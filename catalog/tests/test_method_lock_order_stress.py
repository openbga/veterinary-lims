"""The catalog's one lock order with the method register in it (catalog.methods: the test, then its
methods, then their evidence), under load: recording, editing, evidence, withdrawal, approval,
retirement, correction and the ordering question in a transaction run against test and component
saves, interval saves and corrections of the unit, the section and the species, from several
accounts at once, and PostgreSQL reports no deadlock.

Ordinary refusals (a stale revision, nothing to approve, an equal interval) are expected and
counted; a deadlock or any other error fails the test. It runs for CATALOG_STRESS_SECONDS (20 by
default):

    uv run pytest catalog/tests/test_method_lock_order_stress.py -s

After the run the register's own rules are checked on what the run left: one approved method per
test, the test's current revision naming it, an approved method with evidence, numbers 1..n."""

import datetime
import os
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connections, transaction

from animals.models import Species
from animals.services import update_species
from catalog import intervals, methods
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import create_test, update_component, update_test
from catalog.method_models import Method
from catalog.models import Component, Section, Unit
from catalog.models import Test as LabTest
from catalog.services import update_section, update_unit
from core.models import AuditEvent

pytestmark = pytest.mark.django_db(transaction=True)
SECONDS = float(os.environ.get("CATALOG_STRESS_SECONDS", "20"))
WORKERS = 8
SEXES = ("", "male", "female", "male_castrated", "female_spayed")


def test_method_register_operations_never_deadlock_with_ordinary_ones(  # noqa: C901
    keeper, make_user, antibody_test, serology, serum, dog, mmol
):
    second = create_test(
        actor=keeper,
        code="STRESS2",
        name="Second stress test",
        section=serology,
        species=[dog],
        specimen_types=[serum],
    )
    tests = [antibody_test.pk, second.pk]
    titre = Component.objects.get(test=antibody_test, code="TITRE-IDX")
    spare = Unit.objects.create(code="G-L", symbol="g/L")
    keepers = [make_user(f"stress-keeper-{n}", "supervisor") for n in range(WORKERS)]
    approvers = [make_user(f"stress-approver-{n}", "pathologist") for n in range(4)]
    deadline = time.monotonic() + SECONDS
    outcomes, failures = Counter(), []
    lock = threading.Lock()
    day = intervals.today()

    def fresh(model, pk):
        return model.objects.get(pk=pk)

    class Skip(Exception):
        """Nothing for the operation to act on yet."""

    # Ordinary operations ---------------------------------------------------------------------

    def save_test(actor, approver, rng):
        current = fresh(LabTest, rng.choice(tests))
        update_test(
            actor=actor,
            test_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            turnaround=f"{rng.randint(1, 5)} business days",
        )

    def save_component(actor, approver, rng):
        current = fresh(Component, titre.pk)
        changes = (
            {"unit": spare if current.unit_id == mmol.pk else mmol}
            if rng.random() < 0.3
            else {"name": f"Antibody index {rng.randint(0, 9)}"}
        )
        update_component(
            actor=actor,
            component_id=titre.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            **changes,
        )

    def add_interval(actor, approver, rng):
        current = fresh(Component, titre.pk)
        intervals.create_interval(
            actor=actor,
            component=titre,
            species=dog,
            unit_shown=intervals.UnitShown(current.unit_id, fresh(Unit, current.unit_id).revision),
            sex=rng.choice(SEXES),
            age_from=rng.choice([None, rng.randint(0, 5)]),
            age_from_unit="years",
            low=str(rng.randint(1, 5)),
            source="Synthetic stress",
            valid_from=day + datetime.timedelta(days=rng.randint(5, 400)),
        )

    def save_interval(actor, approver, rng):
        rows = list(ReferenceInterval.objects.values_list("pk", "revision"))
        if not rows:
            raise Skip
        pk, revision = rng.choice(rows)
        intervals.update_interval(
            actor=actor,
            interval_id=pk,
            expected_revision=revision,
            reason="Synthetic stress",
            source=f"Synthetic stress {rng.random()}",
        )

    def correct_unit(actor, approver, rng):
        current = fresh(Unit, rng.choice([mmol.pk, spare.pk]))
        update_unit(
            actor=actor,
            unit_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            description=f"Synthetic description {rng.randint(0, 9)}",
        )

    def correct_section(actor, approver, rng):
        current = fresh(Section, serology.pk)
        update_section(
            actor=actor,
            section_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            name=f"Serology {rng.randint(0, 9)}",
        )

    def correct_species(actor, approver, rng):
        current = fresh(Species, dog.pk)
        update_species(
            actor=actor,
            species_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            scientific_name=f"Canis example {rng.randint(0, 9)}",
        )

    # The register's operations ---------------------------------------------------------------

    def one(status=None, evidence=False, rng=None):
        """A method of one of the tests, read now (what a page would show), or Skip."""
        found = Method.objects.filter(test_id__in=tests)
        if status:
            found = found.filter(status=status)
        if evidence:
            found = found.filter(evidence__withdrawn_at=None).distinct()
        rows = list(found)
        if not rows:
            raise Skip
        return rng.choice(rows)

    def record_method(actor, approver, rng):
        methods.record_method(
            actor=actor,
            test_id=rng.choice(tests),
            name=f"Method {rng.random():.6f}",
            procedure_ref="SOP-STRESS rev 1",
        )

    def edit_method(actor, approver, rng):
        method = one("development", rng=rng)
        methods.update_method(
            actor=actor,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Synthetic stress",
            summary=f"Principle {rng.random():.6f}",
        )

    def add_evidence(actor, approver, rng):
        method = one(rng=rng)
        methods.record_evidence(
            actor=actor,
            method_id=method.pk,
            expected_revision=method.revision,
            kind="verification",
            title="Synthetic verification",
            report_ref=f"VR-{rng.randint(1, 99)}",
            completed_on=day - datetime.timedelta(days=rng.randint(1, 30)),
            statement="Synthetic statement",
        )

    def withdraw_evidence(actor, approver, rng):
        method = one("development", evidence=True, rng=rng)
        evidence = method.evidence.filter(withdrawn_at=None).first()
        if evidence is None:
            raise Skip
        methods.withdraw_evidence(
            actor=actor,
            evidence_id=evidence.pk,
            expected_revision=method.revision,
            reason="Synthetic stress",
        )

    def approve_method(actor, approver, rng):
        method = one("development", evidence=True, rng=rng)
        shown = (
            Method.objects.filter(test_id=method.test_id, status="approved")
            .values_list("pk", flat=True)
            .first()
        )
        methods.approve_method(
            actor=approver,
            method_id=method.pk,
            expected_revision=method.revision,
            replaces_shown=shown,
        )

    def retire_method(actor, approver, rng):
        method = one(rng=rng)
        methods.retire_method(
            actor=actor,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Synthetic stress",
        )

    def correct_method(actor, approver, rng):
        method = one("approved", rng=rng)
        methods.correct_method(
            actor=actor,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Synthetic stress",
            procedure_ref=f"SOP-STRESS rev {rng.randint(2, 9999)}",
        )

    def ask_in_a_transaction(actor, approver, rng):
        """The ordering question holds the test and its methods until the order's transaction
        ends: here, a moment later, as an order being written would."""
        asked = rng.sample(tests, k=rng.randint(1, 2))
        with transaction.atomic():
            for pk in sorted(asked):  # a caller asking about several holds them in ascending id
                methods.orderable(pk)
            time.sleep(rng.random() * 0.02)

    operations = (
        (save_test, 2),
        (save_component, 2),
        (add_interval, 2),
        (save_interval, 1),
        (correct_unit, 1),
        (correct_section, 1),
        (correct_species, 1),
        (record_method, 2),
        (edit_method, 2),
        (add_evidence, 3),
        (withdraw_evidence, 1),
        (approve_method, 3),
        (retire_method, 1),
        (correct_method, 2),
        (ask_in_a_transaction, 3),
    )
    weighted = [operation for operation, weight in operations for _ in range(weight)]

    def worker(actor, approver, seed):
        rng = random.Random(seed)
        try:
            while time.monotonic() < deadline:
                operation = rng.choice(weighted)
                try:
                    operation(actor, approver, rng)
                except Skip:
                    outcome = f"{operation.__name__}: nothing to act on"
                except ValidationError, PermissionDenied:
                    outcome = f"{operation.__name__}: refused"
                except Exception as exc:  # a deadlock, or anything else, fails the run
                    with lock:
                        failures.append(f"{operation.__name__}: {type(exc).__name__}: {exc}")
                    continue
                else:
                    outcome = f"{operation.__name__}: saved"
                with lock:
                    outcomes[outcome] += 1
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [
            pool.submit(worker, actor, approvers[n % len(approvers)], n)
            for n, actor in enumerate(keepers)
        ]
        for future in futures:
            future.result(SECONDS + 120)

    assert not failures, failures[:5]
    saved = {name.split(":")[0] for name, count in outcomes.items() if name.endswith("saved")}
    method_operations = {
        "record_method",
        "edit_method",
        "add_evidence",
        "approve_method",
        "retire_method",
        "correct_method",
        "ask_in_a_transaction",
    }
    if SECONDS >= 15:
        assert method_operations <= saved, (method_operations - saved, outcomes)
    assert saved, outcomes

    # What the run left obeys the register's rules.
    for pk in tests:
        rows = list(Method.objects.filter(test_id=pk).order_by("version"))
        assert [row.version for row in rows] == list(range(1, len(rows) + 1))
        current = [row for row in rows if row.status == "approved"]
        assert len(current) <= 1
        if current:
            test = LabTest.objects.get(pk=pk)
            assert test.current_revision.method_id == current[0].pk
            assert methods.current_evidence(current[0]).exists()
    approved_ever = Method.objects.exclude(approved_by=None).count()
    assert AuditEvent.objects.filter(action="method.approved").count() == approved_ever
    print(
        f"\nstress {SECONDS:.0f}s: {sum(outcomes.values())} operations, no deadlock; "
        f"{Method.objects.count()} methods, {approved_ever} approvals",
        dict(sorted(outcomes.items())),
    )
