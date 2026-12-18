"""Independent review, round 2, of the test catalog's fix round (faaf455): the cases next to each
fix. Tests named test_finding_* assert the intended behaviour and fail on faaf455; tests named
test_question_* record what happens now and pass; test_followup_* are the frame's recovered-typing
case on main's create forms (not part of this item).

Synthetic data only. Tests that migrate the test database always migrate it forward again.
"""

import importlib
import itertools
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.operations.special import RunSQL
from django.urls import reverse

from animals.services import update_species
from catalog import choice_lists, lab_tests, services
from catalog.models import (
    ChoiceList,
    ChoiceValue,
    Component,
    ResultKind,
    Test,
    TestRevision,
    Unit,
)
from core.models import AuditEvent

from .test_review_revisions import change_component, change_test, wait_for_row_waiter, worker

WAIT = 20
# Reversing down to 0004's guard first reverses every later migration that stands on the
# catalog, each after Django renders the project state. With every app's migrations that
# takes longer than WAIT on a loaded runner, so the migrator gets this long to reach it.
REACH = 120
TEST_CATALOG_TABLES = [
    "catalog_test",
    "catalog_test_species",
    "catalog_test_specimen_types",
    "catalog_testrevision",
    "catalog_component",
    "catalog_choicelist",
    "catalog_choicevalue",
]
REFUSED_0004 = "catalog.0004_test_catalog_rules cannot be unapplied"
REFUSED_0003 = "catalog.0003_test_catalog cannot be unapplied"


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied():
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'catalog' ORDER BY name")
        return [row[0] for row in cursor.fetchall()]


def triggers(tables=None):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgrelid::regclass::text || '.' || tgname FROM pg_trigger "
            "WHERE NOT tgisinternal AND tgrelid::regclass::text = ANY(%s) ORDER BY 1",
            [tables or TEST_CATALOG_TABLES],
        )
        return [row[0] for row in cursor.fetchall()]


def tables():
    return set(TEST_CATALOG_TABLES) & set(connection.introspection.table_names())


