"""Independent train verification for the reports figure and its linked Accessions list."""

import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from accessions.services import cancel_accession
from accessions.tests.order_fixtures import order_calendar_year, place
from core.lists import ListQuery
from reports.models import Kind
from reports.tests.conftest import finish, release
from results.tests.conftest import complete, enter, grant_review, review

NEEDS_RELEASE = "reports.unreleased"
NEEDS_REVIEW = "results.waiting_for_review"
BASE = datetime(2024, 12, 26, 10, tzinfo=UTC)


@pytest.fixture
def hour(monkeypatch, settings, titre):
    # The titre fixture approves its method before moving to the report scenario's clock.
    settings.TIME_ZONE = "UTC"
    base = BASE.replace(year=order_calendar_year(BASE.year))
    clock = [base]
    monkeypatch.setattr(timezone, "now", lambda: clock[0])
    monkeypatch.setattr("results.reviews.database_time", timezone.now)

    def advance(hours):
        clock[0] = base + timedelta(hours=hours)
        return clock[0]

    return advance


@pytest.fixture
def accession_orders(receive, rex, add, tech, titre, hour):
    """Build a submission with one order per specimen, as on normal manual entry."""
    base = hour(0)

    def make(received_day, orders=1):
        arrival = base.replace(day=received_day, hour=12)
        accession = receive(animals=[rex], received_at=arrival, collected_on=arrival.date())
        subject = accession.subjects.get()
        return accession, [
            place(
                tech,
                add(accession_id=accession.pk, subject=subject.pk, decision="accepted"),
                titre,
            )[0]
            for _ in range(orders)
        ]

    return make


def view(client, selected=None):
    response = client.get(reverse("dashboard"), {"view": selected} if selected else {})
    assert response.status_code == 200
    if selected:
        assert response.context["dashboard"].key == selected
    return response, {figure["key"]: figure for figure in response.context["figures"]}


def figure_html(response):
    return (
        response.content.decode().split(f'data-figure="{NEEDS_RELEASE}"', 1)[1].split("</li>", 1)[0]
    )


def assert_figure_matches_list(client, expected, *, selected=None):
    response, figures = view(client, selected)
    figure = figures[NEEDS_RELEASE]
    assert NEEDS_REVIEW in figures and not figure["failed"]
    assert figure["group"] == "now" and figure["oldest_label"] == "Oldest review"
    destination = urlsplit(figure["url"])
    assert destination.path == reverse("accessions:list")
    params = parse_qs(destination.query)
    assert params["report"] == ["unreleased"] and set(params) <= {"report", "sort"}
    assert figure["count"] == len(expected)
    oldest = min(expected.values(), default=None)
    assert figure["oldest_at"] == oldest

    markup = figure_html(response)
    stamp = re.search(r'<time datetime="([^"]+)"', markup)
    if oldest is None:
        assert stamp is None
    else:
        assert stamp and datetime.fromisoformat(stamp[1]) == oldest

    response = client.get(figure["url"])
    assert response.status_code == 200
    page = response.context["page_obj"]
    assert not response.context["filter_form"].errors
    assert page.paginator.count == len(expected)
    assert {row.pk: row.oldest_unreleased_review for row in page} == expected
    return figure, response


def test_unreleased_count_and_oldest_follow_orders_and_versions_for_each_reader(
    client,
    make_user,
    accession_orders,
    releaser,
    tech,
    cs,
    hour,
    add,
    titre,
):
    first, (initial, second) = accession_orders(23, orders=2)
    another, (earlier, later) = accession_orders(24, orders=2)
    cancelled, (oldest_but_cancelled,) = accession_orders(22)

    hour(1)
    finish(oldest_but_cancelled, tech, releaser)
    cancelled.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=cancelled.pk,
        expected_revision=cancelled.revision,
        reason="Synthetic submission entered twice.",
    )
    first_review_time = hour(2)
    finish(initial, tech, releaser)
    client.force_login(releaser)
    assert_figure_matches_list(client, {first.pk: first_review_time})

    hour(3)
    preliminary = release(releaser, first).version
    assert (preliminary.number, preliminary.kind) == (1, Kind.PRELIMINARY)
    assert_figure_matches_list(client, {})

    hour(4)
    enter(tech, second, {"RESULT": "1:128"})
    complete(tech, second)
    review(releaser, second, "returned", "Repeat the synthetic assay once.")
    assert_figure_matches_list(client, {})

    waiting_first = hour(5)
    complete(tech, second)
    review(releaser, second)
    waiting_other = hour(6)
    finish(earlier, tech, releaser)
    hour(7)
    finish(later, tech, releaser)

    grant_review(tech)
    reader = grant_review(make_user("train-multi-reader", "billing", "client_services"))
    admin = grant_review(make_user("train-admin-reader", "admin"))
    for account, selected in (
        (releaser, "pathologist"),
        (tech, "technologist"),
        (reader, "billing"),
        (reader, "client_services"),
        (admin, "admin"),
        (admin, "supervisor"),
    ):
        client.force_login(account)
        assert_figure_matches_list(
            client, {first.pk: waiting_first, another.pk: waiting_other}, selected=selected
        )

    client.force_login(releaser)
    hour(8)
    final = release(releaser, first).version
    assert (final.number, final.kind) == (2, Kind.FINAL)
    assert_figure_matches_list(client, {another.pk: waiting_other})

    hour(9)
    subject = first.subjects.get()
    added = add(accession_id=first.pk, subject=subject.pk, decision="accepted")
    (new_order,) = place(tech, added, titre)
    assert_figure_matches_list(client, {another.pk: waiting_other})
    newly_reviewed = hour(10)
    finish(new_order, tech, releaser)
    assert_figure_matches_list(client, {first.pk: newly_reviewed, another.pk: waiting_other})
    hour(11)
    next_report = release(releaser, first).version
    assert (next_report.number, next_report.kind) == (3, Kind.FINAL)
    hour(12)
    assert release(releaser, another).version.kind == Kind.FINAL
    assert_figure_matches_list(client, {})


