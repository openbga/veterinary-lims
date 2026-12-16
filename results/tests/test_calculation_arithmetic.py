"""Two independent rounding implementations, exercised at the input limits."""

from decimal import ROUND_FLOOR, Decimal, Inexact, localcontext

import pytest
from django.db import connection

from results.calculations import OVERFLOW, evaluate
from results.values import read_number


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("operation", "mode", "first", "second", "places", "expected"),
    [
        ("sum", "half_even", "1.005", "2", 2, "3.00"),
        ("sum", "half_up", "1.005", "2", 2, "3.01"),
        ("difference", "half_even", "1", "2.125", 2, "-1.12"),
        ("difference", "half_up", "1", "2.125", 2, "-1.13"),
        ("product", "half_even", "-1.50", "1.25", 2, "-1.88"),
        ("product", "half_up", "-0.000001", "0.000001", 6, "0.000000"),
        ("product", "half_up", "999999999999.999999", "1", 6, "999999999999.999999"),
        ("ratio", "half_up", "-1", "-3", 6, "0.333333"),
        ("ratio", "half_even", "5", "-2", 0, "-2"),
        ("ratio", "half_up", "-5", "2", 0, "-3"),
        ("ratio", "half_up", "249999999999.999999", "100000000000", 0, "2"),
        ("ratio", "half_even", "250000000000.000001", "100000000000", 0, "3"),
        ("ratio", "half_up", "999999999999.999999", "1.000000", 6, "999999999999.999999"),
        ("sum", "half_even", "999999999999.999999", "0", 5, None),
        ("product", "half_up", "999999999999.999999", "999999999999.999999", 6, None),
        ("ratio", "half_up", "-999999999999.999999", "0.000001", 6, None),
    ],
)
def test_decimal_and_postgres_agree_even_just_beside_a_tie(
    operation, mode, first, second, places, expected
):
    formula = {"operation": operation, "rounding": mode}
    a = read_number(first, decimals=6)
    b = read_number(second, decimals=6)
    with localcontext() as caller:
        caller.prec = 2
        caller.rounding = ROUND_FLOOR
        caller.traps[Inexact] = True
        answer = evaluate(formula, places, a, b)
        assert caller.prec == 2 and caller.rounding == ROUND_FLOOR
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT results_calculated_number(%s, %s, %s, %s, %s)::text",
            [operation, a.number, b.number, places, mode],
        )
        (sql,) = cursor.fetchone()
    if expected is None:
        assert Decimal(sql).copy_abs() >= Decimal("1e12")
        assert answer.reading is None and answer.not_done == OVERFLOW
    else:
        assert not answer.not_done
        assert answer.reading.text == sql == expected
        assert str(answer.reading.number) == expected