def points_at_newest():
    """Tests whose current revision is not their highest-numbered one."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT t.code FROM catalog_test t WHERE t.current_revision_id IS DISTINCT FROM "
            "(SELECT r.id FROM catalog_testrevision r WHERE r.test_id = t.id "
            "ORDER BY r.number DESC LIMIT 1)"
        )
        return [row[0] for row in cursor.fetchall()]


def fresh(model, pk):
    return model.objects.get(pk=pk)


# 1. TC-01 to TC-03: lock order, mixing, numbering ------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("case", ["unit-newly-chosen", "unit-kept-as-the-form-posts", "list"])
def test_finding_a_correction_in_the_written_order_deadlocks_with_a_component_save(
    keeper, antibody_test, serology, mmol, case
):
    """catalog.revisions.content: "A transaction that corrects several of these records at once
    should lock them in the same order" (the section, the species, the specimen types, the
    units, the choice lists). Intended: such a correction and a component save both complete.

    A component save holds its unit or list FOR SHARE before the test and before the freeze's
    section (catalog.lab_tests: `_held_active` first). A correction that locks the section and
    then that unit, the written order, waits for the save's unit while the save's freeze waits for
    its section: PostgreSQL aborts one with a deadlock. The component form posts the unit of a
    numeric line on every save, so an ordinary edit of a numeric line takes the unit first too."""
    line = antibody_test.components.get(code="TITRE-IDX")
    if case == "unit-newly-chosen":
        record = Unit.objects.create(code="UMOL-L", symbol="umol/L")
        save = lambda: change_component(keeper, line, unit=record)  # noqa: E731
    elif case == "unit-kept-as-the-form-posts":
        record = mmol
        save = lambda: change_component(keeper, line, unit=mmol, name="Index")  # noqa: E731
    else:
        record = choice_lists.create_choice_list(actor=keeper, code="OTHER", name="Other list")
        save = lambda: lab_tests.add_component(  # noqa: E731
            actor=keeper, test_id=antibody_test.pk, code="NEW", name="New", kind="choice",
            choice_list=record,
        )  # fmt: skip

    def correct_second():
        if isinstance(record, Unit):
            services.update_unit(
                actor=keeper, unit_id=record.pk, expected_revision=fresh(Unit, record.pk).revision,
                reason="Review", symbol=record.symbol + "x",
            )  # fmt: skip
        else:
            choice_lists.update_choice_list(
                actor=keeper, choice_list_id=record.pk,
                expected_revision=fresh(ChoiceList, record.pk).revision, reason="Review",
                name="Renamed list",
            )  # fmt: skip

    errors = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with transaction.atomic():
                services.update_section(
                    actor=keeper, section_id=serology.pk, expected_revision=serology.revision,
                    reason="Review", name="Corrected section",
                )  # fmt: skip
                pending = pool.submit(worker, save)
                wait_for_row_waiter(pending)  # the save holds its record and waits for the section
                correct_second()
        except DatabaseError as error:
            errors.append(f"correction: {type(error.__cause__).__name__}")
        try:
            pending.result(timeout=WAIT)
        except DatabaseError as error:
            errors.append(f"component save: {type(error.__cause__).__name__}")
    assert errors == []


GENERATION = " g"


def generation(label):
    return int(label.rsplit(GENERATION, 1)[1])


@pytest.mark.django_db(transaction=True)
def test_stress_no_revision_mixes_two_committed_states_and_numbers_stay_contiguous(  # noqa: C901
    keeper, make_user, antibody_test, serology, serum, dog, cat, mmol, pos_neg
):
    """Correctors rename the section, the species, the specimen type, the unit and the choice
    list together, each transaction to one generation, in the written lock order; savers edit
    tests and components (the form's way: a test edit names its section), add, retire and
    reactivate lines, and add and relabel values, for eight seconds. Every revision written must
    carry one generation in all five labels; numbers must run 1..N with no repeat; the pointer
    must be the newest; no two consecutive revisions may be equal. Refusals for a stale counter
    are expected. A deadlock is counted, not failed: a correction of several records in one
    transaction is not something the application does (see
    test_finding_a_correction_in_the_written_order_deadlocks_with_a_component_save; this run can
    show a second pattern of it, a test edit naming its section beside a component save of the
    same test); any other error fails."""
    correctors = [make_user(f"corrector-{n}", "supervisor") for n in range(2)]
    savers = [make_user(f"saver-{n}", "supervisor") for n in range(4)]
    second = lab_tests.create_test(
        actor=keeper, code="SECOND", name="Second test", section=serology, species=[dog],
        specimen_types=[serum],
    )  # fmt: skip
    lab_tests.add_component(
        actor=keeper, test_id=second.pk, code="NUM", name="Number", kind=ResultKind.NUMERIC,
        unit=mmol, decimals=1,
    )  # fmt: skip
    lab_tests.add_component(
        actor=keeper, test_id=second.pk, code="CHO", name="Choice", kind=ResultKind.CHOICE,
        choice_list=pos_neg,
    )  # fmt: skip
    extra = lab_tests.add_component(
        actor=keeper, test_id=antibody_test.pk, code="EXTRA", name="Extra", kind=ResultKind.TEXT
    )
    tests = [antibody_test.pk, second.pk]
    counter = itertools.count(1)
    numbering = threading.Lock()

    def correct(actor, g):
        with transaction.atomic():
            s = fresh(type(serology), serology.pk)
            services.update_section(
                actor=actor, section_id=s.pk, expected_revision=s.revision, reason="g",
                name=f"Serology{GENERATION}{g}",
            )  # fmt: skip
            d = fresh(type(dog), dog.pk)
            update_species(
                actor=actor, species_id=d.pk, expected_revision=d.revision, reason="g",
                common_name=f"Dog{GENERATION}{g}",
            )  # fmt: skip
            t = fresh(type(serum), serum.pk)
            services.update_specimen_type(
                actor=actor, specimen_type_id=t.pk, expected_revision=t.revision, reason="g",
                name=f"Serum{GENERATION}{g}",
            )  # fmt: skip
            u = fresh(Unit, mmol.pk)
            services.update_unit(
                actor=actor, unit_id=u.pk, expected_revision=u.revision, reason="g",
                symbol=f"mmol/L{GENERATION}{g}",
            )  # fmt: skip
            c = fresh(ChoiceList, pos_neg.pk)
            choice_lists.update_choice_list(
                actor=actor, choice_list_id=c.pk, expected_revision=c.revision, reason="g",
                name=f"Neg-pos{GENERATION}{g}",
            )  # fmt: skip

    correct(keeper, 0)
    for pk in tests:
        change_test(keeper, fresh(Test, pk), turnaround="Start")

    errors, counts = [], {"saved": 0, "refused": 0, "corrected": 0}
    lock = threading.Lock()
    stop = time.monotonic() + 8

    def save(actor, rng):
        test = fresh(Test, rng.choice(tests))
        choice = rng.randrange(7)
        if choice == 0:
            line = test.components.filter(kind=ResultKind.TEXT, is_active=True).first()
            if line is not None:
                change_component(actor, line, name=f"Text {rng.random():.8f}")
        elif choice == 1:
            change_test(actor, test, turnaround=f"{rng.randrange(1, 9999)} days")
        elif choice == 2:
            line = test.components.filter(kind=ResultKind.NUMERIC).first()
            change_component(actor, line, decimals=rng.randrange(0, 7))
        elif choice == 3:
            species = [dog] if rng.random() < 0.5 else [dog, cat]
            change_test(actor, test, section=test.section, species=species)
        elif choice == 4:
            lab_tests.add_component(
                actor=actor, test_id=test.pk, code=f"X{next(counter)}",
                name=f"Added {rng.random()}", kind=ResultKind.TEXT,
            )  # fmt: skip
        elif choice == 5:
            line = fresh(Component, extra.pk)
            change_component(actor, line, is_active=not line.is_active)
        else:
            if rng.random() < 0.5:
                choice_lists.add_choice_value(
                    actor=actor, choice_list_id=pos_neg.pk, code=f"V{next(counter)}",
                    label=f"Value {rng.random()}",
                )  # fmt: skip
            else:
                value = ChoiceValue.objects.get(choice_list=pos_neg, code="NEG")
                choice_lists.update_choice_value(
                    actor=actor, choice_value_id=value.pk, expected_revision=value.revision,
                    reason="v", label=f"Negative {rng.random():.6f}",
                )  # fmt: skip

    def run(index):
        rng = random.Random(index)
        while time.monotonic() < stop:
            kind = "saved"
            try:
                if index < len(correctors):
                    with numbering:
                        g = next(counter)
                    correct(correctors[index], g)
                    kind = "corrected"
                else:
                    save(savers[index - len(correctors)], rng)
            except ValidationError:
                kind = "refused"
            except Exception as error:  # noqa: BLE001
                with lock:
                    if "deadlock detected" in str(error):
                        counts["deadlocks"] += 1
                    else:
                        errors.append(f"{type(error).__name__}: {error}"[:200])
                continue
            with lock:
                counts[kind] += 1

    counts["deadlocks"] = 0
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(worker, lambda i=i: run(i)) for i in range(6)]
        for future in futures:
            future.result(timeout=90)
    print("STRESS-MIXING", counts)
    assert errors == [], errors[:5]
    assert counts["saved"] > 50 and counts["corrected"] > 5, counts
    assert points_at_newest() == []
    for pk in tests:
        revisions = list(TestRevision.objects.filter(test_id=pk).order_by("number"))
        assert [r.number for r in revisions] == list(range(1, len(revisions) + 1))
        for earlier, later in itertools.pairwise(revisions):
            assert earlier.content != later.content, (pk, later.number)
        for revision in revisions:
            content = revision.content
            labels = [content["test"]["section"]["name"]]
            labels += [s["common_name"] for s in content["test"]["species"] if s["id"] == dog.pk]
            labels += [t["name"] for t in content["test"]["specimen_types"]]
            labels += [c["unit"]["symbol"] for c in content["components"] if c["unit"]]
            labels += [c["choice_list"]["name"] for c in content["components"] if c["choice_list"]]
            if all(GENERATION in label for label in labels):
                assert len({generation(label) for label in labels}) == 1, (revision.number, labels)


@pytest.mark.django_db(transaction=True)
def test_finding_ordinary_concurrent_changes_deadlock_on_a_reference_record(
    keeper, make_user, antibody_test, serology, serum, dog, cat, mmol, pos_neg
):
    """docs/architecture.md: the freeze holds each record it names FOR SHARE "in a fixed order
    ..., so the labels come from one committed state; a correction of one of them locks only
    that record, so the two cannot deadlock" (ruling TC-01: held in a fixed written-down order).
    Intended: the application's own changes, as its pages make them, never deadlock.

    Run for up to 30 seconds, stopping at the first error: one record corrected per transaction
    (a section, species, specimen type, unit or list renamed); test edits that post the section
    and the species; numeric line edits that post the unit; lines added with a unit or a list;
    values added. Observed on faaf455 (pids mapped to operations in review runs): a line added
    with a list holds the list FOR SHARE before the test and waits for the test; a numeric save
    of the same test holds the test and its freeze asks for the list FOR SHARE; a value being
    added to the list (FOR UPDATE since TC-12) or the list being renamed waits FOR UPDATE ahead
    of it; PostgreSQL aborts one of the three with a deadlock. Numbering and the newest pointer
    still hold."""
    workers = [make_user(f"worker-{n}", "supervisor") for n in range(6)]
    other_unit = Unit.objects.create(code="UMOL-L", symbol="umol/L")
    counter = itertools.count(1)
    errors, counts = [], {"saved": 0, "refused": 0}
    lock = threading.Lock()
    stop = time.monotonic() + 30
    t = antibody_test.pk

    def correct(actor, rng):
        n = next(counter)
        which = rng.randrange(5)
        if which == 0:
            s = fresh(type(serology), serology.pk)
            services.update_section(
                actor=actor, section_id=s.pk, expected_revision=s.revision, reason="r",
                name=f"Serology {n}",
            )  # fmt: skip
        elif which == 1:
            d = fresh(type(dog), dog.pk)
            update_species(
                actor=actor, species_id=d.pk, expected_revision=d.revision, reason="r",
                common_name=f"Dog {n}",
            )  # fmt: skip
        elif which == 2:
            x = fresh(type(serum), serum.pk)
            services.update_specimen_type(
                actor=actor, specimen_type_id=x.pk, expected_revision=x.revision, reason="r",
                name=f"Serum {n}",
            )  # fmt: skip
        elif which == 3:
            u = fresh(Unit, rng.choice([mmol.pk, other_unit.pk]))
            services.update_unit(
                actor=actor, unit_id=u.pk, expected_revision=u.revision, reason="r",
                symbol=f"{u.code.lower()} {n}",
            )  # fmt: skip
        else:
            c = fresh(ChoiceList, pos_neg.pk)
            choice_lists.update_choice_list(
                actor=actor, choice_list_id=c.pk, expected_revision=c.revision, reason="r",
                name=f"Neg-pos {n}",
            )  # fmt: skip

    def save(actor, rng):
        test = fresh(Test, t)
        n = next(counter)
        which = rng.randrange(5)
        if which == 0:
            species = [dog] if rng.random() < 0.5 else [dog, cat]
            change_test(actor, test, section=test.section, species=species, turnaround=f"{n} d")
        elif which == 1:
            line = test.components.get(code="TITRE-IDX")
            unit = mmol if rng.random() < 0.5 else other_unit
            change_component(actor, line, unit=unit, decimals=rng.randrange(0, 7))
        elif which == 2:
            lab_tests.add_component(
                actor=actor, test_id=t, code=f"N{n}", name=f"Number {n}", kind="numeric",
                unit=rng.choice([mmol, other_unit]), decimals=1,
            )  # fmt: skip
        elif which == 3:
            lab_tests.add_component(
                actor=actor, test_id=t, code=f"C{n}", name=f"Choice {n}", kind="choice",
                choice_list=pos_neg,
            )  # fmt: skip
        else:
            choice_lists.add_choice_value(
                actor=actor, choice_list_id=pos_neg.pk, code=f"V{n}", label=f"Value {n}"
            )

    def run(index):
        rng = random.Random(100 + index)
        while time.monotonic() < stop and not errors:
            try:
                (correct if index < 2 else save)(workers[index], rng)
                kind = "saved"
            except ValidationError:
                kind = "refused"
            except Exception as error:  # noqa: BLE001
                with lock:
                    errors.append(f"{type(error).__name__}: {error}"[:300])
                continue
            with lock:
                counts[kind] += 1

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(worker, lambda i=i: run(i)) for i in range(6)]
        for future in futures:
            future.result(timeout=90)
    print("STRESS-SINGLE", counts)
    assert points_at_newest() == []
    numbers = list(TestRevision.objects.filter(test_id=t).order_by("number"))
    assert [r.number for r in numbers] == list(range(1, len(numbers) + 1))
    for earlier, later in itertools.pairwise(numbers):
        assert earlier.content != later.content
    assert errors == [], errors[:3]


# 2. TC-04: the newest revision at commit, by every write path -------------------------------------


def insert_revision(test_id, number, actor_id):
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO catalog_testrevision (test_id, number, content, reason, created_at, "
            "created_by_id) VALUES (%s, %s, '{}'::jsonb, '', now(), %s) RETURNING id",
            [test_id, number, actor_id],
        )
        return cursor.fetchone()[0]


def point(test_id, revision_id):
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE catalog_test SET current_revision_id = %s WHERE id = %s", [revision_id, test_id]
        )


def at_commit(write):
    """Run `write` in a transaction and check the deferred rules as its COMMIT would."""
    with transaction.atomic():
        write()
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


@pytest.mark.django_db
def test_tc04_raw_sql_in_several_statements(keeper, antibody_test):
    n = antibody_test.current_revision.number
    t = antibody_test.pk

    def two_moved_to_the_first():
        first = insert_revision(t, n + 1, keeper.pk)
        insert_revision(t, n + 2, keeper.pk)
        point(t, first)

    def moved_then_a_newer_one():
        point(t, insert_revision(t, n + 1, keeper.pk))
        insert_revision(t, n + 2, keeper.pk)

    def a_lower_free_number_after_the_pointer():
        # Numbers 1..n are taken; one inserted below the pointer is impossible (unique, >= 1).
        insert_revision(t, 0, keeper.pk)

    for write, message in (
        (two_moved_to_the_first, "newest revision"),
        (moved_then_a_newer_one, "newest revision"),
        (a_lower_free_number_after_the_pointer, "testrevision_number"),
    ):
        with pytest.raises(IntegrityError, match=message):
            at_commit(write)
    # Both moved, to the newest: commits.
    at_commit(
        lambda: (
            insert_revision(t, n + 1, keeper.pk),
            point(t, insert_revision(t, n + 2, keeper.pk)),
        )
    )
    assert points_at_newest() == []


@pytest.mark.django_db
def test_tc04_raw_sql_in_one_statement(keeper, antibody_test):
    n = antibody_test.current_revision.number
    t = antibody_test.pk
    alone = (
        "INSERT INTO catalog_testrevision (test_id, number, content, reason, created_at, "
        "created_by_id) VALUES (%s, %s, '{}'::jsonb, '', now(), %s)"
    )
    with pytest.raises(IntegrityError, match="newest revision"):
        at_commit(lambda: connection.cursor().execute(alone, [t, n + 1, keeper.pk]))
    moved = (
        "WITH r AS (INSERT INTO catalog_testrevision (test_id, number, content, reason, "
        "created_at, created_by_id) VALUES (%s, %s, '{}'::jsonb, '', now(), %s) RETURNING id) "
        "UPDATE catalog_test SET current_revision_id = (SELECT id FROM r) WHERE id = %s"
    )
    # One statement that writes the revision and moves the pointer: whatever the outcome, a
    # commit never leaves the pointer behind the newest.
    try:
        at_commit(lambda: connection.cursor().execute(moved, [t, n + 1, keeper.pk, t]))
    except IntegrityError as refused:
        print("ONE-STATEMENT-MOVE refused:", str(refused).splitlines()[0])
    assert points_at_newest() == []


@pytest.mark.django_db(transaction=True)
def test_tc04_seed_demo_and_reset_demo_leave_every_test_at_its_newest(
    monkeypatch, settings, tmp_path
):
    from catalog.tests.test_lab_tests import original_demo_tests

    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-review-password-only")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "separate-review-admin-password")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    settings.MEDIA_ROOT = str(tmp_path)
    call_command("seed_demo", verbosity=0)
    assert original_demo_tests().count() == 9 and points_at_newest() == []
    finding = Test.objects.get(code="DEMO-FIND").components.get()
    assert finding.kind == "culture"
    assert {finding.amount_list.code, finding.identification_list.code} == {"DEMO-AMT", "DEMO-ID"}
    assert Test.objects.get(code="DEMO-TITRE").components.get().kind == ResultKind.TITRE
    assert (
        Test.objects.get(code="DEMO-CALC").components.get(code="SHARE").calculation["operation"]
        == "ratio"
    )
    call_command("seed_demo", verbosity=0)
    assert points_at_newest() == []
    call_command("reset_demo", interactive=False, verbosity=0)
    assert original_demo_tests().count() == 9 and points_at_newest() == []
    finding = Test.objects.get(code="DEMO-FIND").components.get()
    assert finding.kind == "culture"
    assert {finding.amount_list.code, finding.identification_list.code} == {"DEMO-AMT", "DEMO-ID"}
    assert Test.objects.get(code="DEMO-TITRE").components.get().kind == ResultKind.TITRE
    assert (
        Test.objects.get(code="DEMO-CALC").components.get(code="SHARE").calculation["operation"]
        == "ratio"
    )


@pytest.mark.django_db(transaction=True)
def test_question_0004_applied_over_tests_written_at_0003_does_not_check_them(
    keeper, serology, serum
):
    """Recorded behaviour: 0004's rule is a deferred constraint trigger, which checks the rows a
    transaction writes and never the rows already there. Tests written while the database is at
    0003 (reached by an empty round trip; no rule is in force then) are not checked when 0004 is
    applied: a test whose pointer is behind its newest revision stays so, and an order would use
    the older one until the test's next change. The services always point at the newest."""
    try:
        migrate([("catalog", "0003_test_catalog")])
        # Written with SQL naming only the columns that exist at 0003: the services and models
        # write today's (a revision's method column and the method register's tables come with
        # 0021, which is not applied here).
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO catalog_test (code, name, turnaround, submitter_note, is_active, "
                "revision, section_id) VALUES ('AT0003', 'Written at 0003', '', '', true, 1, %s) "
                "RETURNING id",
                [serology.pk],
            )
            test_id = cursor.fetchone()[0]
            cursor.execute(
                "INSERT INTO catalog_test_specimen_types (test_id, specimentype_id) "
                "VALUES (%s, %s)",
                [test_id, serum.pk],
            )
            first = None
            for number in (1, 2):
                cursor.execute(
                    "INSERT INTO catalog_testrevision (test_id, number, content, reason, "
                    "created_at, created_by_id) VALUES (%s, %s, '{}'::jsonb, '', now(), %s) "
                    "RETURNING id",
                    [test_id, number, keeper.pk],
                )
                first = first or cursor.fetchone()[0]
            cursor.execute(
                "UPDATE catalog_test SET current_revision_id = %s WHERE id = %s",
                [first, test_id],
            )
        migrate()
        assert "0004_test_catalog_rules" in applied()
        assert points_at_newest() == ["AT0003"]
        test = Test.objects.get(pk=test_id)
        assert test.current_revision.number == 1
        healed = change_test(keeper, test, turnaround="Next day")
        assert healed.revision_made.number == 3 and points_at_newest() == []
    finally:
        migrate()


# 3. TC-05 to TC-07 and TC-10 to TC-12: the neighbours -------------------------------------------


def test_form_data(test, **changes):
    data = {
        "name": test.name,
        "section": test.section_id,
        "species": [s.pk for s in test.species.all()],
        "specimen_types": [t.pk for t in test.specimen_types.all()],
        "turnaround": test.turnaround,
        "submitter_note": test.submitter_note,
        "expected_revision": test.revision,
        "reason": "Review",
    }
    if test.is_active:
        data["is_active"] = "on"
    data.update(changes)
    return {k: v for k, v in data.items() if v is not None}


test_form_data.__test__ = False


@pytest.mark.django_db
def test_tc05_status_through_the_form_after_a_unit_correction_writes_no_revision(
    client, keeper, antibody_test, mmol
):
    client.force_login(keeper)
    url = reverse("catalog:test-edit", args=[antibody_test.pk])
    in_force = antibody_test.current_revision_id
    services.update_unit(
        actor=keeper, unit_id=mmol.pk, expected_revision=mmol.revision, reason="Review",
        symbol="mmol/l",
    )  # fmt: skip
    retire = test_form_data(antibody_test, is_active=None)
    retire.pop("is_active", None)
    assert client.post(url, retire).status_code == 302
    antibody_test.refresh_from_db()
    assert not antibody_test.is_active and antibody_test.current_revision_id == in_force
    assert client.post(url, test_form_data(antibody_test, is_active="on")).status_code == 302
    antibody_test.refresh_from_db()
    assert antibody_test.is_active and antibody_test.current_revision_id == in_force
    frozen = antibody_test.current_revision.content["components"][0]["unit"]["symbol"]
    assert frozen == "mmol/L"
    events = AuditEvent.objects.filter(action="test.updated", object_id=str(antibody_test.pk))
    numbers = {e.after["test_revision"] for e in events}
    assert numbers == {antibody_test.current_revision.number}
    # A detail with the status: the next revision, with the corrected symbol.
    assert client.post(url, test_form_data(antibody_test, turnaround="Same day")).status_code == 302
    antibody_test.refresh_from_db()
    assert antibody_test.current_revision.content["components"][0]["unit"]["symbol"] == "mmol/l"


@pytest.mark.django_db
def test_tc06_ids_and_one_shot_iterables_of_ids(
    keeper, antibody_test, serology, serum, whole_blood, dog, cat
):
    created = lab_tests.create_test(
        actor=keeper, code="IDS", name="By ids", section=serology.pk,
        species=map(lambda s: s.pk, [dog, cat]), specimen_types=(t.pk for t in [serum]),
    )  # fmt: skip
    assert set(created.species.all()) == {dog, cat} and list(created.specimen_types.all()) == [
        serum
    ]
    assert created.current_revision.content["test"]["specimen_types"][0]["id"] == serum.pk
    with pytest.raises(ValidationError, match="at least one specimen type"):
        change_test(keeper, antibody_test, specimen_types=iter([]))
    assert list(fresh(Test, antibody_test.pk).specimen_types.all()) == [serum]
    changed = change_test(keeper, antibody_test, species=iter([]), specimen_types={whole_blood.pk})
    assert list(changed.species.all()) == [] and list(changed.specimen_types.all()) == [whole_blood]
    assert changed.current_revision.content["test"]["species"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value",
    [Decimal("NaN"), Decimal("Infinity"), float("inf"), float("nan"), True, False, "1.5", " 2.5 ",
     2.0000000000000004, "abc", [], {}],
)  # fmt: skip
def test_tc07_odd_numbers_are_refused_for_orders_and_decimals_everywhere(
    keeper, antibody_test, pos_neg, value
):
    line = antibody_test.components.get(code="TITRE-IDX")
    value_row = pos_neg.values.get(code="NEG")
    calls = [
        lambda: change_component(keeper, line, decimals=value),
        lambda: change_component(keeper, line, order=value),
        lambda: lab_tests.add_component(
            actor=keeper, test_id=antibody_test.pk, code="NEW", name="New", kind="numeric",
            decimals=value,
        ),
        lambda: choice_lists.add_choice_value(
            actor=keeper, choice_list_id=pos_neg.pk, code="NEW", label="New", order=value
        ),
        lambda: choice_lists.update_choice_value(
            actor=keeper, choice_value_id=value_row.pk, expected_revision=value_row.revision,
            reason="x", order=value,
        ),
    ]  # fmt: skip
    for call in calls:
        with pytest.raises(ValidationError):
            call()
    line.refresh_from_db()
    value_row.refresh_from_db()
    assert (line.decimals, line.revision, value_row.order, value_row.revision) == (2, 1, 1, 1)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("value", "saved"), [(" 3 ", 3), ("4.000", 4), (Decimal("-0"), 0), ("1E+1", 10)]
)
def test_tc07_whole_values_written_otherwise_are_taken_exactly(keeper, pos_neg, value, saved):
    added = choice_lists.add_choice_value(
        actor=keeper, choice_list_id=pos_neg.pk, code="NEW", label="New", order=value
    )
    added.refresh_from_db()
    assert added.order == saved


