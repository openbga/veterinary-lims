"""Independent review of a complete order's results: accept it, which locks its results, or return
it to the entrant with a reason.

Who reviews. A person with a staff role who holds the capability Can review and release results
(results.permissions.require_reviewer), decided on the acting account as this change holds it
(accounts.acting.holding: its roles and grants are held until the change commits, so a removal
waits for it). Never someone who entered or changed any value of the order: the authors of every
revision of its results, the first entries included (results.selectors.value_authors), read under
the order's lock, so a value saved by the reviewer while the page was open is seen. The comment is
not a value: writing it does not stop its writer reviewing.

What the page showed. The review form carries the order's revision as drawn (every save of
results, the completion, a review and a return take a new one) and a claim of the other records it
showed whose meaning the decision depends on: the accession's revision (the animal's species, sex,
breed and age as copied, and the collection day), the specimen's (its type), the received
specimen's it was made from (its own collection day; the specimen itself when it was received)
and the comment's (0 before the first). Each is compared under its lock: a decision taken on
anything that changed since is refused and nothing is saved. Every error is gathered and said
together.

Lock order, the same as results.services' (steps 1 to 5), so a review never waits in a cycle with
an entry, a comment, a completion, a cancellation or a correction:

1. the acting account (accounts.acting.holding), then the shared result hold lock;
2. the order's accession FOR UPDATE;
3. the order's specimen FOR SHARE;
4. the order FOR UPDATE;
5. the order's comment FOR SHARE. Its results are read, not locked: every writer of a result
   holds the order's row (the service FOR UPDATE, any other path FOR SHARE through the database's
   rule, results migration 0004), so none runs beside this.
6. any policy an installed app needs to hold for an acceptance. Its callback runs after
   the status change under the same locks, before the review commits.

Accepting moves the order from complete to reviewed and returning it back to in progress, each
with its next revision and an audit event; the accession's status follows its orders
(accessions.orders.follow_orders). The Review row (results.review_models) keeps who, when, the
decision, the reason and the order's revision decided on; the database checks it again
(migration 0004). A returned order is entered and marked complete again by an entrant, and then
waits for review again.

Arguments are typed at this boundary: the actor an account, the order its whole-number id or the
record, the revision a whole number, `shown` a ReviewClaim, the decision one of Decision's values
and the reason a string PostgreSQL can store. The reason is narrative: the history keeps it as
written, and its help asks staff not to repeat a person's details there.
"""

from contextlib import ExitStack, contextmanager
from typing import NamedTuple

from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from accessions.order_models import OrderedTest, OrderStatus
from accessions.registry import Registry
from accounts.acting import holding
from authorizations.permissions import require_evidence
from jobs.locks import share_lock

from . import order_images, signout, sources
from .models import OrderComment
from .permissions import require_reviewer
from .review_models import Decision, Review
from .selectors import value_authors
from .services import (
    REVIEWED,
    _add,
    _key,
    _locked_order,
    _move_status,
    _optional_text,
    _require_read_committed,
    _whole,
)

# Installed apps may hold their policy before dating an acceptance, then record its facts.
BEFORE_ACCEPTANCE = Registry()
ACCEPTED = Registry()


