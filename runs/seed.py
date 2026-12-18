"""Demonstration runs, in a seed run that received the demonstration accessions (a fresh or reset
demonstration, never a reseed of an existing one):

- the test with the most open orders left without results (the lowest test code on a tie), as a
  96-well plate with a positive and a negative control;
- a control material of the chemistry profile with invented ranges, named as such, and a run of
  that test operated by the demonstration supervisor holding the control with its values recorded,
  waiting for someone else to accept it (the Technologist dashboard's Runs waiting for
  acceptance).

Written through the audited services. A seed run on a schema that is not fully migrated records
nothing."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Count

from accessions.days import laboratory_today
from accessions.order_models import OrderStatus
from accounts.models import User

from .acceptance import record_controls
from .materials import create_material
from .models import Layout, Run
from .services import add_control, create_run, eligible_orders

INSTRUMENT = "Demonstration plate reader 1"
CHEMISTRY = "CHEM"
CHEMISTRY_INSTRUMENT = "Demonstration chemistry analyser 1"
MATERIAL = "Demonstration chemistry control (invented ranges)"
# Invented ranges and values for the demonstration only: (line code, lowest, highest, value).
CONTROL_LINES = (
    ("GLU", "95", "125", "108"),
    ("BUN", "15", "25", "19"),
    ("CREA", "1.0", "1.6", "1.3"),
)


def seed_setup(ctx):
    """Runs need no configuration."""


def seed_records(ctx):
    if not ctx.created.get("accessions") or not _fully_migrated():
        return
    if Run.objects.exists():
        return
    tech = User.objects.filter(username="demo_technologist").first()
    if tech is None:
        return
    busiest = (
        eligible_orders_any()
        .filter(status=OrderStatus.ORDERED)
        .values("test_id", "test__code")
        .annotate(count=Count("pk"))
        .order_by("-count", "test__code")
        .first()
    )
    if busiest:
        _plate(ctx, tech, busiest)
    _chemistry_controls(ctx)


def _plate(ctx, tech, busiest):
    try:
        with transaction.atomic():
            run = create_run(
                actor=tech,
                test_id=busiest["test_id"],
                set_up_on=laboratory_today(),
                instrument=INSTRUMENT,
                operator_id=tech.pk,
                layout=Layout.PLATE_96,
            )
            run = add_control(
                actor=tech,
                run_id=run.pk,
                expected_revision=1,
                label="Positive control",
                place="G12",
            ).run
            add_control(
                actor=tech,
                run_id=run.pk,
                expected_revision=2,
                label="Negative control",
                place="H12",
            )
    except PermissionDenied, ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("The demonstration run could not be recorded.")


def _chemistry_controls(ctx):
    from catalog.models import Test

    supervisor = User.objects.filter(username="demo_supervisor").first()
    test = Test.objects.filter(code=CHEMISTRY, is_active=True).first()
    if supervisor is None or test is None:
        return
    lines = {c.code: c.pk for c in test.components.filter(code__in=[r[0] for r in CONTROL_LINES])}
    if len(lines) != len(CONTROL_LINES):
        return
    try:
        with transaction.atomic():
            material = create_material(
                actor=supervisor,
                test_id=test.pk,
                name=MATERIAL,
                ranges={lines[code]: (low, high) for code, low, high, _value in CONTROL_LINES},
            )
            run = create_run(
                actor=supervisor,
                test_id=test.pk,
                set_up_on=laboratory_today(),
                instrument=CHEMISTRY_INSTRUMENT,
                operator_id=supervisor.pk,
                layout=Layout.LIST,
                gather=False,
            )
            control = add_control(
                actor=supervisor, run_id=run.pk, expected_revision=1, material_id=material.pk
            )
            record_controls(
                actor=supervisor,
                run_id=run.pk,
                expected_revision=2,
                values={
                    (control.pk, lines[code]): value for code, _low, _high, value in CONTROL_LINES
                },
            )
    except PermissionDenied, ValidationError:
        if ctx.stdout is not None:
            ctx.stdout.write("The demonstration control material could not be recorded.")


def _fully_migrated():
    """Upgrade rehearsals seed older schemas; the run's queries need the current one."""
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    return not executor.migration_plan(executor.loader.graph.leaf_nodes())


def eligible_orders_any():
    from accessions.order_models import OrderedTest

    tests = OrderedTest.objects.values_list("test_id", flat=True).distinct()
    ids = set()
    for test_id in tests:
        ids.update(eligible_orders(test_id).values_list("pk", flat=True))
    return OrderedTest.objects.filter(pk__in=ids)
