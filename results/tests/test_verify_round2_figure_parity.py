"""Independent review figures and the lists reached by their rendered links."""

from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.auth.models import Group, Permission
from django.db.models import F
from django.test import Client
from django.test.html import parse_html
from django.urls import reverse
from django.utils import timezone

from accessions.models import Priority
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import place
from accounts.roles import ROLES
from authorizations.tests.helpers import authorize
from results.permissions import REVIEW_CAPABILITY
from results.tests.conftest import FULL_PANEL, complete, enter, grant_review, review

pytestmark = pytest.mark.django_db

WAITING = "results.waiting_for_review"
RETURNED = "results.returned_to_you"
T1 = datetime(2026, 12, 9, 20, 0, tzinfo=UTC)
T2, T3, T4, T5, T6, T7, T8, T9 = (T1 + timedelta(minutes=i) for i in range(1, 9))
RETURN_REASON = "Synthetic reason: check the specimen again."


def _elements(node):
    for child in node.children:
        if hasattr(child, "children"):
            yield child
            yield from _elements(child)


def _board(client, view):
    response = client.get(reverse("dashboard"), {"view": view})
    assert response.status_code == 200
    assert response.context["dashboard"].key == view
    figures = {figure["key"]: figure for figure in response.context["figures"]}
    rendered = {
        dict(element.attributes)["data-figure"]: element
        for element in _elements(parse_html(response.content.decode()))
        if "data-figure" in dict(element.attributes)
    }
    return figures, rendered


def _linked_rows(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    page = response.context["page_obj"]
    rows = list(page)
    assert page.paginator.count == len(rows)
    return rows


def _parity(client, board, key, expected, oldest):
    figures, rendered = board
    figure = figures[key]
    assert not figure["failed"] and figure["group"] == "now"
    links = [dict(el.attributes)["href"] for el in _elements(rendered[key]) if el.name == "a"]
    assert links == [figure["url"], *(part["url"] for part in figure["parts"])]

    rows = _linked_rows(client, links[0])
    time_field = "completed_at" if key == WAITING else "returned_at"
    assert [(row.pk, getattr(row, time_field)) for row in rows] == expected
    assert figure["count"] == len(rows)
    assert figure["oldest_at"] == oldest

    times_on_board = [
        dict(el.attributes)["datetime"] for el in _elements(rendered[key]) if el.name == "time"
    ]
    assert [datetime.fromisoformat(value) for value in times_on_board] == (
        [oldest] if oldest else []
    )
    if key == WAITING:
        (stat,) = figure["parts"]
        assert stat["key"] == "stat"
        stat_rows = _linked_rows(client, links[1])
        assert [row.pk for row in stat_rows] == [
            row.pk for row in rows if row.priority == Priority.STAT
        ]
        assert stat["count"] == len(stat_rows)
    else:
        assert not figure["parts"]


def _at(monkeypatch, instant, action, *args):
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: instant)
        return action(*args)


