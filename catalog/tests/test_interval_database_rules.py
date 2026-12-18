"""The database rules of reference intervals (migration 0006), tried past the services: raw SQL,
queryset.update and plain saves. Also two conflicting intervals saved at the same time, and the
reverse of the migration that creates the table. Synthetic data only."""

import datetime
import importlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from queue import Queue

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.models import Q

from animals.models import Breed, Species, TaxonomicGroup
from catalog.interval_models import ReferenceInterval
from catalog.intervals import UNCLAIMED, create_interval, update_interval
from catalog.lab_tests import add_component, create_test
from catalog.models import Component, ResultKind, Section, SpecimenType, Unit
from core.blank_text import NOT_BLANK_PATTERN, WHITESPACE
from core.models import AuditEvent

DAY = datetime.date(2026, 1, 1)


@pytest.fixture
def setting(make_user):
    """A keeper, dogs and cats, a CBC with a numeric and a text component."""
    keeper = make_user("rules-keeper", "supervisor")
    dog = Species.objects.create(code="DOG", common_name="Dog", group=TaxonomicGroup.CANINE)
    cat = Species.objects.create(code="CAT", common_name="Cat", group=TaxonomicGroup.FELINE)
    unit = Unit.objects.create(code="K-UL", symbol="×10³/µL")
    test = create_test(
        actor=keeper,
        code="CBC",
        name="Complete blood count",
        section=Section.objects.create(code="CLINPATH", name="Clinical pathology"),
        species=[dog, cat],
        specimen_types=[
            SpecimenType.objects.create(code="WB", name="Whole blood", coolant="ambient")
        ],
    )
    wbc = add_component(
        actor=keeper,
        test_id=test.pk,
        code="WBC",
        name="White blood cells",
        kind=ResultKind.NUMERIC,
        unit=unit,
        decimals=2,
    )
    film = add_component(
        actor=keeper, test_id=test.pk, code="FILM", name="Film", kind=ResultKind.TEXT
    )
    return {"keeper": keeper, "dog": dog, "cat": cat, "unit": unit, "wbc": wbc, "film": film}


def interval(setting, **details):
    details.setdefault("low", "0.50")
    details.setdefault("high", "16.9")
    details.setdefault("source", "Synthetic study")
    return create_interval(
        unit_shown=UNCLAIMED,
        actor=setting["keeper"],
        component=setting["wbc"],
        species=setting["dog"],
        valid_from=DAY,
        **details,
    )


