"""The catalog's one lock order (catalog.lab_tests, docs/architecture.md): ordinary changes made at
once never deadlock; a lock out of order is refused, never taken; and a deadlock PostgreSQL still
raises is a stale form on the page, never a server error. Synthetic data only."""

import itertools
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction

from animals.models import Species
from animals.services import update_species
from catalog import choice_lists, lab_tests, services
from catalog.models import ChoiceList, ChoiceValue, Section, SpecimenType, Test, TestRevision, Unit
from catalog.revisions import CHANGED_MEANWHILE, References

from .test_review_revisions import change_component, change_test, worker

STRESS_SECONDS = 20
WORKERS = 8


def fresh(model, pk):
    return model.objects.get(pk=pk)


@pytest.mark.django_db(transaction=True)
def test_ordinary_changes_made_at_once_never_deadlock(  # noqa: C901
    keeper, make_user, antibody_test, serology, serum, whole_blood, dog, cat, mmol, pos_neg
):
    """For 20 seconds, eight sessions make only the changes the pages make, each as its page
    makes it: test edits that post the section, species and specimen types; numeric line edits
    that post the unit; lines added with a unit or a list; tests added; values added and changed;
    and single-record corrections of a section, a species, a specimen type, a unit and a list.
    A refusal (a stale revision, a retired choice) is an answer; any database error fails."""
    actors = [make_user(f"stress-{n}", "supervisor") for n in range(WORKERS)]
    other_unit = Unit.objects.create(code="UMOL-L", symbol="umol/L")
    other_list = choice_lists.create_choice_list(actor=keeper, code="OTHER", name="Other list")
    counter = itertools.count(1)
    errors, counts = [], {"saved": 0, "refused": 0}
    lock = threading.Lock()
    stop = time.monotonic() + STRESS_SECONDS
    t = antibody_test.pk

    def correct(actor, rng, n):
        which = rng.randrange(6)
        if which == 0:
            s = fresh(Section, serology.pk)
            services.update_section(
                actor=actor, section_id=s.pk, expected_revision=s.revision, reason="r",
                name=f"Serology {n}",
            )  # fmt: skip
        elif which == 1:
            d = fresh(Species, rng.choice([dog.pk, cat.pk]))
            update_species(
                actor=actor, species_id=d.pk, expected_revision=d.revision, reason="r",
                common_name=f"{d.code.title()} {n}",
            )  # fmt: skip
        elif which == 2:
            x = fresh(SpecimenType, rng.choice([serum.pk, whole_blood.pk]))
            services.update_specimen_type(
                actor=actor, specimen_type_id=x.pk, expected_revision=x.revision, reason="r",
                name=f"{x.code.title()} {n}",
            )  # fmt: skip
        elif which == 3:
            u = fresh(Unit, rng.choice([mmol.pk, other_unit.pk]))
            services.update_unit(
                actor=actor, unit_id=u.pk, expected_revision=u.revision, reason="r",
                symbol=f"{u.code.lower()} {n}",
            )  # fmt: skip
        elif which == 4:
            c = fresh(ChoiceList, rng.choice([pos_neg.pk, other_list.pk]))
            choice_lists.update_choice_list(
                actor=actor, choice_list_id=c.pk, expected_revision=c.revision, reason="r",
                name=f"{c.code.title()} {n}",
            )  # fmt: skip
        else:
            v = rng.choice(list(ChoiceValue.objects.filter(choice_list=pos_neg)))
            choice_lists.update_choice_value(
                actor=actor, choice_value_id=v.pk, expected_revision=v.revision, reason="r",
                label=f"{v.code.title()} {n}",
            )  # fmt: skip

    def save(actor, rng, n):
        test = fresh(Test, t)
        which = rng.randrange(6)
        if which == 0:
            change_test(
                actor, test, section=test.section, species=rng.choice([[dog], [dog, cat], []]),
                specimen_types=rng.choice([[serum], [serum, whole_blood]]), turnaround=f"{n} d",
            )  # fmt: skip
        elif which == 1:
            line = test.components.get(code="TITRE-IDX")
            unit = rng.choice([mmol, other_unit])
            change_component(actor, line, unit=unit, decimals=rng.randrange(0, 7))
        elif which == 2:
            lab_tests.add_component(
                actor=actor, test_id=t, code=f"N{n}", name=f"Number {n}", kind="numeric",
                unit=rng.choice([mmol, other_unit]), decimals=1,
            )  # fmt: skip
        elif which == 3:
            lab_tests.add_component(
                actor=actor, test_id=t, code=f"C{n}", name=f"Choice {n}", kind="choice",
                choice_list=rng.choice([pos_neg, other_list]),
            )  # fmt: skip
        elif which == 4:
            lab_tests.create_test(
                actor=actor, code=f"T{n}", name=f"Stress test {n}", section=serology,
                species=[dog, cat], specimen_types=[serum, whole_blood],
            )  # fmt: skip
        else:
            choice_lists.add_choice_value(
                actor=actor, choice_list_id=rng.choice([pos_neg.pk, other_list.pk]),
                code=f"V{n}", label=f"Value {n}",
            )  # fmt: skip

    def run(index):
        rng = random.Random(500 + index)
        while time.monotonic() < stop:
            n = next(counter)
            try:
                (correct if index < 3 else save)(actors[index], rng, n)
                kind = "saved"
            except ValidationError:
                kind = "refused"
            except Exception as error:  # noqa: BLE001
                with lock:
                    errors.append(f"{type(error).__name__}: {error}"[:300])
                continue
            with lock:
                counts[kind] += 1

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(worker, lambda i=i: run(i)) for i in range(WORKERS)]
        for future in futures:
            future.result(timeout=STRESS_SECONDS + 60)
    print("LOCK-ORDER-STRESS", counts, "errors", len(errors))
    assert errors == [], errors[:3]
    assert counts["saved"] > 100
    for test in Test.objects.all():
        numbers = list(TestRevision.objects.filter(test=test).values_list("number", flat=True))
        assert sorted(numbers) == list(range(1, len(numbers) + 1))
        assert test.current_revision.number == len(numbers)