@pytest.mark.django_db
@pytest.mark.parametrize("value", [-1, 2**40])
def test_tc07_out_of_range_orders_are_refused_not_stored(keeper, antibody_test, pos_neg, value):
    with pytest.raises(ValidationError):
        choice_lists.add_choice_value(
            actor=keeper, choice_list_id=pos_neg.pk, code="NEW", label="New", order=value
        )
    with pytest.raises(ValidationError):
        lab_tests.add_component(
            actor=keeper, test_id=antibody_test.pk, code="NEW", name="New", kind="text", order=value
        )


@pytest.mark.django_db
def test_tc07_the_component_form_refuses_a_fraction_and_keeps_the_line(
    client, keeper, antibody_test
):
    client.force_login(keeper)
    line = antibody_test.components.get(code="TITRE-IDX")
    url = reverse("catalog:component-edit", args=[antibody_test.pk, line.pk])
    form = client.get(url).context["form"]
    data = {k: v for k, v in form.initial.items() if k in form.fields and v is not None}
    data = {k: getattr(v, "pk", v) for k, v in data.items()}
    data |= {"decimals": "1.5", "reason": "Review", "is_active": "on"}
    response = client.post(url, data)
    assert response.status_code == 200 and response.context["form"].errors.get("decimals")
    line.refresh_from_db()
    assert (line.decimals, line.revision) == (2, 1)


