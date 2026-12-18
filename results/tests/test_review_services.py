"""Independent review through results.reviews: who may review, accepting and returning, what a
review records, and what the review page's claim protects."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from accessions.order_models import OrderedTest, OrderStatus
from core.models import AuditEvent
from results import reviews
from results.models import Decision, OrderCompletion, Review
from results.review_selectors import (
    returned_figures,
    returned_orders,
    review_figures,
    review_queue,
)
from results.services import REVIEWED
from results.tests.conftest import (
    complete,
    enter,
    grant_review,
    review,
    review_claim,
    write_comment,
)

pytestmark = pytest.mark.django_db

RETURN_WHY = "Synthetic reason: the albumin reads high against the total protein."


def messages(exc):
    return [message for values in exc.value.message_dict.values() for message in values]


def test_accepting_a_complete_order_reviews_it_and_records_who_and_when(
    order, reviewer, complete_order_of
):
    complete_order_of(order)
    before = OrderedTest.objects.get(pk=order.pk).revision
    done = review(reviewer, order)
    stored = OrderedTest.objects.get(pk=order.pk)
    assert stored.status == OrderStatus.REVIEWED
    assert stored.revision == before + 1
    (row,) = Review.objects.filter(order=order)
    assert (row.number, row.decision, row.reason) == (1, Decision.ACCEPTED, "")
    assert row.reviewed_by == reviewer and row.order_revision == before
    assert done.review == row
    event = AuditEvent.objects.get(action="orderedtest.reviewed", object_id=str(order.pk))
    assert event.actor == reviewer
    assert event.after["status"] == "reviewed" and event.after["review"] == 1
    assert event.after["reviewed_at"] == row.reviewed_at.isoformat()


def test_a_reviewed_order_takes_no_more_results_comment_or_completion(
    order, reviewer, tech, complete_order_of
):
    complete_order_of(order)
    review(reviewer, order)
    with pytest.raises(ValidationError) as refused:
        enter(tech, order, {"ALB": "32.0"}, reason="Synthetic reason: typed again.")
    assert REVIEWED in messages(refused)
    with pytest.raises(ValidationError) as refused:
        write_comment(tech, order, "Synthetic comment after review.")
    assert REVIEWED in messages(refused)
    with pytest.raises(ValidationError) as refused:
        complete(tech, order)
    assert REVIEWED in refused.value.messages


def test_returning_needs_a_reason_and_puts_the_order_back_in_progress(
    order, reviewer, tech, complete_order_of
):
    complete_order_of(order)
    with pytest.raises(ValidationError) as refused:
        review(reviewer, order, "returned")
    assert refused.value.message_dict == {"reason": [reviews.RETURN_REASON_NEEDED]}
    review(reviewer, order, "returned", RETURN_WHY)
    stored = OrderedTest.objects.get(pk=order.pk)
    assert stored.status == OrderStatus.IN_PROGRESS
    event = AuditEvent.objects.get(action="orderedtest.returned", object_id=str(order.pk))
    assert event.reason == RETURN_WHY
    assert list(returned_orders(entrant=tech)) == [stored]
    assert not list(review_queue(reviewer))
    # The entrant changes a value with a reason and marks it complete again: it waits again.
    enter(tech, order, {"ALB": "28.0"}, reason="Synthetic reason: read again on the analyser.")
    complete(tech, order)
    assert not list(returned_orders(entrant=tech))
    assert [row.pk for row in review_queue(reviewer, mine=True)] == [order.pk]
    assert list(OrderCompletion.objects.filter(order=order).values_list("number", flat=True)) == [
        1,
        2,
    ]
    review(reviewer, order)
    assert list(Review.objects.filter(order=order).values_list("number", "decision")) == [
        (1, "returned"),
        (2, "accepted"),
    ]


def test_an_acceptance_takes_no_reason(order, reviewer, complete_order_of):
    complete_order_of(order)
    with pytest.raises(ValidationError) as refused:
        review(reviewer, order, "accepted", "Synthetic note.")
    assert refused.value.message_dict == {"reason": [reviews.ACCEPT_REASON_UNUSED]}
    assert not Review.objects.exists()


@pytest.mark.parametrize("changer", ["entrant", "corrector"])
def test_someone_who_entered_or_changed_a_value_never_reviews_it(
    authorize_review, order, tech, sup, reviewer, complete_order_of, changer
):
    if changer == "entrant":
        author = authorize_review(tech)
        complete_order_of(order, actor=author)
    else:
        complete_order_of(order)
        author = authorize_review(sup)
        enter(author, order, {"ALB": "30.0"}, reason="Synthetic reason: transcription.")
    with pytest.raises(ValidationError) as refused:
        review(author, order)
    assert reviews.AUTHOR in messages(refused)
    assert not Review.objects.exists()
    assert [row.pk for row in review_queue(author)] == [order.pk]
    assert review_queue(author).get().authored
    assert not list(review_queue(author, mine=True))
    review(reviewer, order)  # another person may


def test_writing_the_comment_is_not_entering_a_value(
    authorize_review, order, sup, complete_order_of
):
    complete_order_of(order)
    writer = authorize_review(sup)
    write_comment(writer, order, "Synthetic comment: mild lipemia.")
    review(writer, order)
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.REVIEWED


@pytest.mark.parametrize("status", ["ordered", "in_progress"])
def test_only_a_complete_order_is_reviewed(order, reviewer, tech, value, status):
    if status == "in_progress":
        enter(tech, order, {"ALB": "31.5"})
    with pytest.raises(ValidationError) as refused:
        review(reviewer, order)
    assert reviews.NOT_COMPLETE in messages(refused)


def test_a_reviewed_order_is_not_reviewed_again(order, reviewer, complete_order_of):
    complete_order_of(order)
    review(reviewer, order)
    with pytest.raises(ValidationError) as refused:
        review(reviewer, order)
    assert reviews.ALREADY_REVIEWED in messages(refused)


@pytest.mark.parametrize(
    "role", ["admin", "supervisor", "technologist", "pathologist", "client_services", "billing"]
)
def test_a_staff_role_without_the_capability_never_reviews(
    order, make_user, complete_order_of, role
):
    complete_order_of(order)
    with pytest.raises(PermissionDenied):
        review(make_user(f"no-{role}", role), order)
    assert not Review.objects.exists()


def test_the_capability_without_a_staff_role_never_reviews(order, make_user, complete_order_of):
    complete_order_of(order)
    with pytest.raises(PermissionDenied):
        review(grant_review(make_user("roleless")), order)


def test_a_page_drawn_before_a_change_of_the_values_is_refused(
    order, reviewer, tech, complete_order_of
):
    complete_order_of(order)
    drawn = OrderedTest.objects.get(pk=order.pk).revision
    enter(tech, order, {"ALB": "29.0"}, reason="Synthetic reason: read again.")
    with pytest.raises(ValidationError) as refused:
        review(reviewer, order, expected_revision=drawn)
    assert reviews.ORDER_CHANGED in messages(refused)
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE


def test_a_page_drawn_before_the_comment_changed_is_refused(
    order, reviewer, tech, complete_order_of
):
    complete_order_of(order)
    shown = review_claim(order)
    write_comment(tech, order, "Synthetic comment written while the page was open.")
    with pytest.raises(ValidationError) as refused:
        review(reviewer, order, shown=shown)
    assert reviews.COMMENT_CHANGED in messages(refused)
    assert not Review.objects.exists()


def test_figures_count_what_the_lists_show(order, reviewer, tech, complete_order_of):
    complete_order_of(order)
    figure = review_figures(reviewer)
    rows = list(review_queue(reviewer, mine=True))
    assert figure.count == len(rows) == 1
    assert figure.part == 0
    assert figure.oldest == rows[0].completed_at
    assert review_figures(tech).count == 0  # the entrant never reviews it
    review(reviewer, order, "returned", RETURN_WHY)
    figure = returned_figures(tech)
    rows = list(returned_orders(entrant=tech))
    assert figure.count == len(rows) == 1
    assert figure.oldest == rows[0].returned_at
    assert returned_figures(reviewer).count == 0


def test_a_completion_is_recorded_each_time(order, tech, complete_order_of):
    complete_order_of(order)
    (row,) = OrderCompletion.objects.filter(order=order)
    assert (row.number, row.completed_by) == (1, tech)
    event = AuditEvent.objects.get(action="orderedtest.completed", object_id=str(order.pk))
    assert event.after["completion"] == 1
    assert event.after["completed_at"] == row.completed_at.isoformat()


def test_arguments_are_typed(order, reviewer, complete_order_of):
    complete_order_of(order)
    current = OrderedTest.objects.get(pk=order.pk)
    base = {
        "actor": reviewer,
        "order_id": order.pk,
        "expected_revision": current.revision,
        "shown": review_claim(order),
        "decision": "accepted",
    }
    for name, wrong in (
        ("order_id", str(order.pk)),
        ("expected_revision", float(current.revision)),
        ("expected_revision", True),
        ("shown", (1, 1, 0)),
        ("decision", "maybe"),
        ("decision", None),
        ("reason", 5),
    ):
        with pytest.raises(ValidationError):
            reviews.review_order(**{**base, name: wrong})
    with pytest.raises(PermissionDenied):
        reviews.review_order(**{**base, "actor": None})
    assert not Review.objects.exists()