def database_time():
    """Read the shared clock after waiting for other writers to commit."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT clock_timestamp()")
        return cursor.fetchone()[0]


# A later app may withhold results from both review and release. Readers ask
# the same question as writers, without taking the writers' transaction locks.
RESULT_HOLDS = Registry()
ON_HOLD = "These results are on hold. Ask a laboratory supervisor before reviewing them."


@contextmanager
def guard_results(message):
    """After holding the actor, before locking any accession, order or recipient."""
    with ExitStack() as stack:
        for provider in RESULT_HOLDS.values():
            stack.enter_context(provider.guard(message))
        yield


def on_hold(order_ids, *, locked=False):
    """Decision writers recheck the time after waiting for their locks."""
    return any(provider.blocked(order_ids, locked=locked) for provider in RESULT_HOLDS.values())


ALREADY_REVIEWED = "This order is reviewed already: its results change only through an amendment."
NOT_COMPLETE = (
    "This order is not complete: it is reviewed once every line has a value or the reason it was "
    "not done and an entrant has marked it complete."
)
AUTHOR = (
    "You entered or changed a value of this order, so someone else reviews it. Nothing was saved."
)
ORDER_CHANGED = (
    "This order changed since the page was shown: its results, its status or its review. Check "
    "it and review it again; nothing was saved."
)
ACCESSION_CHANGED = (
    "The accession was corrected since the page was shown: the animal or the collection day may "
    "read otherwise. Check them and review again; nothing was saved."
)
SPECIMEN_CHANGED = (
    "The specimen was corrected since the page was shown. Check it and review again; nothing was "
    "saved."
)
COMMENT_CHANGED = (
    "The comment was changed since the page was shown; it now reads as shown. Check it and review "
    "again; nothing was saved."
)
SHOWN_MISSING = "Reload the page: it did not say what it showed."
DECISION_NEEDED = "Choose whether to accept the results or return them to the entrant."
RETURN_REASON_NEEDED = "Say why the order is returned to the entrant."
ACCEPT_REASON_UNUSED = (
    "A reason is only for returning the order: leave it empty to accept the results."
)


class ReviewClaim(NamedTuple):
    """What a review page showed besides the order's revision: the revisions of the accession,
    the order's specimen, the received specimen it was made from (itself when it was received:
    its collection day is the one the page shows, accessions.specimen_models.Specimen.
    collection_date) and the comment (0: no comment)."""

    accession: int
    specimen: int
    received: int
    comment: int


def received_of(specimen):
    """The received specimen `specimen` was made from, through its parents (itself when it was
    received). A specimen's parent never changes, and every change to a specimen holds its
    accession's lock, which a review holds."""
    while specimen.parent_id is not None:
        specimen = specimen.parent
    return specimen


class Reviewed(NamedTuple):
    order: object  # the OrderedTest as the decision left it
    review: Review


def _held(actor):
    if not isinstance(actor, get_user_model()):
        raise PermissionDenied("Your role does not permit this action.")
    require_reviewer(actor)
    return actor


def _claim(shown):
    if not isinstance(shown, ReviewClaim) or any(type(value) is not int for value in shown):
        raise ValidationError(SHOWN_MISSING)
    return shown


def _decision(decision):
    if not isinstance(decision, str):
        raise ValidationError({"decision": DECISION_NEEDED})
    if decision not in Decision.values:
        raise ValidationError({"decision": DECISION_NEEDED})
    return decision


def refusal_of(order, *, reviewer_id, authors):
    """Why `order` (with its accession and specimen read along) cannot be reviewed by the account
    `reviewer_id` now, or None: decided the same way under the service's locks and in a page's
    reading. `authors`: the ids of the accounts that entered or changed a value of it."""
    from .services import closure

    closed = closure(order)
    if closed == REVIEWED:
        return ALREADY_REVIEWED
    if closed is not None:
        return closed
    if order.status != OrderStatus.COMPLETE:
        return NOT_COMPLETE
    held = sources.source_of(order).unreviewable
    if held:
        return held
    if reviewer_id in authors:
        return AUTHOR
    if on_hold([order.pk]):
        return ON_HOLD
    return None


def claim_changes(order, comment, shown):
    """What a review page's claim (`shown`, a ReviewClaim) says that the order's accession,
    specimen and comment, as read now, contradict: a list of messages."""
    changed = []
    if shown.accession != order.accession.revision:
        changed.append(ACCESSION_CHANGED)
    if (
        shown.specimen != order.specimen.revision
        or shown.received != received_of(order.specimen).revision
    ):
        changed.append(SPECIMEN_CHANGED)
    if shown.comment != (comment.revision if comment is not None else 0):
        changed.append(COMMENT_CHANGED)
    return changed


