"""Independent audience matrix on an order with saved results and a valid pending edit."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.db import connection, connections
from django.urls import reverse

from accessions.order_models import OrderStatus
from core.grids import GridRequest
from core.models import AuditEvent
from results import views
from results.models import OrderComment, Result, ResultRevision
from results.tests.conftest import complete, enter
from results.tests.test_views import post_data

pytestmark = pytest.mark.django_db

ENTRANTS = ("admin", "supervisor", "technologist", "pathologist")
STAFF = (*ENTRANTS, "billing", "client_services")
AUDIENCES = (
    *STAFF,
    "no-role",
    "superuser-no-role",
    "own-portal",
    "other-portal",
    "inactive",
    "anonymous",
)
FIRST = "Synthetic entry recorded for the review."
NEXT = "Synthetic entry checked a second time."
COMMENT = "Synthetic order comment."


@pytest.fixture(params=AUDIENCES)
def audience(request, make_result_user, clinic, other):
    name = request.param
    if name == "anonymous":
        account = AnonymousUser()
    elif name == "inactive":
        account = make_result_user("review-inactive", "technologist", is_active=False)
    elif name == "superuser-no-role":
        account = make_result_user("review-console", is_staff=True, is_superuser=True)
    elif name == "own-portal":
        account = make_result_user("review-own-portal", client=clinic)
    elif name == "other-portal":
        account = make_result_user("review-other-portal", client=other)
    else:
        account = make_result_user(f"review-{name}", *((name,) if name in STAFF else ()))
    return name, account


@pytest.fixture
def filled(tech, order, value):
    values = {"ALB": "1.0", "GLU": "2.00", "RATIO": "3", "HW": value("NEG").pk, "NOTE": FIRST}
    enter(tech, order, values, comment=COMMENT)
    order.refresh_from_db()
    return values


def assert_refused(response, name):
    if name in ("inactive", "anonymous"):
        assert response.status_code == 302
        assert urlsplit(response["Location"]).path == reverse("account_login")
    else:
        assert response.status_code in (403, 404)
    assert FIRST.encode() not in response.content
    assert COMMENT.encode() not in response.content
    assert b'id="results-heading"' not in response.content
    assert b'id="order-results-heading"' not in response.content


def test_all_addresses_and_both_panels_get_and_post(client, order, clinpath, audience, filled):
    name, account = audience
    if account.is_authenticated:
        client.force_login(account)
    index_url = reverse("results:worklists")
    section_url = reverse("results:worklist", args=[clinpath.pk])
    results_url = reverse("results:order", args=[order.pk])
    entry_url = reverse("results:enter", args=[order.pk])
    complete_url = reverse("results:complete", args=[order.pk])
    accession_url = reverse("accessions:detail", args=[order.accession_id])
    order_url = reverse("accessions:order-detail", args=[order.pk])
    data = post_data(
        order, {**filled, "NOTE": NEXT}, comment=COMMENT, reason="Synthetic verification."
    )
    revision = order.revision

    for url, marker in (
        (index_url, section_url),
        (section_url, results_url),
        (results_url, FIRST),
        (accession_url, 'id="results-heading"'),
        (order_url, FIRST),
    ):
        for verb in ("get", "post"):
            response = getattr(client, verb)(url, data if verb == "post" else {})
            if name not in STAFF:
                assert_refused(response, name)
                continue
            if verb == "post" and response.status_code == 405:
                continue
            assert response.status_code == 200, (url, verb)
            html = response.content.decode()
            assert marker in html, (url, verb)
            if url in (accession_url, results_url):
                assert (f'href="{entry_url}"' in html) == (name in ENTRANTS)
            if url == results_url:
                assert (f'href="{complete_url}"' in html) == (name in ENTRANTS)
            if url == order_url:
                assert 'id="order-results-heading"' in html and results_url in html
    order.refresh_from_db()
    assert order.revision == revision
    assert Result.objects.get(order=order, component__code="NOTE").value_text == FIRST

    for url in (entry_url, complete_url):
        response = client.get(url)
        if name in ENTRANTS:
            assert response.status_code == 200
            assert FIRST.encode() in response.content
        else:
            assert_refused(response, name)

    entry = client.post(entry_url, data)
    order.refresh_from_db()
    finish = client.post(complete_url, {"expected_revision": order.revision})
    order.refresh_from_db()
    if name in ENTRANTS:
        assert entry.status_code == finish.status_code == 302
        assert entry["Location"] == finish["Location"] == results_url
        assert order.status == OrderStatus.COMPLETE
        assert order.revision == revision + 2
        assert Result.objects.get(order=order, component__code="NOTE").changed_by_id == account.pk
    else:
        assert_refused(entry, name)
        assert_refused(finish, name)
        assert order.revision == revision
        assert order.status == OrderStatus.IN_PROGRESS
        assert ResultRevision.objects.filter(result__order=order).count() == 5


def test_direct_save_and_completion_for_each_audience(order, audience, filled):
    name, account = audience
    revision = order.revision
    if name in ENTRANTS:
        enter(
            account, order, {"NOTE": NEXT}, comment="Synthetic changed comment.", reason="Checked."
        )
        complete(account, order)
        order.refresh_from_db()
        assert order.status == OrderStatus.COMPLETE and order.revision == revision + 2
        assert Result.objects.get(order=order, component__code="NOTE").changed_by_id == account.pk
        assert OrderComment.objects.get(order=order).written_by_id == account.pk
    else:
        initial_events = AuditEvent.objects.count()
        with pytest.raises(PermissionDenied):
            enter(
                account,
                order,
                {"NOTE": NEXT},
                comment="Synthetic changed comment.",
                reason="Checked.",
            )
        with pytest.raises(PermissionDenied):
            complete(account, order)
        order.refresh_from_db()
        assert order.status == OrderStatus.IN_PROGRESS and order.revision == revision
        assert ResultRevision.objects.filter(result__order=order).count() == 5
        assert OrderComment.objects.get(order=order).text == COMMENT
        assert AuditEvent.objects.count() == initial_events


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("route", "record", "authorize", "read"),
    [
        ("order", "order", "require_staff", "_read"),
        ("enter", "order", "require_entrant", "_read"),
        ("complete", "order", "require_entrant", "_read"),
        ("worklists", None, "require_staff", "worklist_sections"),
        ("worklist", "section", "require_staff", "scheduled_orders"),
    ],
)
def test_account_decision_and_page_data_share_a_snapshot(
    client, monkeypatch, order, tech, clinpath, route, record, authorize, read
):
    """Trace an authorized request. A check in autocommit cannot share the data's snapshot."""
    decisions = []
    readings = []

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

    observe(authorize, decisions)
    observe(read, readings)
    client.force_login(tech)
    pk = {"order": order.pk, "section": clinpath.pk, None: None}[record]
    response = client.get(reverse(f"results:{route}", args=[pk] if record else []))
    assert response.status_code == 200
    assert any(
        checked == queried and checked[1] in ("repeatable read", "serializable")
        for checked in decisions
        for queried in readings
    ), {"role_check": decisions, "data_read": readings}


@pytest.mark.django_db(transaction=True)
def test_worklist_rows_agree_with_count_when_an_order_finishes(
    client, monkeypatch, order, clinpath, tech, sup, filled
):
    """Complete the only order after the count and before Django evaluates the page's rows."""

    def finish():
        try:
            complete(sup, order)
        finally:
            connections.close_all()

    paginate = GridRequest.page

    def finish_after_count(grid, queryset, columns):
        page = paginate(grid, queryset, columns)
        assert page.paginator.count == 1
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(finish).result()
        return page

    monkeypatch.setattr(GridRequest, "page", finish_after_count)
    client.force_login(tech)
    response = client.get(reverse("results:worklist", args=[clinpath.pk]))
    assert response.status_code == 200
    order.refresh_from_db()
    assert order.status == OrderStatus.COMPLETE
    page = response.context["page_obj"]
    assert len(page.object_list) == page.paginator.count
    assert f'href="{reverse("results:order", args=[order.pk])}"' in response.content.decode()
