"""Verification of RI-02 across the figure, its linked review queue and explicit sorts."""

from datetime import UTC, datetime, timedelta

import pytest
from django.db.models import F
from django.utils import timezone

from accessions.models import Priority
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import place
from results.review_selectors import review_figures, review_queue, review_queue_url
from results.tests.conftest import FULL_PANEL, complete, enter, review

pytestmark = pytest.mark.django_db

EARLY = datetime(2026, 12, 9, 21, 0, tzinfo=UTC)
LATER = EARLY + timedelta(hours=1)
LATEST = LATER + timedelta(hours=1)


@pytest.fixture
def waiting_order(add, tech, panel, value, monkeypatch):
    def make(*, completed_at=None, priority=Priority.ROUTINE, author=None):
        (order,) = place(tech, add(decision="accepted"), panel, priority=priority)
        author = author or tech
        enter(author, order, dict(FULL_PANEL, HW=value("NEG").pk))
        if completed_at is None:
            # An upgraded order whose pre-upgrade history had no completion event.
            OrderedTest.objects.filter(pk=order.pk).update(
                status=OrderStatus.COMPLETE, revision=F("revision") + 1
            )
        else:
            with monkeypatch.context() as clock:
                clock.setattr(timezone, "now", lambda: completed_at)
                complete(author, order)
        return order

    return make


def _queue(client, *, mine=True, stat=False, **params):
    url = review_queue_url(mine=mine, stat=stat)
    if params:
        response = client.get(url, params)
    else:
        response = client.get(url)
    assert response.status_code == 200
    page = response.context["page_obj"]
    rows = list(page)
    assert page.paginator.count == len(rows)
    return rows, response.content.decode()


def test_unrecorded_completion_sorts_first_in_each_priority_group(client, reviewer, waiting_order):
    dated_stat = waiting_order(completed_at=LATER, priority=Priority.STAT)
    unknown_stat = waiting_order(priority=Priority.STAT)
    unknown_routine = waiting_order()
    routine = waiting_order(completed_at=EARLY)
    authored = waiting_order(completed_at=LATEST, priority=Priority.STAT, author=reviewer)
    client.force_login(reviewer)

    expected = [unknown_stat.pk, dated_stat.pk, unknown_routine.pk, routine.pk]
    rows, html = _queue(client)
    assert [row.pk for row in rows] == expected
    assert [row.pk for row in review_queue(reviewer, mine=True)] == expected
    assert "Not recorded" in html
    assert [row.completed_at for row in rows] == [None, LATER, None, EARLY]
    assert review_figures(reviewer) == (4, 2, None)
    stat, _ = _queue(client, stat=True)
    assert [row.pk for row in stat] == expected[:2]
    all_readers, _ = _queue(client, mine=False)
    assert [row.pk for row in all_readers] == [*expected[:2], authored.pk, *expected[2:]]
    assert [row.pk for row in all_readers if row.authored] == [authored.pk]


def test_figure_and_queue_use_latest_completion_after_a_return(
    client, reviewer, tech, waiting_order, monkeypatch
):
    repeated = waiting_order(completed_at=EARLY)
    oldest = waiting_order(completed_at=LATER)
    tied = waiting_order(completed_at=LATER)
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: LATER)
        review(reviewer, repeated, "returned", "Synthetic reason: check the specimen again.")

        clock.setattr(timezone, "now", lambda: LATEST)
        complete(tech, repeated)

    client.force_login(reviewer)
    rows, _ = _queue(client)
    assert [(row.pk, row.completed_at) for row in rows] == [
        (oldest.pk, LATER),
        (tied.pk, LATER),
        (repeated.pk, LATEST),
    ]
    assert review_figures(reviewer) == (3, 0, rows[0].completed_at)
    assert _queue(client, stat=True)[0] == []
    assert [row.pk for row in _queue(client, q=repeated.specimen.code)[0]] == [repeated.pk]
    assert review_figures(tech) == (0, 0, None)


@pytest.mark.parametrize("routine_completion", [None, EARLY], ids=["unrecorded", "older-recorded"])
def test_figure_oldest_matches_the_first_row_of_the_default_link_across_priorities(
    client, reviewer, waiting_order, routine_completion
):
    stat = waiting_order(completed_at=LATER, priority=Priority.STAT)
    routine = waiting_order(completed_at=routine_completion)
    client.force_login(reviewer)

    default, _ = _queue(client)
    assert [row.pk for row in default] == [stat.pk, routine.pk]
    assert [row.completed_at for row in default] == [LATER, routine_completion]
    chronological, _ = _queue(client, sort="completed")
    assert [row.pk for row in chronological] == [routine.pk, stat.pk]
    reverse_chronological, _ = _queue(client, sort="-completed")
    assert [row.pk for row in reverse_chronological] == [stat.pk, routine.pk]

    figure = review_figures(reviewer)
    assert (figure.count, figure.part) == (2, 1)
    # Ruled (RI-02-V1): the oldest is the longest wait among the orders counted, whatever their
    # priority: the first row of the list sorted by Marked complete (none when it is unrecorded).
    assert figure.oldest == chronological[0].completed_at