def kept_draft(client, keeper, url, key, values):
    from hashlib import sha256

    from django.utils import timezone

    from accounts import kept
    from accounts.models import AccountSession, KeptDraft

    client.force_login(keeper)
    assert client.get(url).status_code == 200
    browser = client.cookies[kept.BROWSER_COOKIE].value
    ended = AccountSession.objects.create(
        user=keeper, ending=AccountSession.Ending.INACTIVITY, ended_at=timezone.now()
    )
    return KeptDraft.objects.create(
        user=keeper, session=ended, form=key, browser=sha256(browser.encode()).hexdigest(),
        values=values,
    )  # fmt: skip


def failing_after_the_take(monkeypatch):
    """The copy is taken (its row emptied), then the page fails while it is still being drawn."""
    from accounts import kept

    take = kept.take

    def take_then_fail(request, key):
        result = take(request, key)
        if result is not None:
            raise RuntimeError("the page failed after taking the copy")
        return result

    monkeypatch.setattr(kept, "take", take_then_fail)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("route", "key", "field"),
    [
        ("catalog:test-create", "test-new", "name"),
        ("catalog:choice-list-create", "choice-list-new", "name"),
    ],
)
def test_tc10_a_failure_right_after_the_take_gives_the_copy_back(
    client, keeper, monkeypatch, route, key, field
):
    url = reverse(route)
    draft = kept_draft(client, keeper, url, key, {field: "Unfinished example"})
    with monkeypatch.context() as patch:
        failing_after_the_take(patch)
        with pytest.raises(RuntimeError):
            client.get(url)
    draft.refresh_from_db()
    assert draft.values == {field: "Unfinished example"}
    assert "Unfinished example" in client.get(url).content.decode()


