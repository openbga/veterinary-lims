"""The database's rules of independent review (results migration 0004) against raw SQL that
bypasses the services: reviews and completions kept as written and numbered without a gap, a
review only of a complete order at its revision and never by an author of a value, an order
reviewed only through a review that accepts it, a review moving its order on at commit, and a
reviewed order, its results, their revisions and its comment locked. Each test commits, so the
deferred checks run."""

import pytest
from django.db import DatabaseError, connection, transaction

from accessions.order_models import OrderedTest, OrderStatus
from results.models import OrderComment, OrderCompletion, Result, Review
from results.tests.conftest import review, write_comment

pytestmark = pytest.mark.django_db(transaction=True)

RETURN_WHY = "Synthetic reason: the glucose reads low against the sample's age."


def sql(statement, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


def refused(statement, params=(), match=""):
    with pytest.raises(DatabaseError) as exc:
        sql(statement, params)
    assert match in str(exc.value), str(exc.value)


INSERT_REVIEW = (
    "INSERT INTO results_review (order_id, number, decision, reason, order_revision, "
    "reviewed_at, reviewed_by_id) VALUES (%s, %s, %s, %s, %s, now(), %s)"
)


@pytest.fixture
def done(order, complete_order_of):
    """The order entered whole by the technologist and marked complete."""
    return complete_order_of(order)


@pytest.fixture
def reviewed(done, reviewer):
    review(reviewer, done)
    return OrderedTest.objects.get(pk=done.pk)


def test_a_review_is_kept_as_written(reviewed):
    row = Review.objects.get(order=reviewed)
    refused("UPDATE results_review SET reason = 'x' WHERE id = %s", [row.pk], "kept as it was")
    refused("DELETE FROM results_review WHERE id = %s", [row.pk], "kept as it was")


def test_a_completion_is_kept_as_written(done):
    row = OrderCompletion.objects.get(order=done)
    refused(
        "UPDATE results_ordercompletion SET completed_at = now() WHERE id = %s",
        [row.pk],
        "kept as it was",
    )
    refused("DELETE FROM results_ordercompletion WHERE id = %s", [row.pk], "kept as it was")


def test_a_review_by_an_author_of_a_value_is_refused(done, tech):
    refused(
        INSERT_REVIEW,
        [done.pk, 1, "returned", RETURN_WHY, done.revision, tech.pk],
        "entered or changed a value",
    )


def test_a_review_of_an_order_that_is_not_complete_is_refused(order, tech, reviewer):
    from results.tests.conftest import enter

    enter(tech, order, {"ALB": "31.5"})
    current = OrderedTest.objects.get(pk=order.pk)
    refused(
        INSERT_REVIEW,
        [order.pk, 1, "returned", RETURN_WHY, current.revision, reviewer.pk],
        "complete order",
    )


def test_a_review_names_the_revision_it_was_decided_on(done, reviewer):
    refused(
        INSERT_REVIEW,
        [done.pk, 1, "returned", RETURN_WHY, done.revision - 1, reviewer.pk],
        "revision of the order",
    )


def test_reviews_are_numbered_without_a_gap(done, reviewer):
    refused(
        INSERT_REVIEW + "; UPDATE accessions_orderedtest SET status = 'in_progress', "
        "revision = revision + 1 WHERE id = %s",
        [done.pk, 2, "returned", RETURN_WHY, done.revision, reviewer.pk, done.pk],
        "without a gap",
    )


def test_a_review_that_does_not_move_its_order_is_refused_at_commit(done, reviewer):
    refused(
        INSERT_REVIEW,
        [done.pk, 1, "accepted", "", done.revision, reviewer.pk],
        "moves its order on",
    )
    refused(
        INSERT_REVIEW,
        [done.pk, 1, "returned", RETURN_WHY, done.revision, reviewer.pk],
        "moves its order on",
    )


def test_a_return_by_raw_sql_that_moves_its_order_is_kept(done, reviewer):
    sql(
        INSERT_REVIEW + "; UPDATE accessions_orderedtest SET status = 'in_progress', "
        "revision = revision + 1 WHERE id = %s",
        [done.pk, 1, "returned", RETURN_WHY, done.revision, reviewer.pk, done.pk],
    )
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.IN_PROGRESS


def test_an_order_is_reviewed_only_through_a_review_that_accepts_it(done, reviewer):
    refused(
        "UPDATE accessions_orderedtest SET status = 'reviewed', revision = revision + 1 "
        "WHERE id = %s",
        [done.pk],
        "reviewed only by a review",
    )
    # An acceptance whose order does not take the next revision.
    refused(
        INSERT_REVIEW + "; UPDATE accessions_orderedtest SET status = 'reviewed', "
        "revision = revision + 2 WHERE id = %s",
        [done.pk, 1, "accepted", "", done.revision, reviewer.pk, done.pk],
        "reviewed only by a review",
    )


def test_a_reviewed_order_is_kept_as_it_was_reviewed(reviewed):
    for change in (
        "status = 'complete'",
        "status = 'in_progress'",
        "revision = revision + 1",
        "priority = 'stat'",
    ):
        refused(
            f"UPDATE accessions_orderedtest SET {change} WHERE id = %s",
            [reviewed.pk],
            "kept as it was reviewed",
        )


def test_a_reviewed_order_s_results_and_comment_are_locked(reviewed, tech):
    line = Result.objects.filter(order=reviewed).order_by("pk").first()
    refused(
        "UPDATE results_result SET revision = revision + 1 WHERE id = %s",
        [line.pk],
        "This order is reviewed",
    )
    refused(
        "INSERT INTO results_ordercomment (order_id, text, revision, written_at, written_by_id) "
        "VALUES (%s, 'x', 1, now(), %s)",
        [reviewed.pk, tech.pk],
        "This order is reviewed",
    )


def test_a_reviewed_order_s_comment_is_locked(done, reviewer, tech):
    write_comment(tech, done, "Synthetic comment before review.")
    review(reviewer, done)
    comment = OrderComment.objects.get(order=done)
    refused(
        "UPDATE results_ordercomment SET text = 'y', revision = revision + 1 WHERE id = %s",
        [comment.pk],
        "This order is reviewed",
    )


def test_a_completion_of_an_order_that_is_not_complete_is_refused(order, tech):
    refused(
        "INSERT INTO results_ordercompletion (order_id, number, completed_at, completed_by_id) "
        "VALUES (%s, 1, now(), %s)",
        [order.pk, tech.pk],
        "complete order",
    )


def test_the_rules_refuse_a_stricter_isolation(done, reviewer):
    with pytest.raises(DatabaseError) as exc:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            cursor.execute(INSERT_REVIEW, [done.pk, 1, "accepted", "", done.revision, reviewer.pk])
    assert "READ COMMITTED" in str(exc.value)
