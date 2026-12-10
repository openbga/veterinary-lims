"""Independent deployment and demonstration checks for the ordered-test migrations."""

from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

from accessions import order_seed, seed
from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.order_models import OrderedTest
from accessions.orders import cancel_order
from accessions.specimen_models import RejectionReason, Specimen
from catalog.models import TestRevision
from core import demo, seeding
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab

from .conftest import PASSWORD
from .migration_helpers import BEFORE_FIELDS, current_receipt_columns

SPECIMENS = ("accessions", "0004_specimen_database_rules")
ORDER_TABLE = ("accessions", "0005_ordered_tests")
ORDER_RULES = ("accessions", "0006_ordered_test_database_rules")
ORDER_HISTORY = "accessions.orderedtest"
OLD_MODELS = (
    Lab,
    Accession,
    Subject,
    AccessionCounter,
    AccessionSettings,
    RejectionReason,
    Specimen,
)


def rows(*models):
    return {model._meta.label: list(model.objects.order_by("pk").values()) for model in models}


def migrate(target):
    return MigrationExecutor(connection).migrate([target])


def seed_demo():
    output = StringIO()
    call_command("seed_demo", verbosity=0, stdout=output)
    return output.getvalue()


def reset_demo():
    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())


@pytest.fixture
def demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture
def order_release_seed(monkeypatch):
    # This upgrade exercises the seed shipped with specimens and ordered tests (rule 26: without
    # the later turnaround and results items).
    monkeypatch.setattr(
        seeding,
        "SEED_APPS",
        tuple(app for app in seeding.SEED_APPS if app not in ("turnaround", "results")),
    )


@pytest.fixture
def restore_schema(transactional_db):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    yield
    MigrationExecutor(connection).migrate(latest)


@pytest.mark.django_db(transaction=True)
def test_specimen_release_demo_upgrades_unchanged_then_reset_seeds_orders(
    restore_schema, demo_environment, monkeypatch, order_release_seed
):
    old_apps = migrate(SPECIMENS).apps
    previous_models = [
        old_apps.get_model("accessions", "Accession") if model is Accession else model
        for model in OLD_MODELS
    ]
    assert OrderedTest._meta.db_table not in connection.introspection.table_names()
    with current_receipt_columns(), monkeypatch.context() as previous_release:
        # This release had neither collection premises nor the final order-seeding step.
        previous_release.setattr(seed, "_premises", lambda *_: None)
        previous_release.setattr(seed, "seed_orders", lambda *_: None)
        seed_demo()
    before = rows(*previous_models, TestRevision, AuditEvent)
    assert all(before.values())
    assert demo.is_sealed(Lab.objects.get())

    with pytest.raises(CommandError, match="migrations the database lacks"):
        reset_demo()
    assert rows(*previous_models, TestRevision, AuditEvent) == before

    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert ORDER_TABLE in MigrationRecorder(connection).applied_migrations()
    assert ORDER_RULES in MigrationRecorder(connection).applied_migrations()
    assert rows(*previous_models, TestRevision, AuditEvent) == before
    assert not OrderedTest.objects.exists()

    seed_demo()
    assert rows(*previous_models, TestRevision, AuditEvent) == before
    assert not OrderedTest.objects.exists()

    reset_demo()
    assert demo.is_sealed(Lab.objects.get())
    orders = list(OrderedTest.objects.select_related("specimen", "test", "test_revision"))
    assert len(orders) == 7
    assert len({order.test.section_id for order in orders}) >= 2
    assert sum(order.priority == "stat" for order in orders) == 1
    assert sum(order.outside_rule for order in orders) == 1
    assert sum(order.status == "cancelled" for order in orders) == 1
    assert {order.specimen.decision for order in orders} == {"accepted", "deviation"}
    for order in orders:
        assert order.specimen.accession_id == order.accession_id
        assert order.test_revision.test_id == order.test_id
        assert order.test_revision_id == order.test.current_revision_id
    events = AuditEvent.objects.filter(object_type=ORDER_HISTORY)
    assert set(events.filter(action="orderedtest.ordered").values_list("object_id", flat=True)) == {
        str(order.pk) for order in orders
    }
    assert events.get(action="orderedtest.cancelled").reason == order_seed.WITHDRAWN

    seeded = rows(*OLD_MODELS, OrderedTest, TestRevision, AuditEvent)
    seed_demo()
    assert rows(*OLD_MODELS, OrderedTest, TestRevision, AuditEvent) == seeded


