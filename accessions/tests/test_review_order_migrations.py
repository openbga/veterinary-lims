"""Independent deployment and demonstration checks for the ordered-test migrations."""

from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.test import modify_settings
from django.utils import timezone

from accessions import order_seed, orders, seed, specimen_seed, specimens
from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.order_models import OrderedTest
from accessions.orders import cancel_order
from accessions.specimen_models import RejectionReason, Specimen
from catalog.models import Test, TestRevision
from core import demo, seeding
from core.audit import record_event
from core.management.commands.seed_demo import DEMO_LAB_NAME
from core.models import AuditEvent, Lab

from .conftest import PASSWORD
from .migration_helpers import (
    BEFORE_FIELDS,
    before_official_forms,
    current_receipt_columns,
    order_panel_column,
)
from .test_order_seed import audited_pathology_order_ids

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")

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


# Rule 26: an order as the order releases stored it, without the panels item's column.
ORDER_FIELDS = [
    field.attname for field in OrderedTest._meta.concrete_fields if field.name != "panel_revision"
]


def release_rows():
    return {
        "accessions.OrderedTest": list(OrderedTest.objects.order_by("pk").values(*ORDER_FIELDS)),
        **rows(AuditEvent),
    }


def migrate(target):
    return MigrationExecutor(connection).migrate([target])


def seed_demo():
    output = StringIO()
    call_command("seed_demo", verbosity=0, stdout=output)
    return output.getvalue()


def seed_previous_release(target, monkeypatch):
    """Populate the old columns through the models frozen in the release under test.

    The seed still makes its laboratory, accounts, catalog and receipts and supplies the same
    nine specimens and seven orders. These fixture writers only fill the historical specimen and
    order tables. Today's services read fields that those releases did not have.
    """
    apps = MigrationExecutor(connection).loader.project_state([target]).apps
    historical_specimen = apps.get_model("accessions", "Specimen")

    def add_received(
        *,
        actor,
        accession_id,
        subject,
        specimen_type,
        type_shown,
        is_demonstration,
        reason_shown=None,
        collected_shown=None,
        rejection_reason=None,
        **values,
    ):
        # Ruled (Q1): the old release had no column for the mark supplied by today’s seed.
        assert is_demonstration is True
        number = Accession.objects.values_list("number", flat=True).get(pk=accession_id)
        place = historical_specimen.objects.filter(accession_id=accession_id).count() + 1
        decided = values.get("decision", "pending") != "pending"
        row = historical_specimen.objects.create(
            accession_id=accession_id,
            subject_id=subject,
            specimen_type_id=specimen_type,
            rejection_reason_id=rejection_reason,
            created_by_id=actor.pk,
            decided_by_id=actor.pk if decided else None,
            decided_at=timezone.now() if decided else None,
            sequence=place,
            code=f"{number}-{place}",
            **values,
        )
        # The frozen model only knew individual animals, before the subject display properties.
        row.subject.is_group = False
        row.subject.number = row.subject.animal.number
        record_event(actor=actor, action="specimen.added", obj=row, after=specimens.audited(row))

    def add_order(actor, specimen, test_code, then=None, **values):
        historical_order = apps.get_model("accessions", "OrderedTest")
        test = Test.objects.get(code=test_code)
        row = historical_order.objects.create(
            accession_id=specimen.accession_id,
            specimen_id=specimen.pk,
            test_id=test.pk,
            test_revision_id=test.current_revision_id,
            ordered_by_id=actor.pk,
            outside_rule=bool(values.get("outside_reason")),
            **values,
        )
        # The 0005 historical model predates both the add-on request and that property.
        assert row.requested_by != "add_on"
        row.is_add_on = False
        before = orders.audited(row)
        record_event(actor=actor, action="orderedtest.ordered", obj=row, after=before)
        if then is not None:  # The release's one withdrawn order.
            row.status = "cancelled"
            row.revision += 1
            row.cancelled_by_id = actor.pk
            row.cancelled_at = timezone.now()
            row.cancel_reason = order_seed.WITHDRAWN
            row.save()
            record_event(
                actor=actor,
                action="orderedtest.cancelled",
                obj=row,
                before=before,
                after=orders.audited(row),
                reason=row.cancel_reason,
            )
        return row

    with before_official_forms(), monkeypatch.context() as previous:
        previous.setattr(seed, "seed_derived_specimens", lambda *_: None)
        previous.setattr(specimen_seed, "add_specimen", add_received)
        # Ruled (26): these releases had no review; the independent review item's reading of what
        # reviewed orders were judged against, in today's accession correction, reads columns and
        # tables they lack.
        previous.setattr("accessions.services.reviewed_facts", lambda accession_id: {})
        previous.setattr("accessions.specimens.reviewed_facts", lambda accession_id: {})
        if target == SPECIMENS:
            previous.setattr(seed, "seed_orders", lambda *_: None)
        else:
            previous.setattr(order_seed, "Specimen", historical_specimen)
            previous.setattr(order_seed, "seed_order", add_order)
        with modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing"]}):
            seed_demo()
    assert historical_specimen.objects.count() == 9
    return historical_specimen


