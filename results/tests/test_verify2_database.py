"""Independent second-round checks of the folded schema and unit locks on first entry."""

from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.test import modify_settings
from django.utils import timezone

from accessions.tests.test_order_concurrency import race
from accessions.tests.test_order_upgrade import migrate
from catalog.lab_tests import update_component
from catalog.models import Unit
from results.models import Result, ResultRevision
from results.tests.conftest import enter
from results.tests.test_review_integrity import record_revision
from results.tests.test_verify_interval_upgrade import study
from results.tests.titre_migrations import before_titre_results

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.usefixtures("order_before_billing")
def test_judged_result_survives_installing_the_rules(tech, sup, order, dog, grams):
    component = order.test.components.get(code="ALB")
    interval = study(sup, component, dog, grams)
    with transaction.atomic():
        migrate([("results", "0001_results")])
        for model in (Result, ResultRevision):
            with connection.cursor() as cursor:
                constraints = connection.introspection.get_constraints(cursor, model._meta.db_table)
            assert any(
                rule["columns"] == ["interval_id"]
                and rule["foreign_key"] == ("catalog_referenceinterval", "id")
                for rule in constraints.values()
            )
        # Leaving the referral register and billing out resets the model caches the helper
        # adjusts, so it wraps the helper.
        with (
            modify_settings(INSTALLED_APPS={"remove": ["referrals", "billing"]}),
            before_titre_results(),
        ):
            enter(tech, order, {"ALB": "4.0"})
        with before_titre_results():
            result = Result.objects.get(order=order, component=component)
            expected = (interval.pk, "judged", "low")
            for model in (Result, ResultRevision):
                row = model.objects.values_list("interval_id", "judgement", "flag").get()
                assert row == expected
            # Flush deferred foreign-key checks before changing this same table's triggers.
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
            migrate([("results", "0002_result_database_rules")])
    with before_titre_results():
        result.refresh_from_db()
        for row in (result, result.revisions.get(number=1)):
            assert (row.interval_id, row.judgement, row.flag) == expected


@pytest.mark.parametrize("held_first", ["lower", "higher"])
@pytest.mark.parametrize("component_code", ["ALB", "GLU"])
def test_first_numeric_insert_locks_both_units_in_id_order(
    tech, sup, order, dog, grams, mmol, component_code, held_first
):
    """Block each unit in turn. While the INSERT waits for it, the lower unit alone may
    have been taken. Swapping the components exchanges the result and interval units."""
    component = order.test.components.get(code=component_code)
    line_unit = component.unit
    interval_unit = mmol if line_unit.pk == grams.pk else grams
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Use another unit for future orders.",
        unit=interval_unit,
    )
    interval = study(sup, component, dog, interval_unit)
    collected_on = order.specimen.collection_date
    lower, higher = sorted([line_unit.pk, interval_unit.pk])
    held, probe = (lower, higher) if held_first == "lower" else (higher, lower)
    available = []

    def insert():
        at = timezone.now()
        with transaction.atomic():
            result = Result.objects.create(
                order=order,
                component=component,
                kind="numeric",
                value_text="12.0",
                value_decimal=Decimal("12.0"),
                unit=line_unit,
                unit_symbol=line_unit.symbol,
                collected_on=collected_on,
                judgement="other_unit",
                interval=interval,
                interval_revision=interval.revision,
                interval_low=interval.low,
                interval_high=interval.high,
                interval_unit_symbol=interval_unit.symbol,
                interval_is_demo=interval.is_demo,
                entered_at=at,
                changed_at=at,
                entered_by=tech,
                changed_by=tech,
            )
            record_revision(result, actor=tech)
        return result.pk

    def observe_other_unit():
        with transaction.atomic():
            available.extend(
                Unit.objects.select_for_update(skip_locked=True)
                .filter(pk=probe)
                .values_list("pk", flat=True)
            )

    _, result_pk = race(
        lambda: Unit.objects.select_for_update().get(pk=held),
        insert,
        during=observe_other_unit,
    )
    assert available == ([higher] if held == lower else [])
    result = Result.objects.get(pk=result_pk)
    assert result.revisions.get(number=1).interval_id == interval.pk
