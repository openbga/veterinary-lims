"""Demonstration seed for results (core.seeding runs it after the accessions seed), written through
results.services as the demonstration's technologist, with a change by its supervisor.

Records, once, on the seed's own example orders only: those on the accessions of organizations
the clients seed created in this run (ctx.created), which only the accessions and orders seeds of
this run can have placed. An order someone else placed is never entered, whatever its codes.
Nothing is added when no result exists yet but this run created no organizations (an upgraded
demonstration keeps its orders as they are).

- the practice's dog's chemistry profile, complete: glucose and urea nitrogen within their
  intervals, creatinine high, total protein low, alanine aminotransferase `<10` (below what is
  measured and not flagged: it may lie within the interval), alkaline phosphatase within, albumin
  typed 31 and changed to 3.1 with a reason, potassium not done with a reason, and a comment;
- its heartworm antigen, negative, complete;
- the STAT cat's complete blood count, in progress: white cells high and hematocrit low, the rest
  still to enter;
- its urinalysis, in progress: specific gravity entered, for which no reference interval matches
  (the catalog keeps none for urine), the dipstick, pH and sediment lines still to enter.

Then the independent review's examples (results.review_seed): the chemistry profile accepted, the
heartworm antigen waiting for review, the blood count completed and returned to the technologist.

Every value is invented and saved as a demonstration value (`is_demo`): each page that shows one
says so. Each number states the unit it is written in, and is saved in that unit or not at all:
the claim the save is checked against is taken from the very unit rows the symbol was checked on
(and the choice values from the rows read), so a unit corrected meanwhile refuses the save. Each
example (its values, comment, change and completion) is saved in its own savepoint and stands or
falls whole; one with a line missing, a unit that reads otherwise or anything the laboratory's
configuration refuses is left out and counted. Flags come from the reference intervals the
catalog's seed keeps (catalog.demo_intervals), which has one for every number of the chemistry
profile and blood count and none for the urinalysis.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.order_models import OrderedTest, OrderStatus
from accounts.models import User
from catalog.models import ChoiceValue, Unit
from catalog.revisions import revision_components

from .models import Result
from .services import Line, ShownClaim, complete_order, save_comment, save_results

ENTRANT = "demo_technologist"
REVIEWER_OF_TYPING = "demo_supervisor"
COMMENT = "Demonstration seed: mild lipemia; values are reported as measured."
NOT_DONE = "Demonstration seed: the sample was hemolysed, so potassium is not reported."
CHANGED = (
    "Demonstration seed: the decimal point was missed when typed; corrected against the "
    "analyser's printout."
)

# (test code, specimen type code, values by component code, complete, change); a value is
# (text as typed, unit symbol it is written in or None), ("choice", value code) or
# ("not done", reason); a change is (component code, (new text, unit symbol)), made after the
# entry by the supervisor with CHANGED as its reason.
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
        ("ALB", ("3.1", "g/dL")),
    ),
    ("HW-AG", "SERUM", {"HW-AG": ("choice", "NEG")}, True, None),
    ("CBC", "WB-EDTA", {"WBC": ("21.40", "×10³/µL"), "HCT": ("24.0", "%")}, False, None),
    ("UA", "URINE", {"USG": ("1.025", None)}, False, None),
)


class _LeftOut(Exception):
    """An example's line is missing or reads otherwise: the example is left out whole."""


def _lines(order, values):
    """The service's lines for `values` and the claim they are saved with, read together: each
    number's unit row is read once, its symbol checked against the example's and its revision
    claimed from that same row; each chosen value likewise. _LeftOut when a line is not on the
    order's revision, its unit reads otherwise, or the list has no such active value."""
    by_code = {line.code: line for line in revision_components(order.test_revision)}
    unit_ids = {line.unit_id for line in by_code.values() if line.unit_id}
    units = {unit.pk: unit for unit in Unit.objects.filter(pk__in=unit_ids)}
    lines, claim_units, claim_values = {}, {}, {}
    for code, (first, second) in values.items():
        line = by_code.get(code)
        if line is None:
            raise _LeftOut
        if first == "not done":
            lines[line.component_id] = Line(not_done=second)
        elif first == "choice":
            value = ChoiceValue.objects.filter(
                choice_list_id=line.choice_list_id, code=second, is_active=True
            ).first()
            if value is None:
                raise _LeftOut
            lines[line.component_id] = Line(value=value.pk)
            claim_values[value.pk] = value.revision
        else:
            unit = units.get(line.unit_id)
            if (unit.symbol if unit else None) != second:
                raise _LeftOut  # the number is written in another unit than the line reads
            lines[line.component_id] = Line(value=first)
            if unit is not None:
                claim_units[unit.pk] = unit.revision
    return lines, ShownClaim(units=claim_units, values=claim_values)