@pytest.mark.django_db(transaction=True)
def test_installing_rules_keeps_valid_orders_and_history_written_with_only_the_table(
    restore_schema, demo_environment, monkeypatch, order_release_seed
):
    migrate(ORDER_TABLE)
    with current_receipt_columns(), monkeypatch.context() as previous_release:
        previous_release.setattr(seed, "_premises", lambda *_: None)
        seed_demo()
    orders_before = rows(OrderedTest, AuditEvent)
    first = OrderedTest.objects.filter(status="ordered").earliest("pk")
    order_key = {
        "accession__client_reference": Accession.objects.values_list(
            "client_reference", flat=True
        ).get(pk=first.accession_id),
        "specimen__sequence": first.specimen.sequence,
        "test__code": first.test.code,
    }
    assert len(orders_before["accessions.OrderedTest"]) == 7

    migrate(ORDER_RULES)

    assert rows(OrderedTest, AuditEvent) == orders_before
    with monkeypatch.context() as previous_release:
        previous_release.setattr(Accession, "objects", Accession.objects.only(*BEFORE_FIELDS))
        cancelled = cancel_order(
            actor=first.ordered_by,
            order_id=first.pk,
            expected_revision=first.revision,
            reason="Synthetic request withdrawn during rollout.",
        )
    assert cancelled.status == "cancelled"
    event = AuditEvent.objects.get(
        object_type=ORDER_HISTORY, object_id=str(first.pk), action="orderedtest.cancelled"
    )
    assert event.reason == cancelled.cancel_reason

    before_premises = rows(OrderedTest, AuditEvent)
    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert rows(OrderedTest, AuditEvent) == before_premises
    reset_demo()
    assert OrderedTest.objects.get(**order_key).status == "ordered"
    assert not AuditEvent.objects.filter(reason=cancelled.cancel_reason).exists()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("start", "target"),
    [(ORDER_RULES, ORDER_TABLE), (ORDER_TABLE, SPECIMENS)],
    ids=["0006", "0005"],
)
@pytest.mark.parametrize("record", ["settings", "history"])
def test_each_reverse_refuses_isolated_settings_or_history(
    restore_schema, cs, start, target, record
):
    # Start precisely at the order release, so both sides compare its complete migration set.
    migrate(("turnaround", None))
    migrate(("results", None))
    migrate(start)
    if record == "settings":
        AccessionSettings.objects.create(pk=1, number_prefix="QA")
    else:
        AuditEvent.objects.create(
            actor=cs, action="orderedtest.ordered", object_type=ORDER_HISTORY, object_id="14"
        )
    before = rows(AccessionSettings, AuditEvent)
    applied = MigrationRecorder(connection).applied_migrations().keys()

    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate(target)

    assert MigrationRecorder(connection).applied_migrations().keys() == applied
    assert rows(AccessionSettings, AuditEvent) == before
    assert OrderedTest._meta.db_table in connection.introspection.table_names()
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, OrderedTest._meta.db_table)
    assert constraints["orderedtest_one_open_per_specimen"]["unique"]


@pytest.mark.django_db(transaction=True)
def test_reversing_empty_order_schema_keeps_unrelated_audit_history(restore_schema, cs):
    AuditEvent.objects.create(
        actor=cs, action="review.unrelated", object_type="core.lab", object_id="12"
    )
    before = rows(AuditEvent)

    migrate(SPECIMENS)
    assert rows(AuditEvent) == before
    assert OrderedTest._meta.db_table not in connection.introspection.table_names()

    migrate(ORDER_RULES)
    assert rows(AuditEvent) == before
    assert not OrderedTest.objects.exists()


@pytest.mark.django_db
def test_setup_lab_with_example_name_stays_ineligible_even_after_orders_are_seeded(
    demo_environment, monkeypatch
):
    monkeypatch.setenv("SETUP_ADMIN_PASSWORD", PASSWORD)
    call_command(
        "setup_lab",
        lab_name=DEMO_LAB_NAME,
        admin_username="review_owner",
        admin_email="owner@example.invalid",
        verbosity=0,
        stdout=StringIO(),
    )
    assert not OrderedTest.objects.exists()
    assert not demo.is_sealed(Lab.objects.get())

    seed_demo()
    assert OrderedTest.objects.exists()
    assert not demo.is_sealed(Lab.objects.get())
    before = rows(*OLD_MODELS, OrderedTest, TestRevision, AuditEvent)
    with pytest.raises(CommandError, match="no valid demonstration seal"):
        reset_demo()
    assert rows(*OLD_MODELS, OrderedTest, TestRevision, AuditEvent) == before


@pytest.mark.django_db
def test_seed_leaves_out_the_whole_cancelled_example_if_its_cancellation_is_refused(
    demo_environment, monkeypatch
):
    refused_order_ids = []

    def refusal(*, order_id, **kwargs):
        refused_order_ids.append(order_id)
        raise ValidationError("Synthetic laboratory refusal of the example cancellation.")

    monkeypatch.setattr(order_seed, "cancel_order", refusal)
    output = seed_demo()

    assert "Left out 1 example order" in output
    (refused_order_id,) = refused_order_ids
    surviving_order = OrderedTest.objects.filter(pk=refused_order_id)
    surviving_history = AuditEvent.objects.filter(
        action="orderedtest.ordered", object_type=ORDER_HISTORY, object_id=str(refused_order_id)
    )
    assert (surviving_order.exists(), surviving_history.exists()) == (False, False)
    assert OrderedTest.objects.count() == 6
    assert AuditEvent.objects.filter(action="orderedtest.ordered").count() == 6