# The frame's follow-up (test_followup_main_create_forms_give_the_copy_back_after_a_failed_render:
# the species, client and section create forms on main) is left out of this branch, as the
# coordinator ruled: it is the frame's, not this item's.


@pytest.mark.django_db(transaction=True)
def test_tc12_a_value_added_while_its_list_is_retired_waits_and_is_refused(keeper, pos_neg):
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            choice_lists.update_choice_list(
                actor=keeper, choice_list_id=pos_neg.pk, expected_revision=pos_neg.revision,
                reason="Review", is_active=False,
            )  # fmt: skip
            pending = pool.submit(
                worker,
                lambda: choice_lists.add_choice_value(
                    actor=keeper, choice_list_id=pos_neg.pk, code="LATE", label="Late"
                ),
            )
            wait_for_row_waiter(pending)
        with pytest.raises(ValidationError, match="retired"):
            pending.result(timeout=WAIT)
    assert not ChoiceValue.objects.filter(code="LATE").exists()


@pytest.mark.django_db(transaction=True)
def test_tc12_an_addition_waits_for_a_value_change_and_a_freeze_and_appends(
    keeper, antibody_test, pos_neg
):
    """The addition's FOR UPDATE on the list waits for a value change (FOR SHARE) and for a
    component save whose freeze holds the list (FOR SHARE); it then takes the next order."""
    last = pos_neg.values.order_by("-order").first().order
    value = pos_neg.values.get(code="NEG")
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            choice_lists.update_choice_value(
                actor=keeper, choice_value_id=value.pk, expected_revision=value.revision,
                reason="Review", order=last + 5,
            )  # fmt: skip
            change_component(keeper, antibody_test.components.get(code="RESULT"), name="Reading")
            pending = pool.submit(
                worker,
                lambda: choice_lists.add_choice_value(
                    actor=keeper, choice_list_id=pos_neg.pk, code="NEXT", label="Next"
                ),
            )
            wait_for_row_waiter(pending)
        added = pending.result(timeout=WAIT)
    assert added.order == last + 6


