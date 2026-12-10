"""Rule 29 on the review page: a decision given back after a session limit is saved against the
page as it stood when it was typed (accounts.kept: the order's revision in `kept_revision`, the
claim of the accession, specimen and comment in `kept_claim`).

Each test ends the session for real (its row moved past the inactivity limit, then a request),
sends what was typed to the keep address as the page's script does, lets another person change the
order or its comment, signs in again, opens the page (given back) and posts it as drawn: refused as
changed, with the typing kept and nothing saved. A copy given back when nothing changed saves."""

import json
from datetime import timedelta

import pytest
from django.db.models.functions import Now
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.test_premises_kept_typing import kept_token
from accessions.tests.test_views import drawn_value
from accounts.models import AccountSession, KeptDraft
from results import reviews
from results.models import Review
from results.tests.conftest import enter, write_comment

pytestmark = pytest.mark.django_db

INACTIVITY = timedelta(minutes=30)
TYPED = "Synthetic reason typed before the session limit: check the ratio against glucose."


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


def end_session_and_keep(client, user, token, values):
    """The session passes its inactivity limit (its last activity moved well before it: the
    fixtures before take a few seconds); the page sends what was typed to the keep address, as
    static/js/session.js does once it learns that."""
    open_rows = AccountSession.objects.filter(user=user, ended_at__isnull=True)
    # By the database's clock, which the limit is measured by (the test clock may be patched).
    moved = open_rows.update(last_active_at=Now() - INACTIVITY - timedelta(minutes=5))
    assert moved == 1
    assert client.get(reverse("dashboard")).status_code == 302  # the limit ends it: to sign in
    assert AccountSession.objects.filter(user=user).latest("pk").ended_at is not None
    answer = client.post(
        reverse("account-session-keep"),
        json.dumps({"forms": [{"token": token, "values": values}]}),
        content_type="application/json",
    )
    assert answer.json()["kept"] == 1
    assert KeptDraft.objects.filter(user=user).count() == 1


def type_and_lose_the_session(client, reviewer, order):
    url = reverse("results:review", args=[order.pk])
    client.force_login(reviewer)
    page = client.get(url)
    drawn = {
        "expected_revision": drawn_value(page, "expected_revision"),
        "shown": drawn_value(page, "shown"),
    }
    assert drawn["shown"]
    end_session_and_keep(
        client,
        reviewer,
        kept_token(page),
        {"decision": "returned", "reason": TYPED, "shown": drawn["shown"]},
    )
    return url, drawn


def given_back(client, reviewer, url):
    client.force_login(reviewer)
    page = client.get(url)
    content = page.content.decode()
    assert TYPED in content
    return page, {
        "expected_revision": drawn_value(page, "expected_revision"),
        "shown": drawn_value(page, "shown"),
        "decision": "returned",
        "reason": TYPED,
    }


def test_a_decision_given_back_after_a_change_of_the_values_is_refused(client, done, reviewer, sup):
    url, drawn = type_and_lose_the_session(client, reviewer, done)
    enter(sup, done, {"ALB": "29.0"}, reason="Synthetic reason: read again.")
    page, data = given_back(client, reviewer, url)
    assert data["expected_revision"] == drawn["expected_revision"]  # as typed against
    refused = client.post(url, data)
    assert refused.status_code == 200
    assert reviews.ORDER_CHANGED in refused.context["form"].non_field_errors()
    assert TYPED in refused.content.decode()
    assert not Review.objects.exists()
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.COMPLETE


def test_a_decision_given_back_after_the_comment_changed_is_refused(client, done, reviewer, tech):
    url, drawn = type_and_lose_the_session(client, reviewer, done)
    write_comment(tech, done, "Synthetic comment written while the session was lost.")
    page, data = given_back(client, reviewer, url)
    assert data["shown"] == drawn["shown"]  # the claim as typed against, not the current one
    refused = client.post(url, data)
    assert refused.status_code == 200
    assert reviews.COMMENT_CHANGED in refused.context["form"].non_field_errors()
    assert TYPED in refused.content.decode()
    assert not Review.objects.exists()


def test_a_decision_given_back_with_nothing_changed_saves(client, done, reviewer):
    url, _drawn = type_and_lose_the_session(client, reviewer, done)
    page, data = given_back(client, reviewer, url)
    saved = client.post(url, data)
    assert saved.status_code == 302
    (row,) = Review.objects.all()
    assert (row.decision, row.reason) == ("returned", TYPED)
