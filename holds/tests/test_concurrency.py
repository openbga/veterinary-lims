"""Independent PostgreSQL transactions exercise each order of the contested changes."""

from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction

from accessions.tests.test_order_concurrency import race
from holds import services
from holds.models import Hold, Lift
from holds.tests.examples import place
from reports.models import ReportVersion
from reports.tests.test_concurrency import drawn_release
from results.models import Review
from results.tests.conftest import review, review_claim

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("first", ["hold", "review"])
def test_review_and_test_hold_wait_for_each_other(sup, reviewer, order, complete_order_of, first):
    done = complete_order_of(order)
    decision = partial(review, reviewer, done, shown=review_claim(done))
    hold = partial(place, sup, test_id=order.test_id)
    if first == "hold":
        _, refused = race(hold, decision)
        assert isinstance(refused, ValidationError) and "on hold" in str(refused)
        assert not Review.objects.exists()
    else:
        accepted, placed = race(decision, hold)
        assert accepted.review == Review.objects.get()
        assert placed == Hold.objects.get()


@pytest.mark.parametrize("first", ["hold", "release"])
def test_release_and_order_hold_wait_for_each_other(
    sup, accession, reviewed_order, releaser, first
):
    publication = drawn_release(releaser, accession)
    hold = partial(place, sup, reviewed_order)
    if first == "hold":
        _, refused = race(hold, publication)
        assert isinstance(refused, ValidationError) and "on hold" in str(refused)
        assert not ReportVersion.objects.exists()
    else:
        issued, placed = race(publication, hold)
        assert issued.version == ReportVersion.objects.get()
        assert placed == Hold.objects.get()


def test_lift_wins_before_review_and_only_one_lift_can_succeed(
    sup, reviewer, order, complete_order_of
):
    done = complete_order_of(order)
    held = place(sup, done)
    end = partial(services.lift_hold, actor=sup, hold_id=held.pk, reason="Checked the record.")
    _, accepted = race(end, partial(review, reviewer, done))
    assert accepted.review == Review.objects.get()
    another = place(sup, done)
    end = partial(services.lift_hold, actor=sup, hold_id=another.pk, reason="Second check.")
    saved, refused = race(end, end)
    assert saved == Lift.objects.get(hold=another)
    assert isinstance(refused, ValidationError) and services.CLOSED in refused.messages


@pytest.mark.parametrize("lift", [True, False])
def test_removing_the_role_while_waiting_refuses_the_supervisor(sup, order, lift):
    change = partial(place, sup, order)
    if lift:
        held = change()
        change = partial(services.lift_hold, actor=sup, hold_id=held.pk, reason="Reviewed.")
    _, refused = race(sup.groups.clear, change)
    assert isinstance(refused, PermissionDenied)
    assert not Lift.objects.exists() and Hold.objects.count() == int(lift)


def test_a_stale_snapshot_cannot_place_a_hold(sup, order):
    with pytest.raises(ValidationError, match="READ COMMITTED"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        place(sup, order)
    assert not Hold.objects.exists()
