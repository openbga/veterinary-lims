"""The demonstration seed of the method register (catalog.demo_methods): invented methods marked as
demonstration values, each added alone in its own savepoint through the services, nothing configured
changed, nothing dated in the future at any hour in any zone, and run only when the register is
empty. Synthetic data only."""

import datetime
from io import StringIO
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection, transaction
from django.utils import timezone

from accounts.models import User
from accounts.setup import setup_lab
from catalog import demo_methods
from catalog.demo_methods import DEMO_METHODS, seed_methods
from catalog.intervals import today
from catalog.lab_tests import create_test
from catalog.method_models import Method, MethodEvidence
from catalog.models import Test, TestRevision
from core import demo
from core.audit import record_event
from core.models import AuditEvent, Lab
from core.seeding import clock

from .method_helpers import add_evidence, approve, ask, record

pytestmark = pytest.mark.django_db(transaction=True)

METHOD_EVENTS = ("catalog.method", "catalog.methodevidence")
TOTAL = len(DEMO_METHODS)
STATUS = {  # test code -> status of each of its methods, oldest first
    "CBC": ["approved"],
    "CHEM": ["retired", "approved"],
    "BILE-ACIDS": ["approved"],
    "UA": ["approved"],
    "HW-AG": ["approved"],
    "HISTO-1": ["development"],
    "FEC-FLOT": ["approved"],
    "BVDV-PCR": ["approved"],
    "FEC-SMEAR": ["retired"],
}


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Synthetic-shared-fixture-4821")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "Synthetic-private-fixture-7713")
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


def seed():
    out = StringIO()
    call_command("seed_demo", verbosity=0, stdout=out)
    return out.getvalue()


@pytest.fixture
def seeded(demo_env):
    seed()


@pytest.fixture
def no_methods(demo_env, monkeypatch):
    """Seed the demonstration catalog without method examples for the method seed tests.
    The current order gate still applies. The historical seed runs in test_method_upgrade."""
    with monkeypatch.context() as earlier:
        earlier.setattr(demo_methods, "seed_methods", lambda ctx: None)
        seed()
    assert not Method.objects.exists()


def run_seed_methods():
    """The method seed as seed_demo runs it right after the catalog seed has created the
    demonstration's tests: the run's record of them (ctx.created["catalog_tests"]) names the
    demonstration's tests found here."""
    tests = Test.objects.filter(code__in={code for code, *_rest in DEMO_METHODS})
    ctx = SimpleNamespace(
        stdout=StringIO(), created={"catalog_tests": {test.code: test for test in tests}}
    )
    seed_methods(ctx)
    return ctx


def statuses():
    return {
        test.code: [method.status for method in test.methods.order_by("version")]
        for test in Test.objects.order_by("code")
        if test.methods.exists()
    }


# What the seed adds ------------------------------------------------------------------------------


EXAMPLES = {
    code: ["approved"]
    for code in (
        "DEMO-TITRE",
        "DEMO-CALC",
        "DEMO-FIND",
        "DEMO-CULT",
        "DEMO-AST",
        "DEMO-CASE",
        "DEMO-NARR",
    )
}
ALL_METHODS = TOTAL + len(EXAMPLES)


