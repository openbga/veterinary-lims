"""The catalog's one lock order, under load: ordinary operations of reference intervals run
against component and test saves and corrections of the unit, the species and a breed they name,
from several accounts at once, and PostgreSQL reports no deadlock.

Ordinary refusals (a stale revision, an equal match, a unit in use) are expected and counted; a
deadlock or any other database error fails the test. It runs for CATALOG_STRESS_SECONDS (4 by
default; the review asked for 20 seconds, three runs in a row:
CATALOG_STRESS_SECONDS=20 uv run pytest catalog/tests/test_interval_lock_order_stress.py
--count is not used: run the command three times)."""

import datetime
import os
import random
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connections

from animals.models import Breed, Species
from animals.services import update_breed, update_species
from catalog import intervals
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import update_component, update_test
from catalog.models import Component, Unit
from catalog.models import Test as LabTest
from catalog.services import update_unit

from . import test_interval_database_rules as db_rules

setting = db_rules.setting
pytestmark = pytest.mark.django_db(transaction=True)
SECONDS = float(os.environ.get("CATALOG_STRESS_SECONDS", "4"))
SEXES = ("", "male", "female", "male_castrated", "female_spayed")


def test_ordinary_operations_never_deadlock(setting, make_user):
    wbc, dog, unit = setting["wbc"], setting["dog"], setting["unit"]
    beagle = Breed.objects.create(species=dog, name="Beagle")
    spare = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    actors = [make_user(f"stress-keeper-{n}", "supervisor") for n in range(6)]
    deadline = time.monotonic() + SECONDS
    outcomes = Counter()
    failures = []
    lock = threading.Lock()
    today = intervals.today()

    def fresh(model, pk):
        return model.objects.get(pk=pk)

    def add_interval(actor, rng):
        current = fresh(Component, wbc.pk)
        intervals.create_interval(
            actor=actor,
            component=wbc,
            species=dog,
            unit_shown=intervals.UnitShown(current.unit_id, fresh(Unit, current.unit_id).revision),
            sex=rng.choice(SEXES),
            breed=beagle if rng.random() < 0.3 else None,
            age_from=rng.choice([None, rng.randint(0, 5)]),
            age_from_unit="years",
            low=str(rng.randint(1, 5)),
            source="Synthetic stress",
            valid_from=today + datetime.timedelta(days=rng.randint(5, 400)),
        )

    def end_interval(actor, rng):
        rows = list(ReferenceInterval.objects.values_list("pk", "revision", "valid_from"))
        if not rows:
            return
        pk, revision, start = rng.choice(rows)
        intervals.update_interval(
            actor=actor,
            interval_id=pk,
            expected_revision=revision,
            reason="Synthetic stress",
            **(
                {"valid_to": start}
                if rng.random() < 0.5
                else {"source": f"Synthetic stress {rng.random()}"}
            ),
        )

    def save_component(actor, rng):
        current = fresh(Component, wbc.pk)
        changes = (
            {"unit": spare if current.unit_id == unit.pk else unit}
            if rng.random() < 0.3
            else {"name": f"White blood cells {rng.randint(0, 9)}"}
        )
        update_component(
            actor=actor,
            component_id=wbc.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            **changes,
        )

    def save_test(actor, rng):
        current = fresh(LabTest, wbc.test_id)
        update_test(
            actor=actor,
            test_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            turnaround=f"{rng.randint(1, 5)} business days",
        )

    def correct_unit(actor, rng):
        current = fresh(Unit, rng.choice([unit.pk, spare.pk]))
        update_unit(
            actor=actor,
            unit_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            description=f"Synthetic description {rng.randint(0, 9)}",
        )

    def correct_species(actor, rng):
        current = fresh(Species, dog.pk)
        update_species(
            actor=actor,
            species_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            scientific_name=f"Canis example {rng.randint(0, 9)}",
        )

    def correct_breed(actor, rng):
        current = fresh(Breed, beagle.pk)
        update_breed(
            actor=actor,
            breed_id=current.pk,
            expected_revision=current.revision,
            reason="Synthetic stress",
            name=f"Beagle {rng.randint(0, 9)}",
        )

    operations = (
        add_interval,
        add_interval,
        end_interval,
        save_component,
        save_test,
        correct_unit,
        correct_species,
        correct_breed,
    )

    def worker(actor, seed):
        rng = random.Random(seed)
        try:
            while time.monotonic() < deadline:
                operation = rng.choice(operations)
                try:
                    operation(actor, rng)
                except ValidationError:
                    outcome = f"{operation.__name__}: refused"
                except DatabaseError as exc:
                    with lock:
                        failures.append(f"{operation.__name__}: {exc}")
                    continue
                else:
                    outcome = f"{operation.__name__}: saved"
                with lock:
                    outcomes[outcome] += 1
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=len(actors)) as pool:
        for future in [pool.submit(worker, actor, n) for n, actor in enumerate(actors)]:
            future.result(SECONDS + 60)

    assert not failures, failures[:5]
    saved = sum(count for outcome, count in outcomes.items() if outcome.endswith("saved"))
    assert saved > 0, outcomes
    print(f"\nstress {SECONDS:.0f}s: {sum(outcomes.values())} operations, no deadlock", outcomes)
