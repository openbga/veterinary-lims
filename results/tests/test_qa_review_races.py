"""Independent QA of independent review (reviewer `review-independent`, 2026-12-11): a review
while the reviewer's capability ends (the account deactivated, the role removed, the grant's last
day passed), both orders of arrival, on PostgreSQL with real transactions. Synthetic data only.
Uses the author's forced-interleaving helper (results.tests.test_review_concurrency.race)."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import timezone

from accessions.order_models import OrderedTest, OrderStatus
from accounts import deactivation
from accounts.models import CapabilityEnd, User
from results.models import Review
from results.permissions import REVIEW_CAPABILITY
from results.tests.test_review_concurrency import race, reviewing

pytestmark = pytest.mark.django_db(transaction=True)

WHY = "Synthetic reason: the glucose reads low for this sample."


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


@pytest.fixture
def owner(make_user):
    return make_user("qa-owner", "admin", is_staff=True, is_superuser=True)


def deactivating(owner, person):
    drawn = deactivation.fingerprint(deactivation.holdings(person.pk))
    return lambda: deactivation.deactivate(
        actor=owner, account_id=person.pk, reason="Synthetic: left the laboratory.", drawn=drawn
    )


def test_a_review_waits_for_a_deactivation_and_is_refused(done, reviewer, owner):
    _, outcome = race(deactivating(owner, reviewer), reviewing(reviewer, done))
    assert isinstance(outcome, PermissionDenied), outcome
    assert not Review.objects.exists()
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.COMPLETE


def test_a_deactivation_waits_for_a_review_under_way(done, reviewer, owner):
    decided, outcome = race(
        reviewing(reviewer, done, "returned", WHY), deactivating(owner, reviewer)
    )
    assert not isinstance(outcome, (ValidationError, PermissionDenied)), outcome
    assert Review.objects.get().reviewed_by_id == reviewer.pk
    assert not User.objects.get(pk=reviewer.pk).is_active


def test_a_review_waits_for_the_role_s_removal_and_is_refused(done, reviewer):
    group = Group.objects.get(name="pathologist")
    _, outcome = race(lambda: reviewer.groups.remove(group), reviewing(reviewer, done))
    assert isinstance(outcome, PermissionDenied), outcome
    assert not Review.objects.exists()


def test_a_grant_whose_last_day_has_passed_reviews_nothing(client, done, reviewer):
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename=REVIEW_CAPABILITY
    )
    from django.db import transaction

    with transaction.atomic():
        CapabilityEnd.objects.create(
            user=reviewer, permission=permission, ends_at=timezone.now() - timedelta(seconds=1)
        )
    with pytest.raises(PermissionDenied):
        reviewing(reviewer, done)()
    client.force_login(reviewer)
    assert client.get(reverse("results:review-queue")).status_code == 403
    assert client.get(reverse("results:review", args=[done.pk])).status_code == 403
    assert not Review.objects.exists()


def test_a_grant_ending_while_a_review_waits_is_decided_on_the_reviewer_as_held(
    done, reviewer, tech
):
    """A grant whose end is set (to now) while a review waits for the account's gate."""
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename=REVIEW_CAPABILITY
    )
    _, outcome = race(
        lambda: CapabilityEnd.objects.create(
            user=reviewer, permission=permission, ends_at=timezone.now()
        ),
        reviewing(reviewer, done),
    )
    assert isinstance(outcome, PermissionDenied), outcome
    assert not Review.objects.exists()