def db_today():
    """The UTC date as the database reads it, which its rules about ends read (migration 0006):
    no session's time zone moves it."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT (now() AT TIME ZONE 'UTC')::date")
        return cursor.fetchone()[0]


def raw(sql, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)


def raw_insert(setting, **columns):
    """Insert a row with SQL, past every service check."""
    row = {
        "component_id": setting["wbc"].pk,
        "species_id": setting["dog"].pk,
        "sex": "",
        "age_from_unit": "",
        "age_under_unit": "",
        "low": "1",
        "high": "2",
        "unit_id": setting["unit"].pk,
        "source": "Raw",
        "valid_from": DAY,
        "is_demo": False,
        "revision": 1,
        "created_by_id": setting["keeper"].pk,
        **columns,
    }
    names = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    raw(
        f"INSERT INTO catalog_referenceinterval ({names}, created_at) VALUES ({marks}, now())",
        list(row.values()),
    )


pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("id", 999999),
        ("low", "0.5"),  # the same number, typed differently
        ("high", "17"),
        ("sex", "male"),
        ("age_from_days", "1"),
        ("valid_from", "2025-01-01"),
        ("is_demo", True),
        ("unit_id", None),
        ("created_by_id", None),
    ],
)
def test_what_an_interval_is_never_changes(setting, column, value):
    kept = interval(setting)
    with pytest.raises(IntegrityError, match="never change|id of a reference interval"):
        raw(f"UPDATE catalog_referenceinterval SET {column} = %s WHERE id = %s", [value, kept.pk])


def test_the_source_and_end_can_change_and_the_end_is_never_removed(setting):
    kept = interval(setting)
    ReferenceInterval.objects.filter(pk=kept.pk).update(source="Corrected", valid_to=db_today())
    with pytest.raises(IntegrityError, match="never removed"):
        ReferenceInterval.objects.filter(pk=kept.pk).update(valid_to=None)


def test_an_interval_is_never_deleted(setting):
    kept = interval(setting)
    with pytest.raises(IntegrityError, match="never deleted"):
        raw("DELETE FROM catalog_referenceinterval WHERE id = %s", [kept.pk])
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        ReferenceInterval.objects.all().delete()


def test_an_equal_match_inserted_with_sql_is_refused(setting):
    interval(setting)
    with pytest.raises(IntegrityError, match="same specificity"):
        raw_insert(setting)
    raw_insert(setting, sex="male")  # more specific: kept
    raw_insert(setting, species_id=setting["cat"].pk)


def test_moving_an_end_into_an_equal_match_with_sql_is_refused(setting):
    end = db_today() + datetime.timedelta(days=10)
    first = interval(setting, valid_to=end)
    raw_insert(setting, valid_from=end)
    with pytest.raises(IntegrityError, match="same specificity"):
        ReferenceInterval.objects.filter(pk=first.pk).update(
            valid_to=end + datetime.timedelta(days=30)
        )


@pytest.mark.parametrize(
    ("columns", "message"),
    [
        ({"unit_id": None}, "component's unit"),
        ({"low": "1.1234567"}, "refinterval_low_digits"),
        ({"high": "1000000000000"}, "refinterval_high_digits"),
        ({"low": "3", "high": "2"}, "refinterval_low_not_above_high"),
        ({"low": None, "high": None}, "refinterval_has_limit"),
        ({"source": ""}, "refinterval_source_given"),
        ({"sex": "unknown"}, "refinterval_sex"),
        ({"age_from_days": "5", "age_from_unit": ""}, "refinterval_age_from"),
        ({"valid_to": "2025-12-31"}, "refinterval_dates"),
    ],
)
def test_rows_inserted_with_sql_are_checked(setting, columns, message):
    with pytest.raises(IntegrityError, match=message):
        raw_insert(setting, **columns)


def test_interval_source_rule_in_model_and_migration():
    state = MigrationLoader(None).project_state(("catalog", "0005_reference_intervals"))
    migrated = state.models["catalog", "referenceinterval"].options["constraints"]
    for constraints in (ReferenceInterval._meta.constraints, migrated):
        rule = next(c for c in constraints if c.name == "refinterval_source_given")
        assert rule.condition == Q(source__regex=NOT_BLANK_PATTERN)


def test_interval_rules_are_free_of_server_whitespace_classes():
    catalog = Path(__file__).resolve().parents[1]
    paths = [
        catalog / "interval_models.py",
        *sorted((catalog / "migrations").glob("*interval*.py")),
    ]
    locale_classes = re.compile(r"\\\\[sS]|\\[sS]\b|\[\[:space:\]\]|\b(?:b|l|r)?trim\s*\(", re.I)
    for path in paths:
        assert not locale_classes.search(path.read_text()), path.name


@pytest.mark.parametrize(
    "source",
    [" ", "\u00a0", "\u2003", "\u3000\t", WHITESPACE],
    ids=["space", "no-break-space", "em-space", "ideographic-and-tab", "every-space"],
)
def test_sql_refuses_whitespace_only_interval_source(setting, source):
    with pytest.raises(IntegrityError, match="refinterval_source_given"):
        raw_insert(setting, source=source)
    assert not ReferenceInterval.objects.exists()


def test_interval_source_with_text_is_kept_as_inserted_by_sql(setting):
    source = "\u00a0Synthetic study\u2003"
    raw_insert(setting, source=source)
    assert ReferenceInterval.objects.get().source == source


def test_creating_and_correcting_an_interval_require_text_in_its_source(setting):
    with pytest.raises(ValidationError) as refused:
        interval(setting, source=WHITESPACE)
    assert refused.value.error_dict["source"][0].code == "blank"
    kept = interval(setting, source="\u2003Synthetic study\u00a0")
    with pytest.raises(ValidationError) as refused:
        update_interval(
            actor=setting["keeper"],
            interval_id=kept.pk,
            expected_revision=kept.revision,
            reason="Correct the citation",
            source=WHITESPACE,
        )
    assert refused.value.error_dict["source"][0].code == "blank"
    kept.refresh_from_db()
    assert kept.source == "Synthetic study"


def test_only_numeric_components_and_breeds_of_the_species(setting):
    with pytest.raises(IntegrityError, match="numeric components only"):
        raw_insert(setting, component_id=setting["film"].pk, unit_id=None)
    persian = Breed.objects.create(species=setting["cat"], name="Persian")
    with pytest.raises(IntegrityError, match="breed of its species"):
        raw_insert(setting, breed_id=persian.pk)


def test_a_components_unit_does_not_change_while_an_interval_has_no_end(setting):
    kept = interval(setting)
    other = Unit.objects.create(code="G-L", symbol="×10⁹/L")
    with pytest.raises(IntegrityError, match="has not ended"):
        raw(
            "UPDATE catalog_component SET unit_id = %s WHERE id = %s", [other.pk, kept.component_id]
        )
    # Ended on the database's yesterday: reached in every zone, so the unit may change.
    ReferenceInterval.objects.filter(pk=kept.pk).update(
        valid_to=db_today() - datetime.timedelta(days=1)
    )
    Component.objects.filter(pk=kept.component_id).update(unit=other)


# Two supervisors at once


def other_thread(pool, function):
    def run():
        try:
            return function()
        finally:
            connections.close_all()

    return pool.submit(run)


def blocked(future, seconds=0.6):
    time.sleep(seconds)
    return not future.done()


@pytest.mark.django_db(transaction=True)
def test_two_equal_intervals_saved_at_once_one_waits_and_is_refused(setting):
    held, release = threading.Event(), threading.Event()

    def first():
        with transaction.atomic():
            interval(setting, low="5.5")
            held.set()
            assert release.wait(15)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = other_thread(pool, first)
        assert held.wait(15)
        two = other_thread(pool, lambda: interval(setting, low="6.0"))
        assert blocked(two)  # waits for the component the first holds
        release.set()
        one.result(15)
        with pytest.raises(ValidationError, match="Another interval already applies"):
            two.result(15)
    assert list(ReferenceInterval.objects.values_list("low", flat=True)) == [Decimal("5.5")]


@pytest.mark.django_db(transaction=True)
def test_many_supervisors_racing_keep_one(setting, make_user):
    keepers = [make_user(f"racer-{n}", "supervisor") for n in range(6)]
    start = threading.Barrier(len(keepers))

    def save(keeper):
        start.wait(15)
        try:
            create_interval(
                unit_shown=UNCLAIMED,
                actor=keeper,
                component=setting["wbc"],
                species=setting["dog"],
                low="1",
                source="Race",
                valid_from=DAY,
            )
            return "saved"
        except ValidationError:
            return "refused"

    with ThreadPoolExecutor(max_workers=len(keepers)) as pool:
        outcomes = [
            future.result(30)
            for future in [other_thread(pool, lambda k=k: save(k)) for k in keepers]
        ]
    assert sorted(outcomes) == ["refused"] * 5 + ["saved"]
    assert ReferenceInterval.objects.count() == 1
    assert AuditEvent.objects.filter(action="referenceinterval.created").count() == 1


@pytest.mark.django_db(transaction=True)
def test_sql_inserts_racing_past_the_service_keep_one(setting):
    start = threading.Barrier(4)

    def insert():
        start.wait(15)
        try:
            raw_insert(setting)
            return "saved"
        except IntegrityError:
            return "refused"

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = [future.result(30) for future in [other_thread(pool, insert) for _ in range(4)]]
    assert sorted(outcomes) == ["refused"] * 3 + ["saved"]


# Unapplying the migrations


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


# Restored to the catalog's latest migration: the method register's (0021, 0022), empty here,
# unapply before these and apply again after.
APPLIED = [("catalog", "0022_method_register_rules")]
BEFORE = [("catalog", "0004_test_catalog_rules")]
RULES = {
    "catalog_component_interval_unit",
    "catalog_referenceinterval_check",
    "catalog_referenceinterval_is_fixed",
    "catalog_referenceinterval_is_kept",
}


def rules():
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname = ANY(%s)",
            [sorted(RULES)],
        )
        return {row[0] for row in cursor.fetchall()}


@pytest.mark.django_db(transaction=True)
def test_unapplying_refuses_while_intervals_or_their_history_exist(setting):
    kept = interval(setting)
    try:
        # 0006 refuses first, so a refused unapply never leaves the table without its rules.
        with pytest.raises(DatabaseError, match="0006_reference_interval_rules cannot be"):
            migrate(BEFORE)
        assert ReferenceInterval.objects.filter(pk=kept.pk).exists()
        assert rules() == RULES
    finally:
        migrate(APPLIED)
    # The history alone is enough: TRUNCATE (as reset_demo does) leaves the audit events.
    raw("TRUNCATE catalog_referenceinterval")
    try:
        with pytest.raises(DatabaseError, match="cannot be unapplied"):
            migrate(BEFORE)
        assert rules() == RULES
    finally:
        migrate(APPLIED)


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_unapplies_and_applies_again():
    try:
        migrate(BEFORE)
        assert "catalog_referenceinterval" not in connection.introspection.table_names()
        assert not rules()
    finally:
        migrate(APPLIED)
    assert "catalog_referenceinterval" in connection.introspection.table_names()
    assert rules() == RULES


def guard(name):
    """The reverse guard of catalog migration `name`, as its SQL."""
    return importlib.import_module(f"catalog.migrations.{name}").REFUSE_WHILE_KEPT


def run_guard(name):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(guard(name))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "reverse",
    ["unapply", "0005_reference_intervals", "0006_reference_interval_rules"],
)
def test_an_unapply_waits_for_an_open_writer_and_is_then_refused(setting, reverse):
    """Each guard locks the tables it checks before counting: an interval added in a transaction
    open when the unapply starts is seen once it commits, and nothing is dropped. Run through
    migrate (0006's guard refuses first) and each guard on its own."""
    session = Queue()

    def unapply():
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '90s'")
            cursor.execute("SELECT pg_backend_pid()")
            session.put(cursor.fetchone()[0])
        if reverse == "unapply":
            migrate(BEFORE)
        else:
            run_guard(reverse)

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic(), connection.cursor() as cursor:
                interval(setting)
                reversing = other_thread(pool, unapply)
                pid = session.get(timeout=15)
                # Later migrations can take time to reverse. Require evidence that this
                # writer is actually blocking that session before committing the interval.
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                    if cursor.fetchone()[0]:
                        break
                    if reversing.done():
                        reversing.result()  # Surface the database error if it failed early.
                        pytest.fail("The reverse finished before the writer committed")
                    time.sleep(0.05)
                else:
                    pytest.fail("The reverse did not reach the writer's lock within 90 seconds")
            with pytest.raises(DatabaseError, match="cannot be unapplied"):
                reversing.result(30)
        assert ReferenceInterval.objects.count() == 1
        assert "catalog_referenceinterval" in connection.introspection.table_names()
        assert rules() == RULES
    finally:
        migrate(APPLIED)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("name", ["0005_reference_intervals", "0006_reference_interval_rules"])
def test_each_guard_passes_an_empty_database(name):
    run_guard(name)
