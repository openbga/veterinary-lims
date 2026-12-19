"""Independent QA of independent review (reviewer `review-independent`, 2026-12-11): the author
rule over an order's whole history, the lock of a reviewed order and what stands under it, a
return and a second review, turnaround's first completion, the history, and audit payloads.
Synthetic data only."""

import json

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction

from accessions.order_models import OrderedTest, OrderStatus
from accessions.specimen_models import Specimen
from accessions.tests.order_fixtures import cancel, messages
from core.models import AuditEvent
from results import reviews, services
from results.models import OrderCompletion, Result, Review
from results.review_selectors import order_reviews, returned_orders, review_queue
from results.selectors import order_history
from results.tests.conftest import (
    FULL_PANEL,
    complete,
    enter,
    review,
    write_comment,
)

pytestmark = pytest.mark.django_db

WHY = "Synthetic reason: the glucose reads low for this sample."
CHANGE = "Synthetic reason: read again on the analyser."


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


@pytest.fixture
def holder(authorize_review, make_result_user):
    """Make an account with these roles that holds the review capability."""

    def make(name, *roles):
        return authorize_review(make_result_user(name, *roles))

    return make


def refused_with(exc, message):
    found = messages(exc)
    assert message in found, found


def fresh(order):
    return OrderedTest.objects.get(pk=order.pk)


# --- 1. The reviewer never entered or changed a value, over the whole history -------------------


def test_a_value_changed_and_changed_back_makes_its_changer_an_author(done, holder):
    sup = holder("qa-sup", "supervisor")
    enter(sup, done, {"ALB": "40.0"}, reason=CHANGE)
    enter(sup, done, {"ALB": FULL_PANEL["ALB"]}, reason=CHANGE)
    assert fresh(done).status == OrderStatus.COMPLETE
    with pytest.raises(ValidationError) as exc:
        review(sup, done)
    refused_with(exc, reviews.AUTHOR)
    assert not Review.objects.exists()


def test_a_line_said_not_done_makes_its_author_an_author(done, holder):
    sup = holder("qa-sup", "supervisor")
    enter(sup, done, {"NOTE": ("not done", "Synthetic: no smear left.")}, reason=CHANGE)
    with pytest.raises(ValidationError) as exc:
        review(sup, done)
    refused_with(exc, reviews.AUTHOR)


def test_the_first_reviewer_who_then_changed_a_value_never_reviews_it_again(done, holder, tech):
    first = holder("qa-first", "pathologist")
    review(first, done, "returned", WHY)
    enter(first, done, {"GLU": "4.90"}, reason=CHANGE)
    complete(tech, done)
    with pytest.raises(ValidationError) as exc:
        review(first, done)
    refused_with(exc, reviews.AUTHOR)
    third = holder("qa-third", "supervisor")
    review(third, done)
    assert fresh(done).status == OrderStatus.REVIEWED
    assert [r.reviewed_by_id for r in order_reviews(done)] == [first.pk, third.pk]


def test_a_second_review_by_the_first_reviewer_who_changed_nothing(
    done, holder, tech, make_result_user
):
    first = holder("qa-first", "pathologist")
    review(first, done, "returned", WHY)
    enter(tech, done, {"GLU": "4.90"}, reason=CHANGE)
    other = make_result_user("qa-other-tech", "technologist")
    complete(other, done)  # a second completion by someone else
    review(first, done)
    assert fresh(done).status == OrderStatus.REVIEWED
    assert list(OrderCompletion.objects.filter(order=done).values_list("number", "completed_by"))[
        1
    ] == (2, other.pk)


def test_the_database_refuses_an_author_who_only_changed_a_value_back(done, holder):
    sup = holder("qa-sup", "supervisor")
    enter(sup, done, {"ALB": "40.0"}, reason=CHANGE)
    enter(sup, done, {"ALB": FULL_PANEL["ALB"]}, reason=CHANGE)
    order = fresh(done)
    with pytest.raises(DatabaseError) as exc, transaction.atomic(), connection.cursor() as cur:
        cur.execute(
            "INSERT INTO results_review (order_id, number, decision, reason, order_revision, "
            "reviewed_at, reviewed_by_id) VALUES (%s, 1, 'accepted', '', %s, now(), %s)",
            [order.pk, order.revision, sup.pk],
        )
    assert "entered or changed a value" in str(exc.value)


# --- 2. A reviewed order is locked, and what stands under it ------------------------------------


@pytest.fixture
def reviewed(done, reviewer):
    review(reviewer, done)
    return fresh(done)


def test_cancelling_a_reviewed_order_is_refused(reviewed, sup):
    with pytest.raises(ValidationError) as exc:
        cancel(sup, reviewed)
    assert messages(exc)
    assert fresh(reviewed).status == OrderStatus.REVIEWED


