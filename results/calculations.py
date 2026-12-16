"""Work out the ordered calculation once per affected component, in dependency order.

Missing inputs leave the line pending. Once both have a result, an unavailable number
has a specific reason and the same history as a number. The copy kept on each revision
can be replayed without reading the current catalog, any order or a later input.
"""

from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Context, Decimal, localcontext
from graphlib import TopologicalSorter
from operator import add, mul, sub, truediv
from typing import NamedTuple

from catalog.calculations import Operation, Rounding, inputs
from catalog.models import ResultKind

from .models import DECIMAL_PLACES, WHOLE_DIGITS
from .values import Reading, read_number

VERSION = 1
OPERATIONS = {
    Operation.SUM: add,
    Operation.DIFFERENCE: sub,
    Operation.PRODUCT: mul,
    Operation.RATIO: truediv,
}
ROUNDING = {Rounding.HALF_EVEN: ROUND_HALF_EVEN, Rounding.HALF_UP: ROUND_HALF_UP}

NOT_DONE = "An input was not done."
QUALIFIED = "An input has a qualifier. The calculation needs two exact numbers."
ZERO = "The second input is zero. A ratio cannot be calculated."
OVERFLOW = f"The calculated result has more than {WHOLE_DIGITS} digits before the decimal point."


class Outcome(NamedTuple):
    reading: Reading | None
    not_done: str


def evaluate(formula, decimals, first, second):
    """Inputs are exact Readings, or None for a line recorded as not done.

    Inputs have at most 18 digits. A product fits in 36. A ratio of two such integers
    has at most 18 whole digits and, unless exactly halfway, differs from a rounding
    midpoint by at least 1 / (2 * 10**6 * 10**18). 54 significant digits therefore
    suffice to decide the final rounding even for the closest ratio. Use a fresh
    context so an unrelated caller's precision and rounding cannot change the answer.
    """
    if first is None or second is None:
        return Outcome(None, NOT_DONE)
    if first.qualifier or second.qualifier:
        return Outcome(None, QUALIFIED)
    if not isinstance(first.number, Decimal) or not isinstance(second.number, Decimal):
        raise TypeError("Calculation inputs must be Decimals.")
    operation = formula["operation"]
    if operation == Operation.RATIO and second.number.is_zero():
        return Outcome(None, ZERO)
    with localcontext(Context(prec=3 * (WHOLE_DIGITS + DECIMAL_PLACES))):
        exact = OPERATIONS[operation](first.number, second.number)
        result = exact.quantize(
            Decimal(1).scaleb(-decimals), rounding=ROUNDING[formula["rounding"]]
        )
    if result.adjusted() >= WHOLE_DIGITS:
        return Outcome(None, OVERFLOW)
    if result.is_zero():
        result = result.copy_abs()
    return Outcome(Reading(format(result, "f"), "", result), "")


def descendants(components, changed_ids):
    """Affected ordered components, once each, with every input before its dependants.

    Pass the components of the locked order's frozen revision and the ids of the
    components being changed. Print order and the live catalog play no part here.
    """
    formulas = {line.component_id: line for line in components if line.calculation}
    if not formulas:
        return []
    graph = TopologicalSorter({pk: inputs(line.calculation) for pk, line in formulas.items()})
    changed = set(changed_ids)
    affected = []
    for pk in graph.static_order():
        if pk in formulas and changed.intersection(inputs(formulas[pk].calculation)):
            changed.add(pk)
            affected.append(formulas[pk])
    return affected


def recalculated(components, changed, saved):
    """Use only changed readings and already saved results, including rounded ties."""
    affected = descendants(components, changed)
    if not affected:
        return
    available = {
        pk: None if row.is_not_done else Reading(row.value_text, row.qualifier, row.value_decimal)
        for pk, row in saved.items()
        if row.kind == ResultKind.NUMERIC
    }
    available.update(changed)
    for line in affected:
        first, second = inputs(line.calculation)
        if first not in available or second not in available:
            continue
        answer = evaluate(line.calculation, line.decimals, available[first], available[second])
        available[line.component_id] = answer.reading
        yield line, answer


def _copy(row, code):
    return {
        "component": row.component_id,
        "code": code,
        "result": row.pk,
        "revision": row.revision,
        "value": row.value_text,
        "unit": row.unit_symbol,
        "not_done": row.not_done_reason,
        "is_demo": row.is_demo,
    }


def snapshot(line, saved, codes):
    """Called after both input revisions have been written, in the same transaction."""
    return {
        "version": VERSION,
        "formula": line.calculation,
        "decimals": line.decimals,
        "inputs": [_copy(saved[pk], codes[pk]) for pk in inputs(line.calculation)],
    }


def replay(copy):
    if copy["version"] != VERSION:
        raise ValueError("Unknown calculation version.")
    first, second = (
        None if row["not_done"] else read_number(row["value"], decimals=DECIMAL_PLACES)
        for row in copy["inputs"]
    )
    return evaluate(copy["formula"], copy["decimals"], first, second)