def review_order(
    *, actor, order_id, expected_revision, shown, decision, reason="", signing_request=None
):
    """Accept the results of a complete order (`decision` "accepted"), which makes it reviewed and
    locks them, or return it to the entrant ("returned") with `reason`, which puts it back in
    progress. Refused, with nothing saved, when the actor may not review, entered or changed a
    value of the order, or the order, its accession, specimen or comment changed since the page
    (`expected_revision`, `shown`) was drawn. Returns Reviewed."""
    _held(actor)  # who asks, before anything is locked
    order_id = _key(order_id, "order", OrderedTest)
    expected_revision = _whole(expected_revision, "expected_revision")
    shown = _claim(shown)
    decision = _decision(decision)
    errors = {}  # every error is gathered and said together
    reason = _optional_text(reason, "reason", errors)
    accepted = decision == Decision.ACCEPTED
    checked = None
    if accepted and signing_request is not None:
        checked = signout.confirm(actor, order_id, signing_request)
    with transaction.atomic(), holding(actor) as current, guard_results(ON_HOLD):
        current = _held(current)
        _require_read_committed()
        if checked is not None:
            signout.hold_signer(current)
        order = _locked_order(order_id, errors=errors)  # steps 2 to 4
        authorization = require_evidence(current, order, "review")
        found = OrderComment.objects.filter(order_id=order.pk).values_list("pk", flat=True)
        share_lock(OrderComment, list(found))  # step 5
        order_images.lock_files(order)
        comment = OrderComment.objects.filter(order_id=order.pk).first()
        if NON_FIELD_ERRORS in errors and REVIEWED in errors[NON_FIELD_ERRORS]:
            errors[NON_FIELD_ERRORS] = [
                ALREADY_REVIEWED if message == REVIEWED else message
                for message in errors[NON_FIELD_ERRORS]
            ]
        if order.revision != expected_revision:
            _add(errors, NON_FIELD_ERRORS, ORDER_CHANGED)
        for message in claim_changes(order, comment, shown):
            _add(errors, NON_FIELD_ERRORS, message)
        if order.status not in (OrderStatus.COMPLETE, OrderStatus.REVIEWED, OrderStatus.CANCELLED):
            _add(errors, NON_FIELD_ERRORS, NOT_COMPLETE)
        if order.result_source.recheck:
            _add(errors, NON_FIELD_ERRORS, order.result_source.recheck_message)
        if order.result_source.unreviewable:
            _add(errors, NON_FIELD_ERRORS, order.result_source.unreviewable)
        if current.pk in value_authors(order):
            _add(errors, NON_FIELD_ERRORS, AUTHOR)
        if on_hold([order.pk], locked=True):
            _add(errors, NON_FIELD_ERRORS, ON_HOLD)
        if decision == Decision.RETURNED and not reason:
            _add(errors, "reason", RETURN_REASON_NEEDED)
        if decision == Decision.ACCEPTED and reason:
            _add(errors, "reason", ACCEPT_REASON_UNUSED)
        if errors:
            raise ValidationError(errors)

        holds = BEFORE_ACCEPTANCE.values() if accepted else ()
        for hold in holds:
            hold()
        now = database_time() if holds else timezone.now()
        pathology = signout.required(order)
        signature = None
        if pathology and accepted:
            # The sign-off and the review share the time read after the acceptance holds.
            signature = signout.approve(
                current=current, order=order, comment=comment, checked=checked, at=now
            )
        elif checked is not None:
            raise ValidationError(signout.STALE)
        last = order.reviews.order_by("-number").values_list("number", flat=True).first()
        review = Review.objects.create(
            order=order,
            number=1 + (last or 0),
            decision=decision,
            reason=reason,
            order_revision=order.revision,
            image_manifest=order_images.manifest(order.pk) or None,
            reviewed_at=now,
            reviewed_by=current,
            sign_off=signature,
        )
        _move_status(
            order,
            OrderStatus.REVIEWED if accepted else OrderStatus.IN_PROGRESS,
            actor=current,
            action="orderedtest.reviewed" if accepted else "orderedtest.returned",
            cause=(
                f"{order.test_code} on {order.specimen.code} "
                f"{'reviewed' if accepted else 'returned to the entrant'}"
            ),
            reason="" if pathology else reason,
            more={
                "review": review.number,
                "reviewed_at": now.isoformat(),
                **({"sign_off": signature.pk} if signature else {}),
                **(
                    {"pool_membership": order.specimen.subject.pool.revisions.latest("number").pk}
                    if order.specimen.subject.is_pool
                    else {}
                ),
                **authorization,
            },
        )
        if accepted:
            for record in ACCEPTED.values():
                record(review)
        return Reviewed(order, review)