def test_rejecting_the_specimen_of_a_reviewed_order_is_refused_with_a_true_message(
    reviewed, cs, leaked
):
    """The refusal must not tell the person to cancel the reviewed order: nothing cancels it."""
    from accessions.specimens import correct_specimen

    specimen = Specimen.objects.get(pk=reviewed.specimen_id)
    with pytest.raises(ValidationError) as exc:
        correct_specimen(
            actor=cs,
            specimen_id=specimen.pk,
            expected_revision=specimen.revision,
            reason="Synthetic: rejected at the bench.",
            decision="rejected",
            rejection_reason=leaked.pk,
            reason_shown=leaked.label,
            rejection_note="Synthetic: empty on arrival.",
        )
    text = " ".join(messages(exc))
    assert Specimen.objects.get(pk=specimen.pk).decision == specimen.decision
    assert "Cancel them" not in text, text


def test_cancelling_the_accession_of_a_reviewed_order(reviewed, cs):
    """What a cancellation of the accession does to a reviewed order (observed, see report)."""
    from accessions.models import Accession, Status
    from accessions.services import cancel_accession

    accession = Accession.objects.get(pk=reviewed.accession_id)
    try:
        cancel_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Synthetic: sent in error.",
        )
    except ValidationError:
        outcome = "refused"
    else:
        outcome = "cancelled"
    assert fresh(reviewed).status == OrderStatus.REVIEWED
    # Recorded for the report rather than asserted as a rule.
    print("ACCESSION-CANCEL-OUTCOME", outcome, Accession.objects.get(pk=accession.pk).status)
    assert Accession.objects.get(pk=accession.pk).status in (Status.CANCELLED, accession.status)


def test_correcting_the_collection_day_after_review_keeps_what_was_judged(reviewed, cs):
    """A later correction of the accession may not change the values, flags, intervals or ages a
    reviewed order's results were judged with. Ruled (Q4): the correction of what they were
    judged against is refused while the order is reviewed."""
    from datetime import timedelta

    from accessions.models import Accession
    from accessions.orders import REVIEWED_FACTS_CHANGED
    from accessions.services import correct_accession

    before = list(
        Result.objects.filter(order=reviewed)
        .order_by("pk")
        .values("value_decimal", "flag", "interval_id", "collected_on", "age_days", "revision")
    )
    accession = Accession.objects.get(pk=reviewed.accession_id)
    with pytest.raises(ValidationError) as refused:  # Ruled (Q4)
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Synthetic: the day was misread.",
            collected_on=accession.collected_on - timedelta(days=1),
        )
    assert refused.value.messages == [  # Ruled (Q4)
        REVIEWED_FACTS_CHANGED.format(names=fresh(reviewed).test_code)
    ]
    assert Accession.objects.get(pk=accession.pk).collected_on == accession.collected_on
    after = list(
        Result.objects.filter(order=reviewed)
        .order_by("pk")
        .values("value_decimal", "flag", "interval_id", "collected_on", "age_days", "revision")
    )
    assert after == before
    assert fresh(reviewed).status == OrderStatus.REVIEWED


RAW_REFUSALS = {
    "order-priority": "UPDATE accessions_orderedtest SET priority = 'stat' WHERE id = %(order)s",
    "order-cancel": (
        "UPDATE accessions_orderedtest SET status = 'cancelled', revision = revision + 1 "
        "WHERE id = %(order)s"
    ),
    "order-back-to-complete": (
        "UPDATE accessions_orderedtest SET status = 'complete', revision = revision + 1 "
        "WHERE id = %(order)s"
    ),
    "result-flag": "UPDATE results_result SET flag = '' WHERE order_id = %(order)s",
    "comment-new": (
        "INSERT INTO results_ordercomment (order_id, text, revision, written_at, written_by_id) "
        "VALUES (%(order)s, 'Synthetic.', 1, now(), %(user)s)"
    ),
    "review-delete": "DELETE FROM results_review WHERE order_id = %(order)s",
    "review-update": "UPDATE results_review SET reviewed_at = now() WHERE order_id = %(order)s",
    "completion-update": (
        "UPDATE results_ordercompletion SET completed_at = now() WHERE order_id = %(order)s"
    ),
    "completion-new": (
        "INSERT INTO results_ordercompletion (order_id, number, completed_at, completed_by_id) "
        "VALUES (%(order)s, 2, now(), %(user)s)"
    ),
    "second-review": (
        "INSERT INTO results_review (order_id, number, decision, reason, order_revision, "
        "reviewed_at, reviewed_by_id) SELECT %(order)s, 2, 'returned', 'Synthetic.', revision, "
        "now(), %(user)s FROM accessions_orderedtest WHERE id = %(order)s"
    ),
}


@pytest.mark.parametrize("name", sorted(RAW_REFUSALS))
def test_raw_sql_cannot_change_a_reviewed_order(name, reviewed, make_user):
    other = make_user("qa-raw", "supervisor")
    with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(RAW_REFUSALS[name], {"order": reviewed.pk, "user": other.pk})
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


