"""Third review (2026-12-10): authorization on the direct address of every results page, the
comment page included (the earlier audience matrix predates it), for every audience; a POST by an
audience that may not enter writes nothing and leaves no audit event (AGENTS.md 4)."""

from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.urls import reverse

from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from core.models import AuditEvent
from results import services, views
from results.models import OrderComment, Result, ResultRevision
from results.tests.conftest import enter, write_comment
from results.tests.test_views import post_data

pytestmark = pytest.mark.django_db

ENTRANTS = ("admin", "supervisor", "technologist", "pathologist")
STAFF = (*ENTRANTS, "billing", "client_services")
AUDIENCES = (*STAFF, "no-role", "own-portal", "other-portal", "inactive", "anonymous")
COMMENT = "Synthetic comment for the access review."
NOTE = "Synthetic note for the access review."


@pytest.fixture(params=AUDIENCES)
def audience(request, make_result_user, clinic, other):
    name = request.param
    if name == "anonymous":
        return name, AnonymousUser()
    if name == "inactive":
        return name, make_result_user("review3-inactive", "technologist", is_active=False)
    if name == "own-portal":
        return name, make_result_user("review3-own-portal", client=clinic)
    if name == "other-portal":
        return name, make_result_user("review3-other-portal", client=other)
    return name, make_result_user(f"review3-{name}", *((name,) if name in STAFF else ()))


@pytest.fixture
def started(tech, order):
    enter(tech, order, {"NOTE": NOTE})
    write_comment(tech, order, COMMENT)
    order.refresh_from_db()
    return order


def refused(response, name):
    if name in ("inactive", "anonymous"):
        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("account_login")
    else:
        assert response.status_code in (403, 404), response.status_code
    body = response.content.decode()
    assert COMMENT not in body and NOTE not in body


def snapshot(order):
    order = OrderedTest.objects.get(pk=order.pk)
    held = OrderComment.objects.get(order=order)
    return (
        order.revision,
        order.status,
        (held.text, held.revision),
        ResultRevision.objects.filter(result__order=order).count(),
        AuditEvent.objects.count(),
    )


def test_every_results_address_for_every_audience(client, audience, started, clinpath):
    name, account = audience
    order = started
    if account.is_authenticated:
        client.force_login(account)
    reads = [
        reverse("results:worklists"),
        reverse("results:worklist", args=[clinpath.pk]),
        reverse("results:order", args=[order.pk]),
    ]
    writes = {
        "enter": reverse("results:enter", args=[order.pk]),
        "comment": reverse("results:comment", args=[order.pk]),
        "complete": reverse("results:complete", args=[order.pk]),
    }
    for url in reads:
        response = client.get(url)
        if name in STAFF:
            assert response.status_code == 200, url
        else:
            refused(response, name)
    for url in writes.values():
        response = client.get(url)
        if name in ENTRANTS:
            assert response.status_code == 200, url
        else:
            refused(response, name)

    before = snapshot(order)
    posts = {
        "enter": post_data(order, {"NOTE": "Synthetic changed note."}, reason="Synthetic."),
        "comment": {
            "expected_revision": "1",
            "text": "Synthetic changed comment.",
            "reason": "Synthetic.",
        },
        "complete": {"expected_revision": str(order.revision)},
    }
    if name in ENTRANTS:
        return  # entrants' saves are covered by the earlier matrix and by the comment tests
    for route, url in writes.items():
        refused(client.post(url, posts[route]), name)
    assert snapshot(order) == before


def test_an_entrant_saves_the_comment_and_a_reader_cannot(client, make_result_user, started):
    order = started
    url = reverse("results:comment", args=[order.pk])
    for role in ("billing", "client_services"):
        client.force_login(make_result_user(f"review3-read-{role}", role))
        before = snapshot(order)
        response = client.post(
            url,
            {"expected_revision": "1", "text": "Synthetic reader text.", "reason": "Synthetic."},
        )
        assert response.status_code == 403
        assert snapshot(order) == before
    client.force_login(make_result_user("review3-path", "pathologist"))
    response = client.post(
        url, {"expected_revision": "1", "text": "Synthetic pathologist text.", "reason": "Why."}
    )
    assert response.status_code == 302
    assert OrderComment.objects.get(order=order).text == "Synthetic pathologist text."


def test_a_cancelled_accession_closes_every_write_page_for_staff(client, cs, tech, started):
    order = started
    accession = order.accession
    accession.refresh_from_db()
    client.force_login(tech)
    pages = {
        route: reverse(f"results:{route}", args=[order.pk])
        for route in ("enter", "comment", "complete")
    }
    drawn = {
        "enter": post_data(order, {"NOTE": "Synthetic changed note."}, reason="Synthetic."),
        "comment": {"expected_revision": "1", "text": "Synthetic late text.", "reason": "Late."},
        "complete": {"expected_revision": str(order.revision)},
    }
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic duplicate accession.",
    )
    before = snapshot(order)
    results_page = client.get(reverse("results:order", args=[order.pk]))
    assert results_page.status_code == 200
    html = results_page.content.decode()
    assert "Accession cancelled" in html
    for url in pages.values():
        assert f'href="{url}"' not in html
        response = client.get(url)
        assert response.status_code == 302
        assert response["Location"] == reverse("results:order", args=[order.pk])
    for route, url in pages.items():
        response = client.post(url, drawn[route])
        assert response.status_code == 200, route
        assert services.CANCELLED_ACCESSION in response.context["form"].non_field_errors(), route
    assert snapshot(order) == before
    assert Result.objects.get(order=order).value_text == NOTE


@pytest.mark.django_db(transaction=True)
def test_the_comment_page_checks_the_role_in_its_reading(client, monkeypatch, order, tech):
    """As the earlier review asked of the other pages (ER-11): the role check and what the page
    reads come from one snapshot."""
    decisions, readings = [], []

    def observe(function, records):
        original = getattr(views, function)

        def observed(*args, **kwargs):
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_current_xact_id()::text, current_setting('transaction_isolation')"
                )
                records.append(cursor.fetchone())
            return original(*args, **kwargs)

        monkeypatch.setattr(views, function, observed)

    observe("require_entrant", decisions)
    observe("comment_of", readings)
    client.force_login(tech)
    response = client.get(reverse("results:comment", args=[order.pk]))
    assert response.status_code == 200
    assert any(
        checked == read and checked[1] in ("repeatable read", "serializable")
        for checked in decisions
        for read in readings
    ), {"role_check": decisions, "data_read": readings}
