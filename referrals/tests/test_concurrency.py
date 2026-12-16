"""Each second writer is seen waiting, then rechecks the committed order or laboratory."""

import pytest
from django.core.exceptions import ValidationError

from accessions.order_models import OrderStatus
from accessions.tests.test_order_concurrency import race
from attachments.models import Attachment
from core.models import AuditEvent
from referrals.models import Referral, ResultSource, ReviewSource
from results.tests.conftest import complete, enter, review

from .conftest import assign, receive_file, shown_now
from .test_referrals import VALUE, edit, withdraw

pytestmark = pytest.mark.django_db(transaction=True)


def test_retirement_wins_before_referral(sup, cs, second, outside):
    shown = shown_now(second)
    _, denied = race(
        lambda: edit(sup, outside, is_active=False),
        lambda: assign(cs, second, outside, shown=shown),
    )
    assert isinstance(denied, ValidationError)
    assert not Referral.objects.exists()
    assert not AuditEvent.objects.filter(action="referral.assigned").exists()


def test_referral_and_initial_entry_cannot_both_win(tech, cs, second, outside):
    shown = shown_now(second)
    revision = second.revision
    row, denied = race(
        lambda: assign(cs, second, outside, shown=shown),
        lambda: enter(tech, second, VALUE, expected_revision=revision),
    )
    assert isinstance(denied, ValidationError)
    assert Referral.objects.get() == row
    assert not second.results.exists()


def test_concurrent_receipts_keep_only_one_file(sup, cs, second, shipped):
    shown = shown_now(second)
    row, denied = race(
        lambda: receive_file(cs, second, shown=shown),
        lambda: receive_file(sup, second, b"Duplicate source", shown=shown),
    )
    assert isinstance(denied, ValidationError)
    assert Attachment.objects.get().owner_id == str(row.pk)
    assert AuditEvent.objects.filter(action="referral.received").count() == 1


@pytest.mark.parametrize("withdraw_first", [True, False])
def test_withdrawal_and_entry_share_the_order_lock(sup, tech, second, received, withdraw_first):
    shown = shown_now(second)
    second.refresh_from_db()
    revision = second.revision

    def remove():
        return withdraw(sup, second, received, shown=shown)

    def save():
        return enter(tech, second, VALUE, expected_revision=revision)

    _, denied = race(remove, save) if withdraw_first else race(save, remove)
    assert isinstance(denied, ValidationError)
    assert Attachment.objects.get().is_withdrawn == withdraw_first
    assert ResultSource.objects.exists() != withdraw_first


@pytest.mark.parametrize("review_first", [True, False])
def test_accepted_review_keeps_file_and_replacement_invalidates_review(
    cs, tech, reviewer, second, received, review_first
):
    enter(tech, second, VALUE)
    revision = complete(tech, second).revision
    shown = shown_now(second)

    def replace():
        return receive_file(
            cs, second, b"Changed source", shown=shown, reason="Another version sent"
        )

    def accept():
        return review(reviewer, second, expected_revision=revision)

    _, denied = race(accept, replace) if review_first else race(replace, accept)
    assert isinstance(denied, ValidationError)
    second.refresh_from_db()
    if review_first:
        assert second.status == OrderStatus.REVIEWED
        assert ReviewSource.objects.get().source == received
        assert Attachment.objects.count() == 1
    else:
        assert second.status == OrderStatus.IN_PROGRESS
        assert not ReviewSource.objects.exists()
        assert Attachment.objects.count() == 2