# 4. Migrations: ids, every way down, the state a refusal leaves, the writer race -----------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "table", ["catalog_test", "catalog_component", "catalog_choicelist", "catalog_choicevalue"]
)
def test_ids_are_fixed_by_merge_upsert_and_default_too(table, antibody_test):
    for sql in (
        f"UPDATE {table} SET id = DEFAULT",
        f"MERGE INTO {table} t USING (SELECT id FROM {table}) s ON t.id = s.id "
        "WHEN MATCHED THEN UPDATE SET id = s.id + 1000",
        f"INSERT INTO {table} SELECT * FROM {table} ON CONFLICT (id) DO UPDATE SET id = 999999",
    ):
        with pytest.raises(IntegrityError, match="id of a"), transaction.atomic():
            connection.cursor().execute(sql)
    with pytest.raises(IntegrityError, match="never changes"), transaction.atomic():
        connection.cursor().execute("UPDATE catalog_testrevision SET id = id + 1000")


DOWN = [
    ("catalog", "0003_test_catalog"),
    ("catalog", "0002_database_rules"),
    ("catalog", "0001_initial"),
    ("catalog", None),
    ("animals", "0001_initial"),
]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("target", DOWN, ids=lambda t: f"{t[0]}-{t[1]}")
def test_every_way_down_with_one_list_reaches_0004s_guard_first_and_changes_nothing(keeper, target):
    try:
        # The test catalog's own migrations: every one of these ways down first unapplies the
        # reference intervals' 0006 and 0005 (empty here, so they unapply, and their trigger on
        # catalog_component goes); take them down first so the plan and the state compared are
        # this item's. migrate() below applies them again. Orders also depend on catalog 0004.
        # Rule 26: the results app's migrations (empty here) depend on the test catalog and the
        # intervals, so they go down first too.
        migrate(
            [
                ("results", None),
                ("accessions", "0004_specimen_database_rules"),
                ("catalog", "0004_test_catalog_rules"),
            ]
        )
        executor = MigrationExecutor(connection)
        plan = [(m.app_label, m.name) for m, _ in executor.migration_plan([target])]
        assert plan[0] == ("catalog", "0004_test_catalog_rules"), plan
        choice_lists.create_choice_list(actor=keeper, code="ONLY", name="Only list")
        before = (applied(), triggers(), tables())
        with pytest.raises(DatabaseError, match=REFUSED_0004):
            migrate([target])
        assert (applied(), triggers(), tables()) == before
        with pytest.raises(IntegrityError), transaction.atomic():
            ChoiceList.objects.filter(code="ONLY").update(code="OTHER")
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "object_type",
    ["catalog.test", "catalog.component", "catalog.choicelist", "catalog.choicevalue"],
)
def test_history_of_only_one_kind_refuses_every_way_down(keeper, object_type):
    AuditEvent.objects.create(
        actor=keeper, action="x", object_type=object_type, object_id="1", reason="review"
    )
    try:
        for target in (("catalog", "0003_test_catalog"), ("catalog", "0002_database_rules")):
            with pytest.raises(DatabaseError, match=REFUSED_0004):
                migrate([target])
            assert "0004_test_catalog_rules" in applied() and tables() == set(TEST_CATALOG_TABLES)
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_an_empty_round_trip_to_0003_restores_every_trigger(serology):
    """0004 reuses 0002's catalog_identity_is_fixed and catalog_record_is_kept: unapplying 0004
    drops its own triggers and functions only, and the sections item's rules stay in force."""
    base = ["catalog_section", "catalog_specimentype", "catalog_unit"]
    before, base_before = triggers(), triggers(base)
    try:
        migrate([("catalog", "0003_test_catalog")])
        assert triggers() == [] and tables() == set(TEST_CATALOG_TABLES)
        assert triggers(base) == base_before and len(base_before) == 6
        with pytest.raises(IntegrityError, match="id of a section"), transaction.atomic():
            connection.cursor().execute("UPDATE catalog_section SET id = id + 1000")
        migrate()
        assert triggers() == before
    finally:
        migrate()


