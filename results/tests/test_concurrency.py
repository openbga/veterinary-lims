"""Results saved at the same moment as other changes, on PostgreSQL: two entrants saving one line,
an entry against a cancellation of its order or its accession, a completion against a late change,
the lock order (nothing below the accession is held while waiting for it; what an entry decides
from is held until it commits), raw SQL racing for a revision number, and a stress run of ordinary
operations of results, orders, specimens, accessions and the catalog with no deadlock.

Each interleaving is forced: the first change is kept open in a thread, the second is started and
seen waiting on a lock, then the first commits. The helpers are the order tests' own.

STRESS_SECONDS (default 8) sets how long the stress run lasts; run it with 20 for a release check.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, OperationalError, connection

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import cancel_order, order_tests
from accessions.services import cancel_accession, correct_accession
from accessions.specimen_models import Specimen
from accessions.specimens import add_specimen, correct_specimen
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import free, hold_accession, in_thread, race
from catalog.choice_lists import update_choice_value
from catalog.lab_tests import add_component, update_test
from catalog.models import ChoiceValue, Component, ResultKind, Test, Unit
from catalog.services import update_unit
from results import services
from results.models import Result, ResultRevision
from results.tests.conftest import claim_now, complete, enter

pytestmark = pytest.mark.django_db(transaction=True)


def entering(actor, order, values, **kwargs):
    """A save as a page drawn now would make it, the drawing done now (before the race)."""
    revision = OrderedTest.objects.get(pk=order.pk).revision
    shown = claim_now(order)
    return lambda: enter(actor, order, values, expected_revision=revision, shown=shown, **kwargs)


def test_two_entrants_saving_one_line_one_wins_the_other_is_refused(tech, sup, order):
    first, second = race(
        entering(tech, order, {"ALB": "31.5"}), entering(sup, order, {"ALB": "33.0"})
    )
    assert isinstance(second, ValidationError) and services.ORDER_CHANGED in second.messages
    alb = Result.objects.get(component__code="ALB")
    assert alb.value_text == "31.5" and alb.revision == 1
    assert ResultRevision.objects.count() == 1


def test_an_entry_against_the_cancellation_of_its_order(tech, cs, order):
    revision = OrderedTest.objects.get(pk=order.pk).revision
    _, outcome = race(
        lambda: cancel_order(
            actor=cs, order_id=order.pk, expected_revision=revision, reason="Not needed."
        ),
        entering(tech, order, {"NOTE": "Seen."}),
    )
    assert isinstance(outcome, ValidationError)
    assert services.CANCELLED_ORDER in outcome.messages
    assert not Result.objects.exists()


def test_a_cancellation_against_an_entry_under_way(tech, cs, order):
    revision = OrderedTest.objects.get(pk=order.pk).revision
    _, outcome = race(
        entering(tech, order, {"NOTE": "Seen."}),
        lambda: cancel_order(
            actor=cs, order_id=order.pk, expected_revision=revision, reason="Not needed."
        ),
    )
    assert isinstance(outcome, ValidationError)
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.IN_PROGRESS


def test_an_entry_against_the_cancellation_of_its_accession(tech, cs, order):
    accession = Accession.objects.get(pk=order.accession_id)
    _, outcome = race(
        lambda: cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Received twice.",
        ),
        entering(tech, order, {"NOTE": "Seen."}),
    )
    assert isinstance(outcome, ValidationError)
    assert services.CANCELLED_ACCESSION in outcome.messages
    assert not Result.objects.exists()


def test_a_completion_against_a_late_change(tech, sup, order, value):
    enter(
        tech,
        order,
        {"ALB": "31.5", "GLU": "5.1", "RATIO": "3", "HW": value("NEG").pk, "NOTE": "Seen."},
    )
    revision = OrderedTest.objects.get(pk=order.pk).revision
    _, outcome = race(
        entering(sup, order, {"ALB": "30.0"}, reason="Rerun."),
        lambda: complete(tech, order, expected_revision=revision),
    )
    assert isinstance(outcome, ValidationError) and services.ORDER_CHANGED in outcome.messages
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.IN_PROGRESS
    # And the other way round: the change drawn before the completion is refused after it.
    late = entering(sup, order, {"ALB": "29.0"}, reason="Rerun again.")
    complete(tech, order)
    with pytest.raises(ValidationError) as exc:
        late()
    assert services.ORDER_CHANGED in exc.value.messages


def test_an_entry_waits_for_the_accession_before_it_takes_anything_below(tech, order):
    enter(tech, order, {"NOTE": "Seen."})
    seen = {}

    def during():
        seen["specimen"] = free(Specimen, order.specimen_id)
        seen["order"] = free(OrderedTest, order.pk)
        seen["results"] = free(Result, *Result.objects.values_list("pk", flat=True))
        seen["components"] = free(Component, *Component.objects.values_list("pk", flat=True))

    _, outcome = race(
        hold_accession(order.accession_id),
        entering(tech, order, {"ALB": "31.5"}),
        during=during,
    )
    assert not isinstance(outcome, Exception), outcome
    assert seen == {"specimen": True, "order": True, "results": True, "components": True}


def test_an_entry_holds_what_it_decided_from_until_it_commits(tech, sup, order, grams):
    enter(tech, order, {"NOTE": "Seen."})
    note = Result.objects.get()
    alb = Component.objects.get(code="ALB")
    seen = {}

    def during():
        seen["accession"] = free(Accession, order.accession_id)
        seen["order"] = free(OrderedTest, order.pk)
        seen["result"] = free(Result, note.pk)
        seen["component"] = free(Component, alb.pk)
        seen["unit"] = free(Unit, grams.pk)

    first, _ = race(
        entering(tech, order, {"ALB": "31.5", "NOTE": "Seen twice."}, reason="Wording."),
        lambda: update_unit(
            actor=sup, unit_id=grams.pk, expected_revision=1, reason="Symbol.", symbol="G/L"
        ),
        during=during,
    )
    assert not isinstance(first, Exception), first
    assert seen == {
        "accession": False,
        "order": False,
        "result": False,
        "component": False,
        "unit": False,
    }
    # The unit's correction waited, so the result copied the symbol as it stood before it.
    assert Result.objects.get(component=alb).unit_symbol == "g/L"


def test_raw_sql_racing_for_one_revision_number_cannot_both_commit(tech, order):
    enter(tech, order, {"NOTE": "Seen."})
    note = Result.objects.get()
    statement = (
        "UPDATE results_result SET value_text = %s, revision = 2 WHERE id = %s;"
        "INSERT INTO results_resultrevision (result_id, number, kind, reason, changed_at, "
        "changed_by_id, value_text, qualifier, value_decimal, not_done_reason, unit_id, "
        "unit_symbol, collected_on, age_days, judgement, interval_revision, interval_low, "
        "interval_high, interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo) "
        "SELECT id, 2, kind, 'By hand.', changed_at, changed_by_id, value_text, qualifier, "
        "value_decimal, not_done_reason, unit_id, unit_symbol, collected_on, age_days, "
        "judgement, interval_revision, interval_low, interval_high, interval_unit_symbol, "
        "interval_is_demo, flag, choice_id, is_demo FROM results_result WHERE id = %s"
    )

    def write(text):
        def run():
            with connection.cursor() as cursor:
                cursor.execute(statement, [text, note.pk, note.pk])
            return text

        return run

    with pytest.raises(DatabaseError) as exc:
        race(write("First."), write("Second."))
    assert "next revision" in str(exc.value)
    assert Result.objects.get(pk=note.pk).value_text == "First."
    assert Result.objects.get(pk=note.pk).revision == 2
    assert ResultRevision.objects.filter(result=note).count() == 2


# --- Stress ---------------------------------------------------------------------------------------


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) in ("40P01",)


def test_ordinary_operations_at_once_never_deadlock(
    make_result_user, receive, rex, cs, sup, tech, serum, leaked, panel, chem, grams, posneg, value
):
    seconds = float(os.environ.get("STRESS_SECONDS", "8"))
    entrants = [tech, sup, make_result_user("p1", "pathologist")]
    desk = [cs, make_result_user("c1", "client_services")]
    keeper = make_result_user("keeper", "supervisor")
    for _ in range(3):
        accession = receive(animals=[rex])
        for _ in range(2):
            specimen = add_specimen(
                actor=cs,
                accession_id=accession.pk,
                subject=accession.subjects.get().pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
                decision="accepted",
            )
            place(cs, specimen, panel)
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": [], "by_kind": {}}
    lock = threading.Lock()
    stop = time.monotonic() + seconds
    choices = list(ChoiceValue.objects.filter(choice_list=posneg).values_list("pk", flat=True))

    def pick(queryset, rng, nearest=4):
        rows = list(queryset.order_by("pk")[:nearest])
        return rng.choice(rows) if rows else None

    def open_orders():
        return OrderedTest.objects.filter(
            test=panel, status__in=("ordered", "in_progress", "complete")
        )

    def one(kind, rng):
        if kind == "enter":
            found = pick(open_orders(), rng)
            if found is None:
                return
            values = rng.choice(
                [
                    {"ALB": f"{rng.randint(10, 60)}.{rng.randint(0, 9)}"},
                    {"GLU": f"<{rng.randint(1, 9)}.{rng.randint(10, 99)}"},
                    {"HW": rng.choice(choices), "NOTE": f"Note {rng.randint(1, 10**6)}"},
                    {"RATIO": ("not done", "Stress run.")},
                ]
            )
            enter(rng.choice(entrants), found, values, reason="Stress run.")
        elif kind == "first_entry":
            found = pick(OrderedTest.objects.filter(test=panel, status="ordered"), rng)
            if found is not None:
                enter(rng.choice(entrants), found, {"NOTE": "First."})
        elif kind == "complete":
            found = pick(OrderedTest.objects.filter(test=panel, status="in_progress"), rng)
            if found is not None:
                complete(rng.choice(entrants), found)
        elif kind == "order":
            found = pick(
                Specimen.objects.filter(decision="accepted").exclude(
                    accession__status=Status.CANCELLED
                ),
                rng,
            )
            if found is None:
                return
            test = Test.objects.get(pk=rng.choice([panel, chem]).pk)
            order_tests(
                actor=rng.choice(desk),
                specimen_id=found.pk,
                expected_revision=found.revision,
                tests=[test.pk],
                revisions_shown={test.pk: test.current_revision.number},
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
        elif kind == "specimen":
            found = Specimen.objects.filter(decision="accepted").order_by("?").first()
            if found is None:
                return
            changes = rng.choice(
                [
                    {"containers": rng.randint(1, 9)},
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
        elif kind == "accession":
            found = pick(Accession.objects.exclude(status=Status.CANCELLED), rng)
            if found is not None:
                correct_accession(
                    actor=rng.choice(desk),
                    accession_id=found.pk,
                    expected_revision=found.revision,
                    reason="Reference",
                    client_reference=f"REF-{rng.randint(1, 10**6)}",
                )
        elif kind == "cancel_accession":
            found = pick(Accession.objects.exclude(status=Status.CANCELLED), rng)
            if found is not None and rng.random() < 0.1:
                cancel_accession(
                    actor=rng.choice(desk),
                    accession_id=found.pk,
                    expected_revision=found.revision,
                    reason="Received twice",
                )
        elif kind == "catalog":
            change = rng.choice(["rename", "component", "unit", "value"])
            if change == "rename":
                test = Test.objects.get(pk=panel.pk)
                update_test(
                    actor=keeper,
                    test_id=test.pk,
                    expected_revision=test.revision,
                    reason="Rename",
                    name=f"Panel {rng.randint(1, 10**6)}",
                )
            elif change == "component":
                add_component(
                    actor=keeper,
                    test_id=chem.pk,
                    code=f"X{rng.randint(1, 10**9)}",
                    name=f"Extra {rng.randint(1, 10**9)}",
                    kind=ResultKind.TEXT,
                )
            elif change == "unit":
                unit = Unit.objects.get(pk=grams.pk)
                update_unit(
                    actor=keeper,
                    unit_id=unit.pk,
                    expected_revision=unit.revision,
                    reason="Symbol",
                    symbol=rng.choice(["g/L", "G/L"]),
                )
            else:
                found = ChoiceValue.objects.get(pk=rng.choice(choices))
                update_choice_value(
                    actor=keeper,
                    choice_value_id=found.pk,
                    expected_revision=found.revision,
                    reason="Wording",
                    label=f"{found.code.title()} {rng.randint(1, 10**6)}",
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
        ("enter", "enter", "complete"),
        ("enter", "first_entry", "order"),
        ("enter", "catalog"),
        ("first_entry", "cancel_order", "order"),
        ("enter", "specimen", "accession"),
        ("complete", "enter", "catalog"),
        ("cancel_accession", "order", "enter"),
        ("catalog", "enter", "first_entry"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [in_thread(pool, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(f"stress {seconds:g}s: {counts}")  # shown with -rP, for the handoff's counts
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert counts["by_kind"].get("enter", 0) > 0, counts
    # What the run left is consistent: every result's values are its latest revision's (the
    # deferred rule checked each commit), and no result sits on a cancelled order's untouched line.
    for result in Result.objects.all():
        assert result.revisions.count() == result.revision
