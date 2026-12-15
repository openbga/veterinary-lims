"""Independent checks of result writes, history and the order of catalog unit locks."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accessions.tests.test_order_concurrency import race
from catalog.choice_lists import update_choice_value
from catalog.intervals import UnitShown, create_interval
from catalog.lab_tests import update_component
from catalog.models import Unit
from catalog.services import create_unit, update_unit
from results.models import Result
from results.selectors import value_authors
from results.tests.conftest import enter
from results.tests.test_review_integrity import record_revision

pytestmark = pytest.mark.django_db(transaction=True)


def test_deferred_batch_retains_first_numeric_value_and_each_author(tech, pathologist, order):
    component = order.test.components.get(code="ALB")
    written_at = timezone.now()
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        result = Result.objects.create(
            order=order,
            component=component,
            kind="numeric",
            value_text="< 1.0",
            qualifier="<",
            value_decimal=Decimal("1.0"),
            unit=component.unit,
            unit_symbol=component.unit.symbol,
            judgement="no_interval",
            collected_on=order.specimen.collection_date,
            entered_at=written_at,
            changed_at=written_at,
            entered_by=tech,
            changed_by=tech,
        )
        record_revision(result, actor=tech)
        corrected_at = timezone.now()
        Result.objects.filter(pk=result.pk).update(
            value_text="0.5",
            qualifier="",
            value_decimal=Decimal("0.5"),
            revision=2,
            changed_by=pathologist,
            changed_at=corrected_at,
        )
        result.refresh_from_db()
        record_revision(result, actor=pathologist, reason="Read from the second aliquot.")
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert list(
        result.revisions.order_by("number").values_list(
            "number", "value_text", "qualifier", "value_decimal", "changed_by_id", "changed_at"
        )
    ) == [
        (1, "< 1.0", "<", Decimal("1.0"), tech.pk, written_at),
        (2, "0.5", "", Decimal("0.5"), pathologist.pk, corrected_at),
    ]
    assert value_authors(order) == {tech.pk, pathologist.pk}


@pytest.mark.parametrize("operation", ["upsert", "merge"])
@pytest.mark.parametrize(
    ("field", "error"),
    [
        ("value_decimal", "number its text writes"),
        ("unit_symbol", "unit's symbol"),
        ("value_text", "value's label"),
    ],
)
def test_batch_update_checks_each_catalog_copy_and_number(
    tech, order, value, operation, field, error
):
    is_choice = field == "value_text"
    enter(tech, order, {"HW": value("POS")} if is_choice else {"ALB": "< 3.0"})
    result = Result.objects.get(order=order)
    data = {"value_decimal": Decimal("3.1"), "unit_symbol": "different", "value_text": "Retested"}
    assignment = f"{field} = %s, revision = stored.revision + 1"
    columns = ", ".join(f.column for f in Result._meta.fields if not f.primary_key)
    if operation == "upsert":
        statement = (
            f"INSERT INTO results_result AS stored ({columns}) "
            f"SELECT {columns} FROM results_result WHERE id = %s "
            f"ON CONFLICT (order_id, component_id) DO UPDATE SET {assignment}"
        )
    else:
        statement = (
            "MERGE INTO results_result AS stored USING (VALUES (%s::bigint)) AS source(id) "
            f"ON stored.id = source.id WHEN MATCHED THEN UPDATE SET {assignment}"
        )
    with (
        pytest.raises(IntegrityError, match=error),
        transaction.atomic(),
        connection.cursor() as cursor,
    ):
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
        cursor.execute(statement, [result.pk, data[field]])
    result.refresh_from_db()
    assert result.revision == 1 and result.revisions.count() == 1


@pytest.mark.parametrize("level", ["REPEATABLE READ", "SERIALIZABLE"])
def test_initial_result_insert_requires_read_committed(tech, order, level):
    component = order.test.components.get(code="NOTE")
    at = timezone.now()
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")
        Result.objects.create(
            order=order,
            component=component,
            kind="text",
            value_text="Clear",
            entered_by=tech,
            changed_by=tech,
            entered_at=at,
            changed_at=at,
        )
    assert not Result.objects.filter(order=order).exists()


@pytest.mark.parametrize("catalog_first", [True, False], ids=["catalog-first", "result-first"])
@pytest.mark.parametrize("kind", ["symbol", "label"])
def test_written_copy_tracks_commit_order(tech, sup, order, value, grams, kind, catalog_first):
    if kind == "symbol":
        enter(tech, order, {"ALB": "2.0"})
        copied_field, old_copy = "unit_symbol", grams.symbol
        updates = {"value_decimal": Decimal("3.0"), "value_text": "3.0"}
        rejection = "unit's symbol"

        def rename():
            return update_unit(
                actor=sup,
                unit_id=grams.pk,
                expected_revision=grams.revision,
                reason="Correct the synthetic unit.",
                symbol="G/L",
            )

    else:
        enter(tech, order, {"HW": value("NEG")})
        chosen = value("POS")
        copied_field, old_copy = "value_text", chosen.label
        updates = {"choice_id": chosen.pk, "value_text": old_copy}
        rejection = "value's label"

        def rename():
            return update_choice_value(
                actor=sup,
                choice_value_id=chosen.pk,
                expected_revision=chosen.revision,
                reason="Clarify the synthetic interpretation.",
                label="Reactive",
            )

    result = Result.objects.get(order=order)

    def write():
        try:
            with transaction.atomic():
                Result.objects.filter(pk=result.pk).update(
                    revision=2, changed_at=timezone.now(), **updates
                )
                corrected = Result.objects.get(pk=result.pk)
                record_revision(corrected, actor=tech, reason="Read from a second aliquot.")
        except IntegrityError as exc:
            return str(exc)
        return "saved"

    first, second = race(rename, write) if catalog_first else race(write, rename)
    result.refresh_from_db()
    if catalog_first:
        assert not isinstance(first, Exception), first
        assert rejection in second
        assert (result.revision, result.revisions.count()) == (1, 1)
    else:
        assert first == "saved" and not isinstance(second, Exception)
        assert getattr(result, copied_field) == old_copy
        assert getattr(result.revisions.get(number=2), copied_field) == old_copy


@pytest.mark.parametrize("writer", ["entry", "model"])
def test_two_unit_writes_take_the_lower_unit_id_first(tech, sup, order, dog, writer):
    """Observe whether the higher-id interval unit is still free while the writer waits
    for its lower-id value unit. Both concurrent transactions are allowed to finish."""
    component = order.test.components.get(code="ALB")
    line_unit = component.unit
    new_unit = create_unit(actor=sup, code="NEW-ALB", symbol="mg/L")
    assert line_unit.pk < new_unit.pk
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="New method for subsequent orders.",
        unit=new_unit,
    )
    create_interval(
        actor=sup,
        component=component.pk,
        species=dog.pk,
        unit_shown=UnitShown(new_unit.pk, new_unit.revision),
        low="10",
        high="20",
        valid_from=date(2000, 1, 1),
        source="Synthetic second method",
    )
    enter(tech, order, {"ALB": "12.0"})
    result = Result.objects.get(order=order)
    assert result.judgement == "other_unit"

    def correct():
        if writer == "entry":
            return enter(tech, order, {"ALB": "13.0"}, reason="Second reading.")
        with transaction.atomic():
            Result.objects.filter(pk=result.pk).update(
                value_text="13.0",
                value_decimal=Decimal("13.0"),
                revision=2,
                changed_at=timezone.now(),
            )
            corrected = Result.objects.get(pk=result.pk)
            record_revision(corrected, actor=tech, reason="Second reading.")

    observations = []

    def check_higher_unit():
        with transaction.atomic():
            observations.append(
                list(
                    Unit.objects.select_for_update(skip_locked=True)
                    .filter(pk=new_unit.pk)
                    .values_list("pk", flat=True)
                )
            )

    _, outcome = race(
        lambda: Unit.objects.select_for_update().get(pk=line_unit.pk),
        correct,
        during=check_higher_unit,
    )
    assert not isinstance(outcome, Exception), outcome
    result.refresh_from_db()
    assert (result.revision, result.value_text) == (2, "13.0")
    assert observations == [[new_unit.pk]], (
        "The writer already held the higher-id interval unit while waiting for the lower-id "
        "line unit."
    )