@pytest.mark.django_db(transaction=True)
def test_question_a_writer_queued_behind_0004s_guard_stops_the_way_down_at_0003(
    keeper, monkeypatch
):
    """Recorded behaviour of `migrate catalog 0002` on an empty test catalog while a supervisor
    adds a choice list: 0004's guard counts nothing and holds the tables; the addition queues
    behind it; 0004 drops its triggers and commits; the queued addition then writes and commits,
    with no rule in force; 0003's guard counts it and refuses. The database is left at 0003 with
    a committed list and none of 0004's rules (its code can change, it can be deleted) until
    `migrate` runs again. Each guard does what it says; the way down as a whole is two
    transactions."""
    drop_0004 = importlib.import_module("catalog.migrations.0004_test_catalog_rules").DROP
    original = RunSQL.database_backwards
    guard_passed, writer_queued = threading.Event(), threading.Event()
    pids = {}

    def paused(self, app_label, schema_editor, from_state, to_state):
        if self.reverse_sql == drop_0004:
            guard_passed.set()
            assert writer_queued.wait(WAIT)
        return original(self, app_label, schema_editor, from_state, to_state)

    monkeypatch.setattr(RunSQL, "database_backwards", paused)

    def down():
        try:
            migrate([("catalog", "0002_database_rules")])
        except DatabaseError as error:
            return error
        finally:
            connections.close_all()

    def write():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids["writer"] = cursor.fetchone()[0]
            return choice_lists.create_choice_list(actor=keeper, code="RACE", name="Race list")
        finally:
            connections.close_all()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            reverse = pool.submit(down)
            assert guard_passed.wait(REACH)
            writer = pool.submit(write)
            deadline = time.monotonic() + WAIT
            waiting = False
            while time.monotonic() < deadline and not waiting:
                if "writer" in pids:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_stat_clear_snapshot()")
                        cursor.execute(
                            "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s",
                            [pids["writer"]],
                        )
                        row = cursor.fetchone()
                    waiting = bool(row and row[0] == "Lock")
                time.sleep(0.02)
            writer_queued.set()
            assert waiting, "the addition did not queue behind 0004's guard"
            writer.result(WAIT)
            outcome = reverse.result(WAIT)
        monkeypatch.setattr(RunSQL, "database_backwards", original)
        assert outcome is not None and REFUSED_0003 in str(outcome)
        assert "0003_test_catalog" in applied() and "0004_test_catalog_rules" not in applied()
        assert triggers() == []
        assert ChoiceList.objects.filter(code="RACE").exists()
        with connection.cursor() as cursor:
            cursor.execute("UPDATE catalog_choicelist SET code = 'CHANGED' WHERE code = 'RACE'")
            assert cursor.rowcount == 1
        migrate()
        assert len(triggers()) > 0
        with pytest.raises(IntegrityError), transaction.atomic():
            ChoiceList.objects.filter(code="CHANGED").update(code="AGAIN")
    finally:
        monkeypatch.setattr(RunSQL, "database_backwards", original)
        migrate()


