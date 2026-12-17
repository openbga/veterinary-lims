"""Independent QA of independent review (reviewer `review-independent`, 2026-12-11): the
completions backfilled on upgrade (right order, right person, right time, nothing invented where
no event exists) and the guarded reverses with rows. Synthetic data only."""

import pytest
from django.db import DatabaseError, connection
from django.test import modify_settings

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_upgrade import migrate
from core.models import AuditEvent
from results.models import OrderCompletion, Review
from results.tests.conftest import FULL_PANEL, complete, enter

pytestmark = pytest.mark.django_db(transaction=True)

BEFORE_REVIEW = ("results", "0002_result_database_rules")


@pytest.fixture
def restore():
    yield
    migrate()


def test_the_backfill_takes_each_order_s_own_event_and_invents_nothing(
    restore, add, tech, make_result_user, panel, value
):
    other = make_result_user("qa-tech2", "technologist")
    with modify_settings(INSTALLED_APPS={"remove": "billing"}):
        orders = [place(tech, add(decision="accepted"), panel)[0] for _ in range(3)]
    full = dict(FULL_PANEL, HW=value("NEG").pk)
    enter(tech, orders[0], full)
    enter(other, orders[1], full)
    complete(other, orders[1])  # completed first, by the other technologist
    complete(tech, orders[0])
    enter(tech, orders[2], full)
    # The third is complete without an event of its completion (written outside the services).
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE accessions_orderedtest SET status = 'complete', revision = revision + 1 "
            "WHERE id = %s",
            [orders[2].pk],
        )
        cursor.execute("TRUNCATE results_ordercompletion")  # the release before had none
    migrate([BEFORE_REVIEW])
    migrate()
    found = {
        row.order_id: (row.number, row.completed_by_id, row.completed_at)
        for row in OrderCompletion.objects.all()
    }
    for order, person in ((orders[0], tech), (orders[1], other)):
        event = AuditEvent.objects.get(
            object_type="accessions.orderedtest",
            object_id=str(order.pk),
            action="orderedtest.completed",
        )
        assert found[order.pk] == (1, person.pk, event.occurred_at)
    assert orders[2].pk not in found
    assert OrderedTest.objects.get(pk=orders[2].pk).status == OrderStatus.COMPLETE


@pytest.mark.usefixtures("order_before_billing")
def test_reverses_are_refused_with_a_completion_or_a_review_and_keep_everything(
    restore, order, complete_order_of, reviewer
):
    from results.tests.conftest import review

    done = complete_order_of(order)
    for target in (BEFORE_REVIEW, ("results", "0003_review_and_completion")):
        with pytest.raises(DatabaseError, match="manage.py migrate"):
            migrate([target])
        # Empty dependent apps can already have been reversed when results refuses.
        # Restore the complete installation before using current review callbacks.
        migrate()
    review(reviewer, done)
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_REVIEW])
    assert Review.objects.count() == 1 and OrderCompletion.objects.count() == 1
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = 'results' ORDER BY name")
        assert [row[0] for row in cursor.fetchall()][-1] == "0004_review_database_rules"