def test_longest_waiting_first_in_the_figure_definition_matches_the_opened_list(
    client,
    accession_orders,
    releaser,
    tech,
    hour,
):
    older_receipt, (first_review,) = accession_orders(23)
    newer_receipt, (second_review,) = accession_orders(24)
    earlier = hour(2)
    finish(first_review, tech, releaser)
    later = hour(3)
    finish(second_review, tech, releaser)
    client.force_login(releaser)
    figure, opened = assert_figure_matches_list(
        client, {older_receipt.pk: earlier, newer_receipt.pk: later}
    )

    # The timestamp and membership already agree. Check the extra ordering this definition
    # promises independently of the list's normal receipt-time order.
    if "longest waiting since its review first" in figure["definition"]:
        table = (
            opened.content.decode().split('aria-label="Accessions"', 1)[1].split("</table>", 1)[0]
        )
        visible_times = re.findall(r'<time datetime="([^"]+)"', table)
        assert opened.context["page_obj"][0].pk == older_receipt.pk, (
            opened.context["sort"],
            visible_times,
        )


@pytest.mark.parametrize("audience", ["admin", "technologist", "roleless-with-grant", "portal"])
def test_ineligible_readers_never_measure_the_unreleased_figure(
    client,
    make_user,
    clinic,
    reviewed_order,
    monkeypatch,
    audience,
):
    staff = audience in ("admin", "technologist")
    if staff:
        account = make_user(f"train-no-grant-{audience}", audience)
    elif audience == "roleless-with-grant":
        account = grant_review(make_user("train-no-role"))
    else:
        account = make_user("train-portal", client=clinic)
    client.force_login(account)
    original = ListQuery.filtered

    def observe(self, user, params):
        if params.get("report") == "unreleased":
            pytest.fail("The released-report dashboard count was queried for an ineligible reader.")
        return original(self, user, params)

    monkeypatch.setattr(ListQuery, "filtered", observe)
    response = client.get(reverse("dashboard"))
    assert response.status_code == (
        200 if staff else 403 if audience == "roleless-with-grant" else 302
    )
    assert f'data-figure="{NEEDS_RELEASE}"'.encode() not in response.content
    if staff:
        assert NEEDS_RELEASE not in {figure["key"] for figure in response.context["figures"]}
        # Every staff role can still open Accessions. The grant governs the dashboard figure.
        listed = client.get(reverse("accessions:list"), {"report": "unreleased"})
        assert listed.status_code == 200
        assert [row.pk for row in listed.context["page_obj"]] == [reviewed_order.accession_id]


def test_unreleased_query_failure_does_not_hide_the_other_dashboard_figures(
    client,
    releaser,
    reviewed_order,
    second,
    tech,
    monkeypatch,
    caplog,
):
    enter(tech, second, {"RESULT": "1:128"})
    complete(tech, second)
    client.force_login(releaser)
    _, normal = view(client)
    assert normal[NEEDS_RELEASE]["count"] == 1
    assert normal[NEEDS_REVIEW]["count"] == 1
    original = ListQuery.filtered

    def fail_only_this_figure(self, user, params):
        if params.get("report") == "unreleased":
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 / 0")
        return original(self, user, params)

    with monkeypatch.context() as changed:
        changed.setattr(ListQuery, "filtered", fail_only_this_figure)
        response, figures = view(client)
    broken = figures[NEEDS_RELEASE]
    assert broken["failed"] and broken["count"] is None and broken["oldest_at"] is None
    markup = figure_html(response)
    assert "Could not be counted" in markup
    assert 'class="vr-queue-count"' not in markup
    assert figures[NEEDS_REVIEW]["count"] == normal[NEEDS_REVIEW]["count"]
    assert not figures[NEEDS_REVIEW]["failed"]
    assert NEEDS_RELEASE in caplog.text and "division by zero" not in caplog.text
    assert_figure_matches_list(
        client, {reviewed_order.accession_id: normal[NEEDS_RELEASE]["oldest_at"]}
    )
