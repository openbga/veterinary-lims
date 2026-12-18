"""Demonstration seed for independent review (results.seed runs it after its example results),
written through results.services and results.reviews.

Records, once, on the results seed's own example orders of this run only (those on accessions of
the organizations the clients seed created in this run, ctx.created), never on an order someone
else placed:

- the practice's dog's chemistry profile, complete (entered by the technologist, one value
  changed by the supervisor), accepted by the demonstration's pathologist: reviewed and locked.
  The supervisor, who changed a value, could not have reviewed it;
- its heartworm antigen, complete, left waiting for review: the supervisor's and the
  pathologist's Waiting for your review;
- the STAT cat's complete blood count: its remaining lines entered by the technologist (red cells,
  hemoglobin and platelets low, mean cell volume within its interval, a film comment),
  marked complete, and returned to the technologist by the supervisor with a reason: the
  technologist's Returned to you.

Every value is invented and saved as a demonstration value; every reason starts "Demonstration
seed:". Each example stands or falls whole in its own savepoint; one whose order is missing or not
as the results seed left it, or which the laboratory's configuration refuses, is left out and
counted. Nothing is added when a review exists already.
"""

from contextlib import ExitStack

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.order_models import OrderedTest, OrderStatus
from accessions.registry import Registry
from accounts.models import User
from catalog.revisions import revision_components

from . import seed as results_seed
from .models import OrderComment, Review
from .reviews import ReviewClaim, received_of, review_order
from .services import Line, complete_order, save_results

# Later apps can illustrate a review-linked record around this example in its savepoint.
REVIEW_EXAMPLES = Registry()

ENTRANT = "demo_technologist"
SUPERVISOR = "demo_supervisor"
PATHOLOGIST = "demo_pathologist"
RETURNED = (
    "Demonstration seed: the platelet count reads low while the film notes platelet clumps; count "
    "again from the smear before the results are released."
)
# The complete blood count's lines the results seed leaves to enter, as results.seed writes them.
CBC_REST = {
    "RBC": ("5.10", "×10⁶/µL"),
    "HGB": ("7.9", "g/dL"),
    "MCV": ("47.0", "fL"),
    "PLT": ("95", "×10³/µL"),
    "FILM": ("text", "Demonstration seed: platelet clumps at the feathered edge."),
}


class _LeftOut(Exception):
    """An example's order is missing or not as the results seed left it."""


# The results seed's examples this seed reviews: (test code, specimen type code, status the
# results seed left it in).
EXAMPLES = {"CHEM": ("SERUM", OrderStatus.COMPLETE), "CBC": ("WB-EDTA", OrderStatus.IN_PROGRESS)}


def _orders(ctx):
    """The results seed's example orders of this run by test code: on accessions of the
    organizations created in this run, of the example's specimen type and in the state the
    results seed left it, the first placed."""
    clients = (ctx.created.get("clients") or {}).values()
    found = {}
    for order in (
        OrderedTest.objects.filter(accession__submitter_id__in=[client.pk for client in clients])
        .select_related("test_revision", "specimen__specimen_type")
        .order_by("pk")
    ):
        kind, status = EXAMPLES.get(order.test_code, (None, None))
        if order.specimen.specimen_type.code == kind and order.status == status:
            found.setdefault(order.test_code, order)
    return found


def _shown(order_id):
    """What a review page drawn now claims, read now."""
    order = OrderedTest.objects.select_related("accession", "specimen").get(pk=order_id)
    comment = OrderComment.objects.filter(order_id=order_id).first()
    return order, ReviewClaim(
        accession=order.accession.revision,
        specimen=order.specimen.revision,
        received=received_of(order.specimen).revision,
        comment=comment.revision if comment is not None else 0,
    )


def _review(actor, order_id, decision, reason=""):
    order, shown = _shown(order_id)
    if order.status != OrderStatus.COMPLETE:
        raise _LeftOut
    review_order(
        actor=actor,
        order_id=order.pk,
        expected_revision=order.revision,
        shown=shown,
        decision=decision,
        reason=reason,
    )


def _accept_chemistry(ctx, order, pathologist):
    with ExitStack() as examples:
        for example in REVIEW_EXAMPLES.values():
            examples.enter_context(example(ctx, order))
        _review(pathologist, order.pk, "accepted")


def _return_blood_count(order, entrant, supervisor):
    if order.status != OrderStatus.IN_PROGRESS:
        raise _LeftOut
    text = {code: value for code, (kind, value) in CBC_REST.items() if kind == "text"}
    numbers = {code: value for code, value in CBC_REST.items() if code not in text}
    # The results seed's reading of each number's unit and of the claim it is saved with.
    lines, shown = results_seed._lines(order, numbers)
    by_code = {line.code: line for line in revision_components(order.test_revision)}
    for code, value in text.items():
        if code not in by_code:
            raise _LeftOut
        lines[by_code[code].component_id] = Line(value=value)
    save_results(
        actor=entrant,
        order_id=order.pk,
        expected_revision=OrderedTest.objects.get(pk=order.pk).revision,
        lines=lines,
        shown=shown,
        demo=True,
    )
    complete_order(
        actor=entrant,
        order_id=order.pk,
        expected_revision=OrderedTest.objects.get(pk=order.pk).revision,
    )
    _review(supervisor, order.pk, "returned", RETURNED)


def seed_reviews(ctx):
    """The review examples, each in its own savepoint. Returns how many were left out."""
    if Review.objects.exists():
        return 0
    accounts = {
        account.username: account
        for account in User.objects.filter(username__in=(ENTRANT, SUPERVISOR, PATHOLOGIST))
    }
    if len(accounts) < 3:
        return 0
    orders = _orders(ctx)
    if not orders:
        return 0
    examples = (
        ("CHEM", lambda order: _accept_chemistry(ctx, order, accounts[PATHOLOGIST])),
        (
            "CBC",
            lambda order: _return_blood_count(order, accounts[ENTRANT], accounts[SUPERVISOR]),
        ),
    )
    left_out = 0
    for code, make in examples:
        order = orders.get(code)
        try:
            if order is None:
                raise _LeftOut
            with transaction.atomic():
                make(order)
        except _LeftOut, results_seed._LeftOut, ValidationError, PermissionDenied:
            left_out += 1
    if left_out and ctx.stdout is not None:
        ctx.stdout.write(
            f"Left out {left_out} example review{'s' if left_out != 1 else ''} whose order is "
            "missing or not as the results seed left it, or which the laboratory's configuration "
            "refuses; each is left out whole."
        )
    return left_out