def test_the_demonstration_adds_its_methods_each_marked_and_attributed(seeded):
    assert Method.objects.count() == ALL_METHODS == 17
    assert statuses() == STATUS | EXAMPLES
    assert not Method.objects.filter(is_demo=False).exists()
    assert set(Method.objects.values_list("created_by__username", flat=True)) == {"demo_supervisor"}
    approved_ever = Method.objects.exclude(approved_by=None)
    assert approved_ever.count() == ALL_METHODS - 1  # all but HISTO-1, which is in development
    assert set(approved_ever.values_list("approved_by__username", flat=True)) == {
        "demo_pathologist"
    }
    assert set(MethodEvidence.objects.values_list("recorded_by__username", flat=True)) == {
        "demo_supervisor"
    }
    assert MethodEvidence.objects.count() == ALL_METHODS
    # CHEM's first method is retired by the approval of its second, by the same person and day.
    first, second = Method.objects.filter(test__code="CHEM").order_by("version")
    assert first.retired_by.username == "demo_pathologist"
    assert first.retired_reason.startswith("Replaced by method 2")
    assert (first.retired_on, first.retired_at) == (second.approved_on, second.approved_at)
    # The supervisor retired one method. Another is still in development.
    smear = Method.objects.get(test__code="FEC-SMEAR")
    assert smear.retired_by.username == "demo_supervisor" and smear.approved_by is not None
    assert Method.objects.get(test__code="HISTO-1").status == "development"
    # Everything the seed wrote says it is invented.
    for method in Method.objects.all():
        assert method.summary.startswith("Demonstration value")
    for evidence in MethodEvidence.objects.all():
        assert evidence.statement.startswith("Demonstration value")
        assert evidence.title.startswith("Demonstration ") and "DEMO-RPT" in evidence.report_ref
    events = AuditEvent.objects.filter(object_type="catalog.method")
    assert events.count() >= ALL_METHODS and all(event.after["is_demo"] for event in events)
    assert {
        event.actor.username for event in AuditEvent.objects.filter(object_type__in=METHOD_EVENTS)
    } == {"demo_supervisor", "demo_pathologist"}


def test_the_demonstration_shows_each_kind_of_answer_to_the_ordering_question(seeded):
    answers = {test.code: ask(test) for test in Test.objects.all()}
    assert set(answers) == set(STATUS | EXAMPLES)
    for code in set(STATUS | EXAMPLES) - {"HISTO-1", "FEC-SMEAR"}:
        assert answers[code].allowed, code
        assert answers[code].method.status == "approved" and answers[code].method.is_demo
    assert answers["CHEM"].method.version == 2
    assert "in development" in answers["HISTO-1"].reason
    assert "retired" in answers["FEC-SMEAR"].reason
    for code, answer in answers.items():
        if answer.allowed:  # the revision an order is made against names the method
            revision = Test.objects.get(code=code).current_revision
            assert revision.method_id == answer.method.pk


def test_demonstration_orders_name_an_approved_method_including_panels_and_overrides(seeded):
    from accessions.order_models import OrderedTest

    orders = OrderedTest.objects.select_related("test_revision__method")
    assert set(EXAMPLES) <= set(orders.values_list("test__code", flat=True))
    assert orders.filter(panel_revision__isnull=False).exists()
    assert orders.filter(outside_rule=True).exists()
    for order in orders:
        method = order.test_revision.method
        assert method.is_approved and method.is_demo and method.test_id == order.test_id
        evidence = method.evidence.get()
        assert evidence.completed_on < method.approved_on
        assert method.created_at <= evidence.recorded_at <= method.approved_at <= order.ordered_at
        assert order.test_revision.created_at <= order.ordered_at


def test_the_monthly_examples_follow_the_method_and_its_audited_approval(seeded):
    from accessions.order_models import OrderedTest
    from indicators.seed import REFERENCES

    orders = OrderedTest.objects.filter(accession__client_reference__in=REFERENCES)
    assert orders.count() == 2
    method = Method.objects.get(test__code="BVDV-PCR")
    events = AuditEvent.objects.filter(object_type="catalog.method", object_id=str(method.pk))
    evidence = method.evidence.get()
    for order in orders:
        assert order.test_revision.method == method
        assert events.get(action="method.recorded").occurred_at == method.created_at
        assert events.get(action="method.approved").occurred_at == method.approved_at
        assert (
            AuditEvent.objects.get(
                object_type="catalog.methodevidence",
                object_id=str(evidence.pk),
                action="methodevidence.recorded",
            ).occurred_at
            == evidence.recorded_at
        )
        assert method.created_at <= evidence.recorded_at <= method.approved_at < order.ordered_at
        assert not method.test.revisions.filter(created_at__gt=method.approved_at).exists()


