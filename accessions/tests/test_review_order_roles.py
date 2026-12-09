"""Independent checks of the documented order permissions and narrative history."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.utils.html import escape

from accessions.models import PERSON_NOTE
from accessions.order_models import OrderedTest, OrderStatus
from clients.models import PortalAccess
from core.models import AuditEvent

from .order_fixtures import cancel, place
from .test_order_views import hidden, order_data

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db

NONE, READ, ORDER, CANCEL = range(4)
AUDIENCES = (
    ("admin", CANCEL),
    ("supervisor", CANCEL),
    ("client_services", CANCEL),
    ("technologist", ORDER),
    ("pathologist", READ),
    ("billing", READ),
    ("multiple_roles", ORDER),
    ("roleless", NONE),
    ("console_superuser", NONE),
    ("inactive_supervisor", NONE),
    ("portal_same_client", NONE),
    ("portal_other_client", NONE),
    ("anonymous", NONE),
)


@pytest.fixture(params=[pytest.param((name, level), id=name) for name, level in AUDIENCES])
def audience(request, make_user, clinic, other):
    name, level = request.param
    if name == "anonymous":
        actor = AnonymousUser()
    elif name.startswith("portal_"):
        organization = clinic if name == "portal_same_client" else other
        actor = make_user(name, client=organization)
        PortalAccess.objects.create(user=actor, client=organization, whole_organization=True)
    elif name == "roleless":
        actor = make_user(name)
    elif name == "console_superuser":
        actor = make_user(name, is_staff=True, is_superuser=True)
    elif name == "inactive_supervisor":
        actor = make_user(name, "supervisor", is_active=False)
    elif name == "multiple_roles":
        actor = make_user(name, "technologist", "billing")
    else:
        actor = make_user(name, name)
    return actor, level


def assert_refused(response, actor, url):
    if actor.is_authenticated and actor.is_active:
        assert response.status_code == 403, url
    else:
        assert response.status_code == 302, url
        assert_sign_in_destination(response["Location"], url)


def assert_sign_in_destination(destination, url):
    location = urlsplit(destination)
    assert location.path == reverse("account_login"), url
    assert parse_qs(location.query)["next"] == [url]


def assert_dialog_fragment(response, url):
    assert response.status_code == 200, url
    assert "X-VR-Form" in response["Vary"]
    assert b"<!doctype html>" not in response.content.lower()
    assert b"data-vr-form-page" in response.content
    assert f'data-vr-form-url="{url}"'.encode() in response.content
    assert b"csrfmiddlewaretoken" in response.content
    assert "HX-Redirect" not in response


def dialog_redirect(response):
    assert response.status_code == 204
    assert "Location" not in response
    assert "X-VR-Form" in response["Vary"]
    return response["HX-Redirect"]


def order_event(order, action):
    return AuditEvent.objects.get(
        object_type="accessions.orderedtest", object_id=str(order.pk), action=action
    )


def order_state():
    orders = OrderedTest.objects.order_by("pk").values()
    events = AuditEvent.objects.filter(object_type="accessions.orderedtest").order_by("pk").values()
    return list(orders), list(events)


def test_order_pages_and_actions_follow_the_documented_roles(
    client, audience, cs, specimen, chem, titre, clinpath
):
    actor, level = audience
    (order,) = place(cs, specimen, chem)
    if actor.is_authenticated:
        client.force_login(actor)
    accession_url = reverse("accessions:detail", args=[specimen.accession_id])
    specimen_url = reverse("accessions:specimen-detail", args=[specimen.pk])
    detail_url = reverse("accessions:order-detail", args=[order.pk])
    index_url = reverse("accessions:worklists")
    worklist_url = reverse("accessions:worklist", args=[clinpath.pk])
    add_url = reverse("accessions:order-add", args=[specimen.pk])
    cancel_url = reverse("accessions:order-cancel", args=[order.pk])
    before = order_state()
    pages = (
        (accession_url, chem.name),
        (specimen_url, chem.name),
        (detail_url, "Test ordered"),
        (index_url, clinpath.name),
        (worklist_url, chem.name),
    )
    for url, label in pages:
        response = client.get(url)
        if level < READ:
            assert_refused(response, actor, url)
            continue
        assert response.status_code == 200, url
        page = response.content.decode()
        assert label in page, url
        if url in (accession_url, specimen_url):
            assert (f'href="{add_url}"' in page) == (level >= ORDER), url
        if url == detail_url:
            assert (f'href="{cancel_url}"' in page) == (level >= CANCEL), url
    assert order_state() == before

    add_form = client.get(add_url)
    if level >= ORDER:
        assert add_form.status_code == 200
        page = add_form.content.decode()
        claim = {field: hidden(page, field) for field in ("expected_revision", "shown")}
        response = client.post(add_url, order_data(claim, tests=[titre]))
        assert response.status_code == 302
        assert response["Location"] == accession_url
        added = OrderedTest.objects.get(specimen=specimen, test=titre)
        assert (added.status, added.ordered_by_id) == (OrderStatus.ORDERED, actor.pk)
        assert order_event(added, "orderedtest.ordered").actor_id == actor.pk
    else:
        assert_refused(add_form, actor, add_url)
        assert_refused(client.post(add_url), actor, add_url)
        assert order_state() == before

    before = order_state()
    cancel_form = client.get(cancel_url)
    reason = "The laboratory no longer needs this order."
    if level >= CANCEL:
        assert cancel_form.status_code == 200
        revision = hidden(cancel_form.content.decode(), "expected_revision")
        response = client.post(cancel_url, {"expected_revision": revision, "reason": reason})
        assert response.status_code == 302
        assert response["Location"] == detail_url
        order.refresh_from_db()
        assert (order.status, order.cancelled_by_id) == (OrderStatus.CANCELLED, actor.pk)
        event = order_event(order, "orderedtest.cancelled")
        assert (event.actor_id, event.reason) == (actor.pk, reason)
    else:
        assert_refused(cancel_form, actor, cancel_url)
        assert_refused(client.post(cancel_url), actor, cancel_url)
        assert order_state() == before


def test_order_dialogs_follow_the_documented_roles(client, audience, cs, specimen, chem, titre):
    actor, level = audience
    (order,) = place(cs, specimen, chem)
    if actor.is_authenticated:
        client.force_login(actor)
    headers = {"X-VR-Form": "1"}
    add_url = reverse("accessions:order-add", args=[specimen.pk])
    cancel_url = reverse("accessions:order-cancel", args=[order.pk])
    for action_url, required_level in ((add_url, ORDER), (cancel_url, CANCEL)):
        before = order_state()
        form = client.get(action_url, headers=headers)
        if level < required_level:
            for response in (form, client.post(action_url, headers=headers)):
                if actor.is_authenticated and actor.is_active:
                    assert_refused(response, actor, action_url)
                    assert b"You do not have access to this page" in response.content
                    assert b'name="expected_revision"' not in response.content
                    assert "HX-Redirect" not in response
                else:
                    assert_sign_in_destination(dialog_redirect(response), action_url)
            assert order_state() == before
            continue

        assert_dialog_fragment(form, action_url)
        page = form.content.decode()
        revision = hidden(page, "expected_revision")
        if action_url == add_url:
            claim = {"expected_revision": revision, "shown": hidden(page, "shown")}
            draft = "Repeat requested after a review of the worksheet."
            invalid_data = order_data(claim, reason=draft)
            valid_data = order_data(claim, tests=[titre])
            destination = reverse("accessions:detail", args=[specimen.accession_id])
            invalid_field = "tests"
        else:
            invalid_data = {"expected_revision": revision, "reason": ""}
            valid_data = {**invalid_data, "reason": "The laboratory no longer needs this order."}
            destination = reverse("accessions:order-detail", args=[order.pk])
            invalid_field = "reason"

        invalid = client.post(action_url, invalid_data, headers=headers)
        assert_dialog_fragment(invalid, action_url)
        assert invalid_field in invalid.context["form"].errors
        if action_url == add_url:
            assert draft in invalid.content.decode()
        assert order_state() == before

        saved = client.post(action_url, valid_data, headers=headers)
        assert dialog_redirect(saved) == destination
        if action_url == add_url:
            added = OrderedTest.objects.get(specimen=specimen, test=titre)
            assert (added.status, added.ordered_by_id) == (OrderStatus.ORDERED, actor.pk)
            assert order_event(added, "orderedtest.ordered").actor_id == actor.pk
        else:
            order.refresh_from_db()
            assert (order.status, order.cancelled_by_id) == (OrderStatus.CANCELLED, actor.pk)
            assert order_event(order, "orderedtest.cancelled").actor_id == actor.pk


def test_order_read_pages_require_staff_on_post_and_do_not_save(
    client, audience, cs, specimen, chem, clinpath
):
    actor, level = audience
    (order,) = place(cs, specimen, chem)
    if actor.is_authenticated:
        client.force_login(actor)
    before = order_state()
    pages = (
        (reverse("accessions:order-detail", args=[order.pk]), "Test ordered"),
        (reverse("accessions:worklists"), clinpath.name),
        (reverse("accessions:worklist", args=[clinpath.pk]), chem.name),
    )
    for url, label in pages:
        response = client.post(url)
        if level >= READ:
            assert response.status_code == 200, url
            assert label in response.content.decode(), url
        else:
            assert_refused(response, actor, url)
    assert order_state() == before


def test_order_services_check_the_documented_roles(audience, cs, specimen, chem, titre):
    actor, level = audience
    (order,) = place(cs, specimen, chem)
    before = order_state()
    if level >= ORDER:
        (added,) = place(actor, specimen, titre)
        assert (added.ordered_by_id, added.test_id) == (actor.pk, titre.pk)
        assert order_event(added, "orderedtest.ordered").actor_id == actor.pk
    else:
        with pytest.raises(PermissionDenied):
            place(actor, specimen, titre)
        assert order_state() == before

    before = order_state()
    if level >= CANCEL:
        cancelled = cancel(actor, order)
        assert (cancelled.status, cancelled.cancelled_by_id) == (OrderStatus.CANCELLED, actor.pk)
        assert order_event(order, "orderedtest.cancelled").actor_id == actor.pk
    else:
        with pytest.raises(PermissionDenied):
            cancel(actor, order)
        assert order_state() == before


def test_order_reasons_render_as_text_and_keep_the_original_wording_in_history(
    client, make_user, tech, specimen, cbc, sup
):
    # Use comparison symbols and quotation marks typical of laboratory notes.
    outside_reason = 'Review requested for volume < 5 mL & labelled "repeat".'
    cancellation_reason = "A replacement > 5 mL arrived & the bench's plan changed."
    reader = make_user("history-reader", "pathologist")

    client.force_login(tech)
    add_url = reverse("accessions:order-add", args=[specimen.pk])
    add_form = client.get(add_url)
    assert add_form.status_code == 200
    page = add_form.content.decode()
    assert escape(PERSON_NOTE) in page
    claim = {field: hidden(page, field) for field in ("expected_revision", "shown")}
    response = client.post(add_url, order_data(claim, other=[cbc], reason=outside_reason))
    assert response.status_code == 302
    order = OrderedTest.objects.get(specimen=specimen, test=cbc)
    assert order.outside_reason == outside_reason
    ordered = order_event(order, "orderedtest.ordered")
    assert ordered.actor_id == tech.pk
    assert ordered.after["outside_reason"] == outside_reason

    client.force_login(sup)
    cancel_url = reverse("accessions:order-cancel", args=[order.pk])
    cancel_form = client.get(cancel_url)
    assert cancel_form.status_code == 200
    page = cancel_form.content.decode()
    assert escape(PERSON_NOTE) in page
    revision = hidden(page, "expected_revision")
    response = client.post(
        cancel_url, {"expected_revision": revision, "reason": cancellation_reason}
    )
    assert response.status_code == 302
    order.refresh_from_db()
    assert order.cancel_reason == cancellation_reason
    cancelled = order_event(order, "orderedtest.cancelled")
    assert cancelled.actor_id == sup.pk
    assert cancelled.reason == cancellation_reason
    assert cancelled.before == ordered.after
    assert cancelled.after["outside_reason"] == outside_reason
    assert cancelled.after["cancel_reason"] == cancellation_reason
    assert cancelled.after["cancelled_at"] == order.cancelled_at.isoformat()
    assert ordered.after["ordered_at"] == order.ordered_at.isoformat()
    for state in (ordered.after, cancelled.before, cancelled.after):
        assert tech.email not in str(state)
        assert sup.email not in str(state)

    client.force_login(reader)
    response = client.get(reverse("accessions:order-detail", args=[order.pk]))
    assert response.status_code == 200
    page = response.content.decode()
    for reason in (outside_reason, cancellation_reason):
        assert page.count(escape(reason)) >= 2  # The notice and the history entry.
        assert reason not in page