def test_figures_track_each_readers_links_through_returns_and_reviews(
    authorize_review, add, tech, panel, value, make_result_user, reviewer, monkeypatch
):
    tech = authorize_review(tech)
    changer = authorize_review(make_result_user("figure-changer", "pathologist"))
    entrant_browser, reviewer_browser, changer_browser = (Client() for _ in range(3))
    entrant_browser.force_login(tech)
    reviewer_browser.force_login(reviewer)
    changer_browser.force_login(changer)

    def new_order(author, priority=Priority.ROUTINE):
        (order,) = place(tech, add(decision="accepted"), panel, priority=priority)
        enter(author, order, dict(FULL_PANEL, HW=value("NEG").pk))
        return order

    legacy = new_order(changer)
    # The upgrade leaves legacy complete orders without a completion event undated.
    OrderedTest.objects.filter(pk=legacy.pk).update(
        status=OrderStatus.COMPLETE, revision=F("revision") + 1
    )
    routine = new_order(tech)
    stat = new_order(tech, Priority.STAT)
    new_order(tech)  # In progress, with no return: absent from both lists.
    _at(monkeypatch, T1, complete, tech, routine)
    _at(monkeypatch, T2, complete, tech, stat)

    def check(browser, view, *, waiting, returned):
        board = _board(browser, view)
        _parity(browser, board, WAITING, *waiting)
        _parity(browser, board, RETURNED, *returned)

    check(
        reviewer_browser,
        "pathologist",
        waiting=([(stat.pk, T2), (legacy.pk, None), (routine.pk, T1)], None),
        returned=([], None),
    )
    check(
        changer_browser,
        "pathologist",
        waiting=([(stat.pk, T2), (routine.pk, T1)], T1),
        returned=([], None),
    )

    enter(changer, routine, {"ALB": "40.0"}, reason="Synthetic reason: read again.")
    _parity(changer_browser, _board(changer_browser, "pathologist"), WAITING, [(stat.pk, T2)], T2)
    _at(monkeypatch, T3, review, reviewer, routine, "returned", RETURN_REASON)
    _at(monkeypatch, T4, review, reviewer, stat, "returned", RETURN_REASON)
    check(
        entrant_browser,
        "technologist",
        waiting=([(legacy.pk, None)], None),
        returned=([(stat.pk, T4), (routine.pk, T3)], T3),
    )
    check(changer_browser, "pathologist", waiting=([], None), returned=([(routine.pk, T3)], T3))
    check(reviewer_browser, "pathologist", waiting=([(legacy.pk, None)], None), returned=([], None))

    enter(tech, routine, {"ALB": "31.5"}, reason="Synthetic reason: confirmed the first reading.")
    _at(monkeypatch, T5, complete, tech, routine)
    check(changer_browser, "pathologist", waiting=([], None), returned=([], None))
    check(
        reviewer_browser,
        "pathologist",
        waiting=([(legacy.pk, None), (routine.pk, T5)], None),
        returned=([], None),
    )

    _at(monkeypatch, T6, review, reviewer, routine, "returned", RETURN_REASON)
    check(
        entrant_browser,
        "technologist",
        waiting=([(legacy.pk, None)], None),
        returned=([(stat.pk, T4), (routine.pk, T6)], T4),
    )
    check(changer_browser, "pathologist", waiting=([], None), returned=([(routine.pk, T6)], T6))
    _at(monkeypatch, T7, complete, tech, routine)
    _at(monkeypatch, T8, review, reviewer, legacy)
    check(reviewer_browser, "pathologist", waiting=([(routine.pk, T7)], T7), returned=([], None))
    _at(monkeypatch, T9, review, reviewer, routine)
    check(reviewer_browser, "pathologist", waiting=([], None), returned=([], None))
    check(entrant_browser, "technologist", waiting=([], None), returned=([(stat.pk, T4)], T4))


def test_figure_visibility_tracks_the_selected_dashboard_and_review_grant(
    authorize_review, client, make_user, clinic, order, complete_order_of, sup
):
    complete_order_of(order)
    review_group = Group.objects.create(name="Synthetic review capability")
    review_group.permissions.add(
        Permission.objects.get(content_type__app_label="accounts", codename=REVIEW_CAPABILITY)
    )
    completion = order.completions.get().completed_at
    for role in ROLES:
        user = make_user(f"figure-visibility-{role}", role)
        client.force_login(user)
        denied, rendered = _board(client, role)
        assert WAITING not in denied and WAITING not in rendered
        assert (RETURNED in denied) == (role in {"technologist", "pathologist"})
        assert client.get(reverse("results:review-queue")).status_code == 403
        user.groups.add(review_group)
        authorize(sup, user, test=order.test, action="review")
        _parity(client, _board(client, role), WAITING, [(order.pk, completion)], completion)

    user = authorize_review(make_user("figure-multirole", "billing", "technologist"))
    client.force_login(user)
    for role in ("billing", "technologist"):
        board = _board(client, role)
        _parity(client, board, WAITING, [(order.pk, completion)], completion)
        assert (RETURNED in board[0]) == (role == "technologist")

    roleless = grant_review(make_user("figure-capability-only"))
    client.force_login(roleless)
    assert client.get(reverse("dashboard")).status_code == 403
    assert client.get(reverse("results:review-queue")).status_code == 403
    assert client.get(reverse("results:returned")).status_code == 403

    client.force_login(make_user("figure-portal", client=clinic))
    assert client.get(reverse("dashboard")).url == reverse("portal:home")
    assert client.get(reverse("results:review-queue")).status_code == 403
    assert client.get(reverse("results:returned")).status_code == 403