@pytest.mark.parametrize(
    "case", ("ordinary", "unsealed", "existing_lab", "existing_test", "wrong_time")
)
def test_even_the_demo_codes_cannot_backdate_an_ordinary_or_existing_method(
    keeper, make_user, serology, serum, case
):
    approver = make_user("another-reader", "pathologist")

    def make_lab():
        lab = Lab.objects.create(pk=1, name="Synthetic Laboratory")
        if case != "unsealed":
            record_event(
                actor=keeper,
                action=demo.SEAL_ACTION,
                obj=lab,
                after={"seal": demo.seal_for(lab, keeper)},
            )
            assert demo.is_sealed(lab)

    def new_test():
        return create_test(
            actor=keeper, code="BVDV-PCR", name="Example", section=serology, specimen_types=[serum]
        )

    if case == "existing_lab":
        with transaction.atomic():
            make_lab()
    if case == "existing_test":
        test = new_test()
    with transaction.atomic(), connection.cursor() as cursor:
        if case != "existing_lab":
            make_lab()
        if case != "existing_test":
            test = new_test()
        cursor.execute("SELECT now() - interval '2880 hours'")
        when = cursor.fetchone()[0]
        if case == "wrong_time":
            when += datetime.timedelta(seconds=1)
        with clock(when, fixed=True):
            method = record(keeper, test, procedure_ref="DEMO-MOL-02", is_demo=case != "ordinary")
            add_evidence(keeper, method)
            with pytest.raises(ValidationError, match="approved on the day"):
                approve(approver, method)
    method.refresh_from_db()
    assert method.is_development and method.approved_at is None
    assert not AuditEvent.objects.filter(action="method.approved").exists()


def test_setup_lab_ships_no_methods():
    setup_lab(
        lab_name="Example Reference Laboratory",
        username="owner",
        email="owner@example.invalid",
        password="a-long-unique-passphrase-93",
    )
    assert not Method.objects.exists() and not MethodEvidence.objects.exists()
    assert not AuditEvent.objects.filter(object_type__in=METHOD_EVENTS).exists()


def test_a_second_seed_adds_nothing(seeded):
    events = AuditEvent.objects.count()
    revisions = TestRevision.objects.count()
    assert "Method register" not in seed()
    assert Method.objects.count() == ALL_METHODS and AuditEvent.objects.count() == events
    assert TestRevision.objects.count() == revisions


def test_the_seed_runs_only_when_the_register_is_empty(no_methods):
    own = record(User.objects.get(username="demo_supervisor"), Test.objects.get(code="UA"))
    events, revisions = AuditEvent.objects.count(), TestRevision.objects.count()
    ctx = run_seed_methods()
    assert list(Method.objects.values_list("pk", flat=True)) == [own.pk]
    assert not own.is_demo and "methods" not in ctx.created and not ctx.stdout.getvalue()
    assert AuditEvent.objects.count() == events and TestRevision.objects.count() == revisions


def test_a_deployment_without_the_demonstrations_tests_gets_no_methods(demo_env):
    ctx = run_seed_methods()  # an empty database: no tests, no accounts
    assert not Method.objects.exists() and not ctx.stdout.getvalue()


def test_reset_demo_brings_the_methods_back_as_seeded(seeded):
    from .method_helpers import retire

    before = list(Method.objects.order_by("pk").values_list("test__code", "version", "status"))
    method_events = AuditEvent.objects.filter(object_type="catalog.method").count()
    development = Method.objects.get(test__code="HISTO-1")
    retire(User.objects.get(username="demo_supervisor"), development, "A visitor's retirement")
    assert statuses()["HISTO-1"] == ["retired"]
    call_command("reset_demo", interactive=False, verbosity=0)
    assert (
        list(Method.objects.order_by("pk").values_list("test__code", "version", "status")) == before
    )
    assert Method.objects.order_by("pk").first().pk == 1  # the numbering starts again
    assert AuditEvent.objects.filter(object_type="catalog.method").count() == method_events
    assert not AuditEvent.objects.filter(reason="A visitor's retirement").exists()