def reset_demo():
    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())


@pytest.fixture
def demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", PASSWORD)
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")


@pytest.fixture(autouse=True)
def seed_before_panels(monkeypatch):
    """Rule 26: these releases' demonstrations had no panels (the panels item); seed without them,
    so the order seed orders the panel's tests one by one as before."""
    monkeypatch.setattr("catalog.demo_panels.seed_demo_panels", lambda ctx: None)
    monkeypatch.setattr("accessions.order_seed.seed_panel_order", lambda *args, **kwargs: None)


@pytest.fixture
def order_release_seed(monkeypatch):
    # This upgrade exercises the seed shipped with specimens and ordered tests (rule 26: without
    # the later turnaround and results items, nor the external identifiers and labels items,
    # whose seeds read specimens with the derived specimens item's columns).
    later = ("external_ids", "labels", "turnaround", "results")
    monkeypatch.setattr(
        seeding,
        "SEED_APPS",
        tuple(app for app in seeding.SEED_APPS if app not in later),
    )


@pytest.fixture
def restore_schema(transactional_db):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    yield
    MigrationExecutor(connection).migrate(latest)


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db(transaction=True)
def test_specimen_release_demo_upgrades_unchanged_then_reset_seeds_orders(
    restore_schema, demo_environment, monkeypatch, order_release_seed
):
    old_apps = migrate(SPECIMENS).apps
    previous_models = [
        old_apps.get_model(model._meta.label) if model in (Accession, Subject) else model
        for model in OLD_MODELS
    ]
    assert OrderedTest._meta.db_table not in connection.introspection.table_names()
    with current_receipt_columns(), monkeypatch.context() as previous_release:
        # This release had neither collection premises nor the final order-seeding step.
        previous_release.setattr(seed, "_premises", lambda *_: None)
        historical_specimen = seed_previous_release(SPECIMENS, monkeypatch)
    historical_models = [
        historical_specimen if model is Specimen else model for model in previous_models
    ]
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(cursor, "accessions_subject")
        names = {c.name for c in columns}
        assert "group_id" not in names and "amended_name" not in names
    before = rows(*historical_models, TestRevision, AuditEvent)
    assert all(before.values())
    assert demo.is_sealed(Lab.objects.get())

    with pytest.raises(CommandError, match="migrations the database lacks"):
        reset_demo()
    assert rows(*historical_models, TestRevision, AuditEvent) == before

    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert not Subject.objects.filter(group_id__isnull=False).exists()
    assert not Subject.objects.filter(amended_name__isnull=False).exists()
    assert ORDER_TABLE in MigrationRecorder(connection).applied_migrations()
    assert ORDER_RULES in MigrationRecorder(connection).applied_migrations()
    assert rows(*historical_models, TestRevision, AuditEvent) == before
    assert not OrderedTest.objects.exists()

    seed_demo()
    assert rows(*historical_models, TestRevision, AuditEvent) == before
    assert not OrderedTest.objects.exists()
    assert not Specimen.objects.filter(is_demonstration=True).exists()

    reset_demo()
    assert not Specimen.objects.filter(is_demonstration=False).exists()
    assert demo.is_sealed(Lab.objects.get())
    orders = list(OrderedTest.objects.select_related("specimen", "test", "test_revision"))
    # Ruled (derived-specimens): the fresh seed adds one order on a derived specimen.
    assert len(orders) == 8
    received = [order for order in orders if order.specimen.parent_id is None]
    assert len(received) == 7
    assert len({order.test.section_id for order in orders}) >= 2
    assert sum(order.priority == "stat" for order in orders) == 1
    assert sum(order.outside_rule for order in orders) == 1
    assert sum(order.status == "cancelled" for order in orders) == 1
    assert {order.specimen.decision for order in received} == {"accepted", "deviation"}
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


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db(transaction=True)
def test_installing_rules_keeps_valid_orders_and_history_written_with_only_the_table(
    restore_schema, demo_environment, monkeypatch, order_release_seed
):
    migrate(ORDER_TABLE)
    with current_receipt_columns(), monkeypatch.context() as previous_release:
        previous_release.setattr(seed, "_premises", lambda *_: None)
        historical_specimen = seed_previous_release(ORDER_TABLE, monkeypatch)
    orders_before = release_rows()
    with order_panel_column():  # read with today's model, which names the panels item's column
        first = OrderedTest.objects.filter(status="ordered").earliest("pk")
        first_test_code = first.test.code
    order_key = {
        "accession__client_reference": Accession.objects.values_list(
            "client_reference", flat=True
        ).get(pk=first.accession_id),
        "specimen__sequence": historical_specimen.objects.get(pk=first.specimen_id).sequence,
        "test__code": first_test_code,
    }
    assert len(orders_before["accessions.OrderedTest"]) == 7

    migrate(ORDER_RULES)

    assert release_rows() == orders_before
    # Exercise cancellation on 0006 itself. Its service joins the specimen for its code.
    # Read only columns available at that release, leaving the service and its locks intact.
    orders_at_0006 = OrderedTest.objects.all().defer(
        "specimen__parent", "specimen__kind", "specimen__made_on", "specimen__is_demonstration"
    )
    with (
        order_panel_column(),
        monkeypatch.context() as previous,
        modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing"]}),
    ):
        previous.setattr(OrderedTest.objects, "get_queryset", orders_at_0006.all)
        previous.setattr(Accession, "objects", Accession.objects.only(*BEFORE_FIELDS))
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

    at_0006 = release_rows()
    call_command("migrate", interactive=False, verbosity=0, stdout=StringIO())
    assert release_rows() == at_0006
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
    migrate(("runs", None))  # the runs item stands on the order table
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


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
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
    # Ruled (derived-specimens): six original orders and the separately seeded derived order.
    pathology_ids = audited_pathology_order_ids()
    original = OrderedTest.objects.exclude(pk__in=pathology_ids).exclude(
        test__code__in=["DEMO-TITRE", "DEMO-CALC", "DEMO-FIND", "DEMO-CULT", "DEMO-AST"]
    )
    assert original.filter(specimen__parent__isnull=True).count() == 6
    assert original.count() == 7
    finding = OrderedTest.objects.get(test__code="DEMO-FIND")
    assert finding.panel_revision_id is None
    assert (
        AuditEvent.objects.filter(action="orderedtest.ordered", object_id=str(finding.pk)).count()
        == 1
    )
    calculation = OrderedTest.objects.get(test__code="DEMO-CALC")
    assert (
        AuditEvent.objects.filter(
            action="orderedtest.ordered", object_id=str(calculation.pk)
        ).count()
        == 1
    )
    titre = OrderedTest.objects.get(test__code="DEMO-TITRE")
    events = AuditEvent.objects.filter(action="orderedtest.ordered")
    susceptibility = OrderedTest.objects.filter(test__code__in=["DEMO-CULT", "DEMO-AST"])
    later_ids = [
        str(pk)
        for pk in (
            titre.pk,
            calculation.pk,
            finding.pk,
            *pathology_ids,
            *susceptibility.values_list("pk", flat=True),
        )
    ]
    assert events.exclude(object_id__in=later_ids).count() == 7
    assert events.filter(object_id=str(titre.pk)).count() == 1