def _orders(ctx):
    """The example orders this run's seeds placed, still ordered: those on accessions of the
    organizations created in this run, by pk."""
    clients = (ctx.created.get("clients") or {}).values()
    return list(
        OrderedTest.objects.filter(
            accession__submitter_id__in=[client.pk for client in clients],
            status=OrderStatus.ORDERED,
        )
        .select_related("test_revision", "specimen__specimen_type")
        .order_by("pk")
    )


def _example_order(orders, test_code, type_code):
    return next(
        (
            order
            for order in orders
            if order.test_code == test_code and order.specimen.specimen_type.code == type_code
        ),
        None,
    )


def _enter(entrant, supervisor, order, values, complete, change):
    """Enter one example whole in its own savepoint: its values (and the comment on the chemistry
    profile), then its change, then its completion. False when any of it is left out."""
    try:
        with transaction.atomic():
            lines, shown = _lines(order, values)
            save_results(
                actor=entrant,
                order_id=order.pk,
                expected_revision=order.revision,
                lines=lines,
                shown=shown,
                demo=True,
            )
            if order.test_code == "CHEM":
                save_comment(actor=entrant, order_id=order.pk, expected_revision=0, text=COMMENT)
            if change is not None:
                code, value = change
                lines, shown = _lines(order, {code: value})
                save_results(
                    actor=supervisor,
                    order_id=order.pk,
                    expected_revision=OrderedTest.objects.get(pk=order.pk).revision,
                    lines=lines,
                    shown=shown,
                    reason=CHANGED,
                    demo=True,
                )
            if complete:
                complete_order(
                    actor=entrant,
                    order_id=order.pk,
                    expected_revision=OrderedTest.objects.get(pk=order.pk).revision,
                )
    except _LeftOut, ValidationError, PermissionDenied:
        return False
    return True


def seed_setup(ctx):
    """Results have no configuration of their own."""


def seed_records(ctx):
    if Result.objects.exists():
        return
    entrant = User.objects.filter(username=ENTRANT).first()
    supervisor = User.objects.filter(username=REVIEWER_OF_TYPING).first()
    orders = _orders(ctx)
    if entrant is None or supervisor is None or not orders:
        return
    left_out = 0
    for test, kind, values, complete, change in EXAMPLES:
        order = _example_order(orders, test, kind)
        if order is None or not _enter(entrant, supervisor, order, values, complete, change):
            left_out += 1
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example result{'s' if left_out != 1 else ''} whose order, line "
            "or unit is missing or differs, or which the laboratory's configuration refuses; "
            "each is left out whole."
        )
    # The independent review item's examples, on these orders (results.review_seed).
    from .calculation_seed import seed_calculation
    from .finding_seed import seed_findings
    from .narrative_seed import seed_narrative
    from .pathology_seed import seed_pathology
    from .review_seed import seed_reviews
    from .susceptibility_seed import seed_susceptibility
    from .titre_seed import seed_titre

    seed_reviews(ctx)
    seed_titre(ctx, supervisor=supervisor, entrant=entrant)
    seed_calculation(ctx, supervisor=supervisor, entrant=entrant)
    seed_findings(ctx, supervisor=supervisor, entrant=entrant)
    seed_susceptibility(ctx, supervisor=supervisor, entrant=entrant)
    seed_narrative(ctx, supervisor=supervisor, entrant=entrant)
    seed_pathology(ctx, supervisor=supervisor, entrant=entrant)