# Each method stands or falls alone ---------------------------------------------------------


def test_without_the_approvers_role_the_rest_is_added_and_the_count_left_out_is_reported(
    no_methods,
):
    group = Group.objects.get(name="pathologist")
    User.objects.get(username="demo_pathologist").groups.remove(group)
    ctx = run_seed_methods()
    assert statuses() == {"HISTO-1": ["development"]}  # needs no approval
    assert not Method.objects.exclude(status="development").exists()
    assert f"{TOTAL - 1} of {TOTAL} demonstration methods left out" in ctx.stdout.getvalue()
    assert len(ctx.created["methods"]) == 1
    # What was refused left nothing behind: no evidence, no event, no revision for a method that
    # is not there.
    assert MethodEvidence.objects.count() == 1
    assert AuditEvent.objects.filter(object_type="catalog.method").count() == 1
    assert not TestRevision.objects.exclude(method=None).exists()


def test_without_the_recorders_role_nothing_is_added_and_all_are_reported(no_methods):
    User.objects.get(username="demo_supervisor").groups.clear()
    ctx = run_seed_methods()
    assert not Method.objects.exists() and not MethodEvidence.objects.exists()
    assert f"{TOTAL} of {TOTAL} demonstration methods left out" in ctx.stdout.getvalue()
    assert ctx.created["methods"] == []


def test_a_method_refused_part_way_leaves_nothing_and_the_others_stand(no_methods, monkeypatch):
    """CHEM's second method is refused when its evidence is recorded: it leaves no method, no
    evidence and no event (it had been recorded in its savepoint), the first stays approved, and
    every other method is added."""
    real = demo_methods.record_evidence

    def refused(**kwargs):
        if kwargs["report_ref"] == "DEMO-RPT-CHEM-2":
            raise ValidationError("The laboratory's records refuse this one.")
        return real(**kwargs)

    monkeypatch.setattr(demo_methods, "record_evidence", refused)
    ctx = run_seed_methods()
    assert statuses() == {**STATUS, "CHEM": ["approved"]}
    assert not Method.objects.filter(test__code="CHEM", version=2).exists()
    assert not AuditEvent.objects.filter(
        object_type="catalog.method", after__test=Test.objects.get(code="CHEM").pk, after__version=2
    ).exists()
    assert f"1 of {TOTAL} demonstration methods left out" in ctx.stdout.getvalue()
    assert len(ctx.created["methods"]) == TOTAL - 1


def test_a_method_retired_last_is_dropped_whole_when_its_retirement_is_refused(
    no_methods, monkeypatch
):
    smear = Test.objects.get(code="FEC-SMEAR")
    revisions = TestRevision.objects.filter(test=smear).count()

    def refused(**kwargs):
        raise ValidationError("The laboratory's records refuse this one.")

    monkeypatch.setattr(demo_methods, "retire_method", refused)
    ctx = run_seed_methods()
    # The method that was to be retired is not left approved either: it is dropped whole.
    assert not Method.objects.filter(test=smear).exists()
    assert TestRevision.objects.filter(test=smear).count() == revisions
    smear.refresh_from_db()
    assert smear.current_revision.method_id is None
    assert statuses() == {code: states for code, states in STATUS.items() if code != "FEC-SMEAR"}
    assert f"1 of {TOTAL} demonstration methods left out" in ctx.stdout.getvalue()


def test_a_retired_test_keeps_getting_its_method(no_methods):
    """A retired test keeps its methods (catalog.demo_methods), so retiring one of the
    demonstration's tests first leaves nothing out."""
    from catalog.lab_tests import update_test

    supervisor = User.objects.get(username="demo_supervisor")
    test = Test.objects.get(code="UA")
    update_test(
        actor=supervisor,
        test_id=test.pk,
        expected_revision=test.revision,
        reason="Synthetic retirement",
        is_active=False,
    )
    ctx = run_seed_methods()
    assert statuses() == STATUS and not ctx.stdout.getvalue()