# 5. The sections item's race test as the author changed it ---------------------------------------


@pytest.mark.django_db
def test_finding_the_sections_race_tests_final_check_notices_a_missing_0002_trigger():
    """catalog/tests/test_unapply_race.py ends with `applied()[:2] == [...] and
    len(triggers()) >= 6`, where triggers() still counts every catalog table's triggers (19 with
    the test catalog's). Intended (a neutral scoping, as in test_review_round2.py and
    test_review_upgrade.py): the check still notices when one of 0002's six triggers is not
    restored. Here one is dropped (in this test's transaction, rolled back after it)."""
    from . import test_unapply_race as race

    with connection.cursor() as cursor:
        cursor.execute("DROP TRIGGER catalog_unit_is_kept ON catalog_unit")
    final_check = race.applied()[:2] == ["0001_initial", "0002_database_rules"] and (
        len(race.triggers()) >= 6
    )
    assert not final_check, (
        f"passes with 0002's triggers incomplete: {len(race.triggers())} counted"
    )


@pytest.mark.django_db
def test_question_raw_sql_may_skip_revision_numbers(keeper, antibody_test):
    """Recorded behaviour: the database requires the pointer to be the newest revision, not the
    numbers to run without a gap; a write that skips the services can leave one. The services
    number under the test's lock (the stress test above finds no gap)."""
    n = antibody_test.current_revision.number
    t = antibody_test.pk
    at_commit(lambda: point(t, insert_revision(t, n + 5, keeper.pk)))
    numbers = list(antibody_test.revisions.order_by("number").values_list("number", flat=True))
    assert numbers == [*range(1, n + 1), n + 5] and points_at_newest() == []


@pytest.mark.django_db(transaction=True)
def test_a_test_edit_a_line_edit_and_a_section_rename_at_once_all_complete(
    make_user, antibody_test, serology, monkeypatch
):
    """The catalog's lock order (catalog.lab_tests, docs/architecture.md). Three ordinary
    single-record changes, each as its page makes it, in the interleaving that closed a cycle
    before the order was set: B, a component edit of the test, holds the test FOR UPDATE and is
    paused just before it holds the section (step 5); A, an edit of the same test, waits for the
    test, holding nothing of step 5 yet, since no change takes a reference record before its
    test; C, a rename of the section, finds nothing holding the section and completes at once. B
    then holds the section and freezes the rename, and A follows: all three complete, one after
    the other."""
    import catalog.revisions as revisions
    from catalog.models import Section

    a_actor, b_actor, c_actor = (make_user(f"{n}-keeper", "supervisor") for n in "abc")
    b_at_section, go_b = threading.Event(), threading.Event()
    held = revisions._held
    pids = {}

    def paused(model, ids):
        if model is Section and threading.current_thread().name.startswith("B"):
            b_at_section.set()
            assert go_b.wait(WAIT)
        return held(model, ids)

    monkeypatch.setattr(revisions, "_held", paused)

    def as_thread(name, function):
        def run():
            threading.current_thread().name = name
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                pids[name] = cursor.fetchone()[0]
            return worker(function)

        return run

    def waiting(name):
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            if name in pids:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_stat_clear_snapshot()")
                    cursor.execute(
                        "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pids[name]]
                    )
                    row = cursor.fetchone()
                if row and row[0] == "Lock":
                    return True
            time.sleep(0.02)
        return False

    line = antibody_test.components.get(code="NOTE")
    outcomes = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        b = pool.submit(as_thread("B", lambda: change_component(b_actor, line, name="Line edit")))
        assert b_at_section.wait(WAIT)
        a = pool.submit(
            as_thread(
                "A",
                lambda: change_test(
                    a_actor, antibody_test, section=serology, turnaround="Test edit"
                ),
            )
        )
        assert waiting("A"), "A did not wait for the test"
        c = pool.submit(
            as_thread(
                "C",
                lambda: services.update_section(
                    actor=c_actor, section_id=serology.pk, expected_revision=serology.revision,
                    reason="Rename", name="Serology renamed",
                ),
            )
        )  # fmt: skip
        # Under the catalog's lock order (R2-F1) A no longer holds the section before the test,
        # so C has no share to wait for: it renames the section at once, and B's freeze then
        # reads the rename. The outcome asserted below is unchanged: all three complete.
        assert c.result(timeout=WAIT) is not None
        go_b.set()
        for name, future in (("B", b), ("A", a), ("C", c)):
            try:
                future.result(timeout=WAIT)
                outcomes[name] = "saved"
            except DatabaseError as error:
                outcomes[name] = type(error.__cause__).__name__
    assert outcomes == {"B": "saved", "A": "saved", "C": "saved"}
