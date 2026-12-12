"""The second worker is observed waiting on a PostgreSQL lock before the first commits."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from conditions.models import Condition, Match, Notification
from conditions.services import document, retire
from core.models import AuditEvent
from results.tests.test_review_concurrency import race, reviewing

pytestmark = pytest.mark.django_db(transaction=True)


def test_a_review_after_a_publication_uses_the_committed_policy(
    policy, order, complete_order_of, reviewer
):
    accept = reviewing(reviewer, complete_order_of(order))
    condition, accepted = race(policy, accept)
    match = Match.objects.get()
    assert match.rule.condition == condition
    assert condition.published_at <= accepted.review.reviewed_at == match.review.reviewed_at


def test_a_review_holds_its_policy_until_the_match_commits(
    policy, sup, order, complete_order_of, reviewer
):
    condition = policy()
    accept = reviewing(reviewer, complete_order_of(order))
    accepted, retired = race(
        accept,
        lambda: retire(
            actor=sup,
            code=condition.code,
            expected_revision=condition.revision,
            reason="Replaced register.",
        ),
    )
    assert Match.objects.get(review=accepted.review).condition == condition
    assert not retired.is_active and retired.published_at >= accepted.review.reviewed_at


def test_retirement_serializes_a_simultaneous_revision(policy, sup):
    condition = policy()
    retired, error = race(
        lambda: retire(actor=sup, code=condition.code, expected_revision=1, reason="Ended"),
        lambda: policy(expected_revision=1, reason="Outdated form"),
    )
    assert isinstance(error, ValidationError) and "changed" in str(error)
    assert list(Condition.objects.order_by("revision")) == [condition, retired]


def test_two_accounts_cannot_both_record_the_first_notification(match, sup, details, make_user):
    other = make_user("second", "admin")

    def record(actor):
        return document(
            actor=actor, action="record", match_id=match.pk, expected_entry=0, **details
        )

    first, error = race(lambda: record(sup), lambda: record(other))
    assert isinstance(error, ValidationError) and "changed" in str(error)
    assert Notification.objects.get() == first and first.recorded_by == sup
    assert AuditEvent.objects.filter(object_type="conditions.notification").count() == 1


def test_lost_membership_wins_against_a_waiting_notification(match, sup, details):
    _, error = race(
        lambda: sup.groups.clear(),
        lambda: document(
            actor=sup, action="record", match_id=match.pk, expected_entry=0, **details
        ),
    )
    assert isinstance(error, PermissionDenied)
    assert not Notification.objects.exists()