# Nothing configured changes ---------------------------------------------------------------------

CONFIGURED = (
    "catalog_section",
    "catalog_unit",
    "catalog_specimentype",
    "catalog_choicelist",
    "catalog_choicevalue",
    "catalog_component",
    "catalog_referenceinterval",
    "catalog_test_species",
    "catalog_test_specimen_types",
    "animals_species",
    "animals_breed",
    "accounts_user",
)


def rows(table, without=()):
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT * FROM "{table}" ORDER BY 1')
        columns = [column.name for column in cursor.description]
        return [
            {key: value for key, value in zip(columns, row, strict=True) if key not in without}
            for row in cursor.fetchall()
        ]


def test_the_seed_changes_nothing_the_laboratory_configured(no_methods):
    before = {table: rows(table) for table in CONFIGURED}
    tests = rows("catalog_test", without=("current_revision_id",))
    revisions = rows("catalog_testrevision", without=("method_id",))
    run_seed_methods()
    assert {table: rows(table) for table in CONFIGURED} == before
    assert rows("catalog_test", without=("current_revision_id",)) == tests
    # Earlier revisions are as they were; the approvals added revisions that follow them.
    kept = rows("catalog_testrevision", without=("method_id",))
    assert all(row in kept for row in revisions)
    assert len(kept) > len(revisions)


# At any hour, in any zone, nothing in the future --------------------------------------------------


@pytest.mark.parametrize(
    "zone", ["UTC", "America/New_York", "Pacific/Honolulu", "Pacific/Kiritimati"]
)
@pytest.mark.parametrize("hour", [1, 23])
def test_nothing_is_dated_in_the_future_at_any_hour_in_any_zone(
    no_methods, settings, monkeypatch, zone, hour
):
    utc_day = datetime.datetime.now(datetime.UTC).date()
    stamp = datetime.datetime.combine(utc_day, datetime.time(hour, 30), tzinfo=datetime.UTC)
    settings.TIME_ZONE = zone
    with timezone.override(zone):
        monkeypatch.setattr(timezone, "now", lambda: stamp)
        day = today()  # the laboratory's day at that instant, in that zone
        ctx = run_seed_methods()
    assert len(ctx.created["methods"]) == TOTAL and not ctx.stdout.getvalue()
    for method in Method.objects.all():
        for on, at in (
            (method.approved_on, method.approved_at),
            (method.retired_on, method.retired_at),
        ):
            if on is not None:
                assert on == day and at == stamp
    for evidence in MethodEvidence.objects.all():
        assert evidence.completed_on < day  # reports are dated before the day of the seed
    for event in AuditEvent.objects.filter(object_type="catalog.method"):
        for key in ("approved_at", "retired_at"):
            if event.after.get(key):
                assert datetime.datetime.fromisoformat(event.after[key]) <= stamp
        for key in ("approved_on", "retired_on"):
            if event.after.get(key):
                assert datetime.date.fromisoformat(event.after[key]) <= day


def test_a_clock_the_database_refuses_leaves_methods_out_instead_of_failing_the_seed(
    no_methods, monkeypatch
):
    """The application's clock ten days ahead of the database's (a pinned test clock, a server
    whose clock drifted): the database refuses an approval or a retirement dated more than a day
    from its UTC date (migration 0022). Each demonstration method stands or falls alone,
    so the ones that cannot be dated are left out and reported, and the rest are added; the seed
    does not fail with a database error."""
    stamp = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=10)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    ctx = run_seed_methods()
    assert statuses() == {"HISTO-1": ["development"]}  # needs no approval, so no date
    assert f"{TOTAL - 1} of {TOTAL} demonstration methods left out" in ctx.stdout.getvalue()
