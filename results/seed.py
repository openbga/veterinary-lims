"""Demonstration seed for results (core.seeding runs it after the accessions seed), written through
results.services as the demonstration's technologist, with a change by its supervisor.

Records, once, when the orders seed placed its example orders in this run and no result exists:

- the practice's dog's chemistry profile, complete: glucose with no reference interval for dogs,
  urea nitrogen within its interval, creatinine high, total protein low, alanine aminotransferase
  `<10` (below what is measured and not flagged: it may lie within the interval), alkaline
  phosphatase within, albumin typed 31 and changed to 3.1 with a reason, potassium not done with a
  reason, and a comment;
- its heartworm antigen, negative, complete;
- the STAT cat's complete blood count, in progress: white cells high and hematocrit low, the rest
  still to enter;
- its urinalysis is left ordered, so the worklist has an order still to start.

Every value is invented and saved as a demonstration value (`is_demo`): each page that shows one
says so. Each number states the unit it is written in; a line whose unit in the laboratory's
catalog reads otherwise is left out rather than saved in the wrong unit. Each order's results are
saved in their own savepoint and stand or fall alone; what the laboratory's configuration refuses
is left out and counted. Flags come from the reference intervals the catalog's seed kept, so they
show once those exist.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from accessions.order_models import OrderedTest, OrderStatus
from accounts.models import User
from catalog.models import ChoiceValue, Unit
from catalog.revisions import revision_components

from .models import Result
from .services import Line, ShownClaim, complete_order, save_results

ENTRANT = "demo_technologist"
REVIEWER_OF_TYPING = "demo_supervisor"
COMMENT = "Demonstration seed: mild lipemia; values are reported as measured."
NOT_DONE = "Demonstration seed: the sample was hemolysed, so potassium is not reported."
CHANGED = (
    "Demonstration seed: the decimal point was missed when typed; corrected against the "
    "analyser's printout."
)

# (test code, specimen type code, values by component code, complete); a value is
# (text as typed, unit symbol it is written in or None), ("choice", value code) or
# ("not done", reason).
EXAMPLES = (
    (
        "CHEM",
        "SERUM",
        {
            "GLU": ("104", "mg/dL"),
            "BUN": ("18", "mg/dL"),
            "CREA": ("2.3", "mg/dL"),
            "ALT": ("<10", "U/L"),
            "ALP": ("62", "U/L"),
            "TP": ("5.0", "g/dL"),
            "ALB": ("31", "g/dL"),
            "K": ("not done", NOT_DONE),
        },
        True,
    ),
    ("HW-AG", "SERUM", {"HW-AG": ("choice", "NEG")}, True),
    ("CBC", "WB-EDTA", {"WBC": ("21.40", "×10³/µL"), "HCT": ("24.0", "%")}, False),
)
# The change made after the first entry: (test code, component code, new text).
CHANGE = ("CHEM", "ALB", "3.1")


def _claim(order):
    lines = revision_components(order.test_revision)
    unit_ids = [line.unit_id for line in lines if line.unit_id]
    list_ids = [line.choice_list_id for line in lines if line.choice_list_id]
    return ShownClaim(
        units=dict(Unit.objects.filter(pk__in=unit_ids).values_list("pk", "revision")),
        values=dict(
            ChoiceValue.objects.filter(choice_list_id__in=list_ids).values_list("pk", "revision")
        ),
    )


def _lines(order, values):
    """The service's lines for `values`, and how many were left out (a line the revision does not
    list, a unit that reads otherwise, a choice value the list does not have)."""
    by_code = {line.code: line for line in revision_components(order.test_revision)}
    symbols = dict(Unit.objects.values_list("pk", "symbol"))
    lines, left_out = {}, 0
    for code, (first, second) in values.items():
        line = by_code.get(code)
        if line is None:
            left_out += 1
        elif first == "not done":
            lines[line.component_id] = Line(not_done=second)
        elif first == "choice":
            value = ChoiceValue.objects.filter(
                choice_list_id=line.choice_list_id, code=second, is_active=True
            ).first()
            if value is None:
                left_out += 1
            else:
                lines[line.component_id] = Line(value=value.pk)
        elif symbols.get(line.unit_id) != second:
            left_out += 1  # the number is written in another unit than the line now reads
        else:
            lines[line.component_id] = Line(value=first)
    return lines, left_out


def _example_order(test_code, type_code):
    return (
        OrderedTest.objects.filter(
            test__code=test_code,
            specimen__specimen_type__code=type_code,
            status=OrderStatus.ORDERED,
        )
        .select_related("test_revision")
        .order_by("pk")
        .first()
    )


def _enter(actor, order, values, complete):
    lines, left_out = _lines(order, values)
    if not lines:
        return left_out + 1
    try:
        with transaction.atomic():
            save_results(
                actor=actor,
                order_id=order.pk,
                expected_revision=order.revision,
                lines=lines,
                shown=_claim(order),
                comment=COMMENT if order.test_code == "CHEM" else None,
                demo=True,
            )
            if complete and not left_out:
                complete_order(
                    actor=actor,
                    order_id=order.pk,
                    expected_revision=OrderedTest.objects.get(pk=order.pk).revision,
                )
    except ValidationError:
        return left_out + 1
    return left_out


def _change(actor):
    test_code, component_code, text = CHANGE
    result = (
        Result.objects.filter(order__test__code=test_code, component__code=component_code)
        .select_related("order__test_revision")
        .first()
    )
    if result is None:
        return 1
    order = result.order
    try:
        with transaction.atomic():
            save_results(
                actor=actor,
                order_id=order.pk,
                expected_revision=order.revision,
                lines={result.component_id: Line(value=text)},
                shown=_claim(order),
                reason=CHANGED,
                demo=True,
            )
    except ValidationError:
        return 1
    return 0


def seed_setup(ctx):
    """Results have no configuration of their own."""


def seed_records(ctx):
    if Result.objects.exists():
        return
    entrant = User.objects.filter(username=ENTRANT).first()
    supervisor = User.objects.filter(username=REVIEWER_OF_TYPING).first()
    found = [(_example_order(test, kind), values, done) for test, kind, values, done in EXAMPLES]
    if entrant is None or supervisor is None or all(order is None for order, *_ in found):
        return
    left_out = 0
    for order, values, done in found:
        if order is None:
            left_out += 1
            continue
        left_out += _enter(entrant, order, values, done)
    left_out += _change(supervisor)
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example result{'s' if left_out != 1 else ''} whose order, line "
            "or unit is missing or differs, or which the laboratory's configuration refuses."
        )
