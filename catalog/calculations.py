"""A numeric component's optional calculation, validated under its test's lock."""

from graphlib import CycleError, TopologicalSorter

from django.core.exceptions import ValidationError
from django.db.models import TextChoices

from .models import Component, ResultKind


class Operation(TextChoices):
    SUM = "sum", "Sum (+)"
    DIFFERENCE = "difference", "Difference (−)"
    PRODUCT = "product", "Product (×)"
    RATIO = "ratio", "Ratio (÷)"


class Rounding(TextChoices):
    HALF_EVEN = "half_even", "Half to even"
    HALF_UP = "half_up", "Half away from zero"


SYMBOL = {
    Operation.SUM: "+",
    Operation.DIFFERENCE: "−",
    Operation.PRODUCT: "×",
    Operation.RATIO: "÷",
}
INPUT = "Choose an active numeric component of this test."
UNITS = "For a sum or difference, both inputs and the result must have the same unit."
CYCLE = "A calculation cannot use its own result, even through another component."


def settings_for(*, kind, operation="", first_input=None, second_input=None, rounding=""):
    if operation == rounding == "" and first_input is None and second_input is None:
        return None
    if kind != ResultKind.NUMERIC:
        raise ValidationError({"operation": "Only a numeric result can be calculated."})
    errors = {}
    if operation not in Operation.values:
        errors["operation"] = "Choose how to calculate the result."
    if rounding not in Rounding.values:
        errors["rounding"] = "Choose how to round the result."
    first = first_input.pk if isinstance(first_input, Component) else first_input
    second = second_input.pk if isinstance(second_input, Component) else second_input
    for field, pk in (("first_input", first), ("second_input", second)):
        if type(pk) is not int or pk < 1:
            errors[field] = INPUT
    if errors:
        raise ValidationError(errors)
    return {"operation": operation, "first": first, "second": second, "rounding": rounding}


def form_settings(settings):
    if not settings:
        return {}
    return {
        "operation": settings["operation"],
        "first_input": settings["first"],
        "second_input": settings["second"],
        "rounding": settings["rounding"],
    }


def inputs(settings):
    return settings["first"], settings["second"]


def check_change(test, changed):
    """Check the graph when a formula, an input's unit or its active status changes.

    Every component writer holds the test lock, so no further locks are necessary. A retired
    calculation can keep its old inputs even after they too are retired.
    """
    lines = {line.pk: line for line in test.components.filter(kind=ResultKind.NUMERIC)}
    previous = lines.get(changed.pk)
    lines[changed.pk] = changed
    graph = TopologicalSorter()
    for pk, line in lines.items():
        settings = line.calculation
        if not settings:
            continue
        if not line.is_active and (
            line != changed or (previous and previous.calculation == settings)
        ):
            continue
        pair = inputs(settings)
        for field, source in zip(("first_input", "second_input"), pair, strict=True):
            if source not in lines or not lines[source].is_active:
                if line == changed:
                    raise ValidationError({field: INPUT})
                raise ValidationError(
                    {"is_active": f"{line.code} uses this component. Change or retire it first."}
                )
            if settings["operation"] in (Operation.SUM, Operation.DIFFERENCE):
                if lines[source].unit_id != line.unit_id:
                    raise ValidationError({"unit": f"{line.code}. {UNITS}"})
        graph.add(pk, *pair)
    try:
        graph.prepare()
    except CycleError:
        raise ValidationError({"first_input": CYCLE}) from None


def describe(settings, codes):
    if not settings:
        return ""
    first, second = inputs(settings)
    symbol = SYMBOL[settings["operation"]]
    rounding = Rounding(settings["rounding"]).label
    return f"{codes[first]} {symbol} {codes[second]} · {rounding}"
