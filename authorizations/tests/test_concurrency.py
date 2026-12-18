"""Serialize decisions and changes to the authority they rely on, with real PostgreSQL locks."""

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from authorizations.models import Authorization, Withdrawal
from authorizations.services import set_notice, withdraw
from authorizations.tests.helpers import authorize
from core.models import AuditEvent
from results.models import Result, Review
from results.tests.conftest import complete, enter, review
from results.tests.test_review_concurrency import race

pytestmark = pytest.mark.django_db(transaction=True)


def test_competing_grants_withdrawals_and_first_notice_setting(sup, tech, clinpath, make_user):
    other = make_user("another", "supervisor")
    saved, refused = race(
        lambda: authorize(sup, tech, clinpath), lambda: authorize(other, tech, clinpath)
    )
    assert isinstance(refused, ValidationError) and Authorization.objects.get() == saved
    ended, refused = race(
        lambda: withdraw(actor=other, authorization=saved, reason="First"),
        lambda: withdraw(actor=sup, authorization=saved, reason="Second"),
    )
    assert isinstance(refused, ValidationError) and Withdrawal.objects.get() == ended
    initial, refused = race(
        lambda: set_notice(actor=sup, days=12, expected_revision=0),
        lambda: set_notice(actor=other, days=9, expected_revision=0),
    )
    assert initial.days == 12 and isinstance(refused, ValidationError)


def test_role_removed_while_a_grant_waits_is_checked_again(sup, tech, clinpath):
    _, refused = race(
        lambda: tech.groups.clear(),
        lambda: authorize(sup, tech, clinpath),
    )
    assert isinstance(refused, ValidationError) and not Authorization.objects.exists()


def test_withdrawal_first_refuses_entry_and_entry_first_keeps_its_proof(sup, tech, clinpath, order):
    first = authorize(sup, tech, clinpath)

    def write():
        return enter(tech, order, {"K": "Example"})

    _, refused = race(
        lambda: withdraw(actor=sup, authorization=first, reason="Assignment ended"), write
    )
    assert isinstance(refused, PermissionDenied) and not Result.objects.exists()
    next_grant = authorize(sup, tech, clinpath)
    _, ended = race(
        write, lambda: withdraw(actor=sup, authorization=next_grant, reason="Assignment ended")
    )
    assert ended.authorization_id == next_grant.pk and Result.objects.count() == 1
    assert AuditEvent.objects.filter(actor=tech, after__authorization=next_grant.pk).exists()
    with pytest.raises(PermissionDenied):
        write()


def test_entry_waiting_for_a_grant_uses_the_committed_grant(sup, tech, clinpath, order):
    saved, _ = race(
        lambda: authorize(sup, tech, clinpath),
        lambda: enter(tech, order, {"K": "Example"}),
    )
    assert Result.objects.count() == 1
    assert AuditEvent.objects.filter(actor=tech, after__authorization=saved.pk).exists()


def test_certification_withdrawn_while_review_waits(
    sup, tech, reviewer, official_order, official, clinpath, day
):
    authorize(sup, tech, clinpath)
    authorize(sup, reviewer, clinpath, action="review")
    authorize(sup, tech, test=official, action="certification", ends_on=day)
    certificate = authorize(sup, reviewer, test=official, action="certification", ends_on=day)
    enter(tech, official_order, {"RESULT": "Example"})
    complete(tech, official_order)
    _, refused = race(
        lambda: withdraw(actor=sup, authorization=certificate, reason="New assignment"),
        lambda: review(reviewer, official_order),
    )
    assert isinstance(refused, PermissionDenied)
    assert (
        not Review.objects.exists()
        and not AuditEvent.objects.filter(action="orderedtest.reviewed").exists()
    )