# --- 3. Return, second completion, second review; turnaround; history ---------------------------


@pytest.mark.parametrize("blank", ["", "   ", " ", "　 ", "\n\t", "\u0085", "  "])
def test_a_return_with_a_blank_reason_is_refused_by_the_service(done, reviewer, blank):
    with pytest.raises(ValidationError) as exc:
        review(reviewer, done, "returned", blank)
    refused_with(exc, reviews.RETURN_REASON_NEEDED)
    assert fresh(done).status == OrderStatus.COMPLETE


def test_a_return_reason_that_is_not_storable_is_an_ordinary_refusal(done, reviewer):
    with pytest.raises(ValidationError):
        review(reviewer, done, "returned", "Synthetic\x00reason")
    with pytest.raises(ValidationError):
        review(reviewer, done, "returned", "x" * (services.TEXT_MAX + 1))
    assert not Review.objects.exists()


def test_return_and_second_completion_leave_turnaround_s_first_completion(
    done, reviewer, tech, holder
):
    from turnaround.models import Completion

    first = Completion.objects.get(order_id=done.pk).completed_at
    assert first is not None
    review(reviewer, done, "returned", WHY)
    enter(tech, done, {"GLU": "4.90"}, reason=CHANGE)
    complete(tech, done)
    review(holder("qa-second", "supervisor"), done)
    assert Completion.objects.get(order_id=done.pk).completed_at == first
    assert Completion.objects.filter(order_id=done.pk).count() == 1


def test_the_history_shows_every_step_with_who_and_when(done, reviewer, tech, holder):
    review(reviewer, done, "returned", WHY)
    enter(tech, done, {"GLU": "4.90"}, reason=CHANGE)
    complete(tech, done)
    second = holder("qa-second", "supervisor")
    review(second, done)
    entries = order_history(fresh(done))
    steps = [(e.title, getattr(e.actor, "pk", e.actor), e.reason) for e in entries if not e.line]
    titles = [title for title, _, _ in steps]
    assert titles.count("Marked complete") == 2, titles
    assert ("Returned to the entrant", reviewer.pk, WHY) in steps, steps
    assert any(t == "Reviewed: results accepted" and a == second.pk for t, a, _ in steps), steps
    assert all(e.at is not None and e.actor is not None for e in entries)
    stored = Review.objects.get(order=done, number=1)
    assert (stored.decision, stored.reason, stored.reviewed_by_id) == ("returned", WHY, reviewer.pk)


def test_a_returned_order_is_listed_until_complete_again(done, reviewer, tech):
    review(reviewer, done, "returned", WHY)
    assert list(returned_orders(entrant=tech).values_list("pk", flat=True)) == [done.pk]
    assert not review_queue(reviewer, mine=True).exists()
    complete(tech, done)
    assert not returned_orders(entrant=tech).exists()
    assert list(review_queue(reviewer, mine=True).values_list("pk", flat=True)) == [done.pk]


# --- 8. Audit payloads -------------------------------------------------------------------------


def test_review_events_carry_no_personal_details(done, reviewer, tech, holder, accession):
    write_comment(tech, done, "Synthetic comment.")
    review(reviewer, done, "returned", WHY)
    enter(tech, done, {"GLU": "4.90"}, reason=CHANGE)
    complete(tech, done)
    review(holder("qa-second", "supervisor"), done)
    from accessions.models import Accession

    record = Accession.objects.select_related("owner", "submitter").get(pk=accession.pk)
    subject = record.subjects.select_related("animal").first()
    personal = {
        value
        for value in (
            subject.animal.name,
            getattr(record, "owner_name", ""),
            getattr(record.submitter, "name", ""),
            reviewer.username,
            reviewer.email,
            tech.username,
            tech.email,
        )
        if value
    }
    events = AuditEvent.objects.filter(
        action__in=["orderedtest.reviewed", "orderedtest.returned", "orderedtest.completed"]
    )
    assert events.count() == 4
    for event in events:
        payload = json.dumps([event.before, event.after])
        for value in personal:
            assert value not in payload, (event.action, value)
    returned = events.get(action="orderedtest.returned")
    assert returned.reason == WHY


# --- Questions (observed behaviour, asserted as it is today; see the report's questions) -------


def test_question_a_returner_who_marks_complete_again_accepts_their_own_completion(done, reviewer):
    """The reviewer returns the order, then (holding an entry role) marks it complete again
    without changing a value, then accepts it: today this is allowed (no value authored)."""
    review(reviewer, done, "returned", WHY)
    complete(reviewer, done)
    review(reviewer, done)
    assert fresh(done).status == OrderStatus.REVIEWED
    assert OrderCompletion.objects.filter(order=done).latest("number").completed_by_id == (
        reviewer.pk
    )
