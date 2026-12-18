"""One demonstration run, on orders of accessions created in this seed run only: the test with the
most open orders left without results (the lowest test code on a tie), as a 96-well plate with a
positive and a negative control. Written through the audited services. A seed run against a
schema not fully migrated, or with no new accessions, records nothing."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import Count

from accessions.days import laboratory_today
from accessions.order_models import OrderStatus
from accounts.models import User

from .models import Layout, Run
from .services import add_control, create_run, eligible_orders

INSTRUMENT = "Demonstration plate reader 1"


def seed_setup(ctx):
    """Runs need no configuration."""


def seed_records(ctx):
    accessions = [a for a in (ctx.created.get("accessions") or {}).values() if a is not None]
    if not accessions or not _fully_migrated():
        return
    if Run.objects.exists():
        return
    tech = User.objects.filter(username="demo_technologist").first()
    if tech is None:
        return
    busiest = (
        eligible_orders_any()
        .filter(status=OrderStatus.ORDERED, accession__in=accessions)
        .values("test_id", "test__code")
        .annotate(count=Count("pk"))
        .order_by("-count", "test__code")
        .first()
    )
    if not busiest:
        return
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