@pytest.mark.django_db
def test_a_reference_record_asked_for_out_of_order_is_refused_not_locked(serology, mmol, dog):
    with transaction.atomic():
        held = References()
        held.hold(Section, [serology.pk])
        held.hold(Unit, [mmol.pk])
        assert held.hold(Section, [serology.pk]) == {serology.pk: serology}  # held: no new lock
        with pytest.raises(ValidationError, match="changed at the same moment"):
            held.hold(Species, [dog.pk])  # species come before units
    with transaction.atomic():
        held = References()
        later = Unit.objects.create(code="LATER", symbol="later/L")
        held.hold(Unit, [later.pk])
        with pytest.raises(ValidationError, match="changed at the same moment"):
            held.hold(Unit, [mmol.pk])  # a lower id of a kind already held


@pytest.mark.django_db
def test_a_deadlock_on_a_page_is_answered_as_a_stale_form(
    client, keeper, antibody_test, monkeypatch
):
    from django.urls import reverse
    from psycopg.errors import DeadlockDetected

    def deadlocked(**kwargs):
        error = DatabaseError("deadlock detected")
        error.__cause__ = DeadlockDetected("deadlock detected")
        raise error

    monkeypatch.setattr(lab_tests, "update_component", deadlocked)
    line = antibody_test.components.get(code="NOTE")
    client.force_login(keeper)
    response = client.post(
        reverse("catalog:component-edit", args=[antibody_test.pk, line.pk]),
        {
            "expected_revision": line.revision,
            "name": "Typed name",
            "order": line.order,
            "is_active": "on",
            "reason": "Typed reason",
        },
    )
    assert response.status_code == 200
    page = response.content.decode()
    assert CHANGED_MEANWHILE in page.replace("&#x27;", "'")
    assert "Typed name" in page and "Typed reason" in page

    def other_failure(**kwargs):
        raise DatabaseError("something else")

    monkeypatch.setattr(lab_tests, "update_component", other_failure)
    with pytest.raises(DatabaseError):
        client.post(
            reverse("catalog:component-edit", args=[antibody_test.pk, line.pk]),
            {"expected_revision": line.revision, "name": "x", "order": 1, "reason": "y"},
        )
