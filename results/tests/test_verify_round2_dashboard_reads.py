"""Independent checks of the Results registrations in the dashboard and correction paths."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.apps import apps
from django.contrib.auth.models import Permission
from django.db import connection, connections
from django.db.models.expressions import RawSQL
from django.test import modify_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_today
from accessions.services import correct_accession
from accessions.tests.order_fixtures import place
from accounts.models import CapabilityEnd
from core import dashboards
from core.lists import ListQuery
from results import intervals
from results.permissions import REVIEW_CAPABILITY
from results.review_views import RETURNED, REVIEW_QUEUE
from results.tests.conftest import grant_review, review

pytestmark = pytest.mark.django_db

WAIT = "results.waiting_for_review"
BACK = "results.returned_to_you"


def board(client):
    response = client.get(reverse("dashboard"))
    assert response.status_code == 200
    return response, {item["key"]: item for item in response.context["figures"]}


@pytest.fixture
def make_pair(authorize_review, tech, reviewer, add, panel, complete_order_of):
    """One order the pathologist may review and one returned to that pathologist."""

    other = authorize_review(tech)

    def make():
        wait = complete_order_of(place(tech, add(decision="accepted"), panel, priority="stat")[0])
        returned = complete_order_of(
            place(tech, add(decision="accepted"), panel)[0], actor=reviewer
        )
        review(other, returned, "returned", "Example result needs checking.")
        return wait, returned

    return make


@pytest.mark.parametrize(
    ("key", "query", "other"), [(WAIT, REVIEW_QUEUE, BACK), (BACK, RETURNED, WAIT)]
)
def test_postgres_query_failure_only_marks_the_affected_results_figure(
    client, reviewer, make_pair, monkeypatch, key, query, other
):
    make_pair()
    client.force_login(reviewer)
    original = ListQuery.filtered

    def filtered(self, user, params):
        rows = original(self, user, params)
        if self is query:
            return rows.filter(pk__gt=RawSQL("1 / 0", ()))
        return rows

    monkeypatch.setattr(ListQuery, "filtered", filtered)
    response, figures = board(client)
    assert figures[key]["failed"] and figures[key]["count"] is None
    assert all(not item["failed"] for name, item in figures.items() if name != key)
    assert figures[other]["count"] == 1
    html = response.content.decode()
    failed_row = html.split(f'data-figure="{key}"', 1)[1].split("</li>", 1)[0]
    assert "<small>Could not be counted</small>" in failed_row
    assert all(
        marker not in failed_row for marker in ("vr-queue-count", "vr-figure-parts", "<time")
    )
    other_row = html.split(f'data-figure="{other}"', 1)[1].split("</li>", 1)[0]
    assert "Could not be counted" not in other_row
    assert client.get(figures[other]["url"]).context["page_obj"].paginator.count == 1


def test_whole_dashboard_query_count_and_single_waiting_aggregate(client, reviewer, make_pair):
    make_pair()
    client.force_login(reviewer)
    board(client)  # warm the signed-in user's dashboard

    def read(count):
        with CaptureQueriesContext(connection) as queries:
            _, figures = board(client)
        assert figures[WAIT]["count"] == figures[BACK]["count"] == count
        assert figures[WAIT]["parts"][0]["count"] == count
        assert all(not item["failed"] for item in figures.values())
        with CaptureQueriesContext(connection) as measured:
            totals = dashboards._FIGURES[WAIT].measure(reviewer, laboratory_today())
        assert len(measured) == 1
        assert totals == {
            "count": count,
            "oldest": figures[WAIT]["oldest_at"],
            "parts": {"stat": count},
        }
        return len(queries)

    before = read(1)
    for _ in range(4):
        make_pair()
    assert read(5) == before


@pytest.mark.django_db(transaction=True)
def test_review_committed_while_building_the_measure_is_seen_by_all_its_counts(
    authorize_review, client, reviewer, make_user, tech, add, panel, complete_order_of, monkeypatch
):
    stat = complete_order_of(place(tech, add(decision="accepted"), panel, priority="stat")[0])
    routine = complete_order_of(place(tech, add(decision="accepted"), panel)[0])
    other_reviewer = authorize_review(make_user("second-queue-reader", "pathologist"))
    client.force_login(reviewer)
    _, before = board(client)
    assert before[WAIT]["count"] == 2 and before[WAIT]["parts"][0]["count"] == 1

    def commit_review():
        try:
            review(other_reviewer, stat)
        finally:
            connections.close_all()

    original = ListQuery.filtered
    queued = []

    def filtered(self, user, params):
        if self is REVIEW_QUEUE:
            queued.append(dict(params))
            if params.get("priority") == "stat":
                # The total queryset has been built. Remove its STAT member on another connection.
                assert queued == [{}, {"priority": "stat"}]
                with ThreadPoolExecutor(max_workers=1) as executor:
                    executor.submit(commit_review).result(timeout=20)
        return original(self, user, params)

    with monkeypatch.context() as scoped:
        scoped.setattr(ListQuery, "filtered", filtered)
        measured = dashboards._FIGURES[WAIT].measure(reviewer, laboratory_today())
    assert queued == [{}, {"priority": "stat"}]
    rows = list(client.get(before[WAIT]["url"]).context["page_obj"])
    assert [row.pk for row in rows] == [routine.pk]
    assert client.get(before[WAIT]["parts"][0]["url"]).context["page_obj"].paginator.count == 0
    assert measured == {"count": len(rows), "oldest": rows[0].completed_at, "parts": {"stat": 0}}


def test_expired_personal_grant_and_active_group_grant_match_review_queue(
    client, reviewer, make_pair
):
    make_pair()
    client.force_login(reviewer)
    _, figures = board(client)
    assert figures[WAIT]["count"] == 1
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename=REVIEW_CAPABILITY
    )
    CapabilityEnd.objects.create(
        user=reviewer, permission=permission, ends_at=timezone.now() - timedelta(days=1)
    )
    _, figures = board(client)
    assert WAIT not in figures and figures[BACK]["count"] == 1
    assert client.get(reverse("results:review-queue")).status_code == 403
    assert client.get(figures[BACK]["url"]).status_code == 200

    reviewer.groups.get(name="pathologist").permissions.add(permission)
    _, figures = board(client)
    assert (
        figures[WAIT]["count"]
        == client.get(figures[WAIT]["url"]).context["page_obj"].paginator.count
        == 1
    )


@pytest.mark.parametrize("person", ["no-role", "portal", "anonymous"])
def test_no_staff_list_reader_gets_a_results_figure(client, make_user, clinic, person):
    if person == "no-role":
        client.force_login(grant_review(make_user("example-no-role", is_superuser=True)))
    elif person == "portal":
        client.force_login(make_user("example-portal", client=clinic))
    response = client.get(reverse("dashboard"), {"view": "technologist"})
    assert response.status_code in (302, 403)
    assert all(f'data-figure="{key}"'.encode() not in response.content for key in (WAIT, BACK))
    for route in ("results:review-queue", "results:returned"):
        assert client.get(reverse(route)).status_code in (302, 403)


def test_switching_off_results_skips_its_reader_during_accession_corrections(
    cs, order, complete_order_of, reviewer
):
    done = complete_order_of(order)
    review(reviewer, done)
    accession = done.accession

    def correct(reference):
        accession.refresh_from_db()
        return correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Example reference corrected.",
            client_reference=reference,
        )

    with patch.object(intervals, "judgement_inputs", wraps=intervals.judgement_inputs) as reader:
        assert correct("ROUND2-ON").client_reference == "ROUND2-ON"
        assert reader.called
        reader.reset_mock()
        with modify_settings(INSTALLED_APPS={"remove": ["results"]}):
            assert not apps.is_installed("results")
            assert correct("ROUND2-OFF").client_reference == "ROUND2-OFF"
            assert not any(f.app == "results" for f in dashboards.figures())
            reader.assert_not_called()
