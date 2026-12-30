"""The form of a client portal account's access in the person's language (core.language): its title,
fields, help, choices, notices, history and every refusal a person can meet are translated, while
names, site codes and typed reasons stay as entered. What is stored and audited does not change."""

import re
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from accessions.tests.language_fixtures import CHOSEN, in_words, left_in_english, main_part, shown
from accessions.tests.language_fixtures import texts as texts_of
from accounts import grant_ends
from clients import services
from clients.forms import NO_SITE, PortalAccessForm
from clients.models import ClientContact, ClientSite, PortalAccess
from clients.services import set_portal_access
from core.forms import REASON_HELP
from core.models import AuditEvent

from .test_site_contact_form_languages import (
    DIALOG,
    EVERY,
    NOT_LISTED,
    REASON,
    errors_of,
    in_the_language,
    own_words,
)

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

NOT_OFFERED = (
    "Select a valid choice. That choice is not one of the available choices."  # a contact's
)
NOT_SET = "Until its access is saved, this account sees only what it sends itself."
ENDED = (
    "The last day of this access has passed, so the account sees only what it sent itself. Choose "
    "a later last day, or clear it, to give the access again."
)
FORM = (
    "Client organizations",
    "No linked contact",
    "The whole organization",
    "Listed sites only",
    "Save access",
    "Cancel",
    *(
        str(text)
        for name in ("contact", "scope", "sites", "last_day")
        for text in (
            PortalAccessForm.base_fields[name].label,
            PortalAccessForm.base_fields[name].help_text,
        )
    ),
)


@pytest.fixture
def manager(make_user):
    return make_user("manager", "client_services", first_name="Dana", last_name="Example")


@pytest.fixture
def barn(clinic):
    return ClientSite.objects.create(client=clinic, name="North barn", code="NORTH")


@pytest.fixture
def account(make_user, clinic):
    return make_user("clinic-portal", client=clinic, first_name="Kim", last_name="Example")


@pytest.fixture
def grant(account, manager, pat, barn):
    """Access to one site, linked to a contact."""
    return set_portal_access(
        actor=manager,
        user_id=account.pk,
        expected_client_id=account.client_id,
        contact=pat,
        sites=[barn],
    )


def form_of(account):
    return reverse("clients:portal-access-edit", args=[account.client_id, account.pk])


def changes(grant, **given):
    return {
        "contact": grant.contact_id,
        "scope": "sites",
        "sites": [site.pk for site in grant.sites.all()],
        "shown_last_day": "",
        "expected_revision": grant.revision,
        "reason": REASON,
        **given,
    }


@pytest.mark.parametrize("code", EVERY)
def test_the_form_before_access_is_set(account, pat, barn, manager, read_in, code):
    type(account).objects.filter(pk=account.pk).update(first_name="<b>Kim</b>", last_name="{2} (3)")
    name = "&lt;b&gt;Kim&lt;/b&gt; {2} (3)"
    title = in_words(code, "Portal access of {account}")  # with French's non-breaking space
    assert (title == "Portal access of {account}") is (code == "en")
    page = read_in(code, manager).get(form_of(account))
    body = in_the_language(page, code, title.replace("{account}", name))
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = f'<span class="vr-id-text">{name}</span>'
    assert f'<h1 class="vr-page-title">{title.replace("{account}", apart)}</h1>' in body
    record = reverse("clients:client-detail", args=[account.client_id])
    assert f'<a href="{record}"><span class="vr-id-text">Example Clinic</span></a>' in body
    words = {own_words(code, text) for text in (*FORM, "Access not set", NOT_SET)}
    words |= {"Pat Example", "North barn (NORTH)"}
    assert words <= texts_of(body), words - texts_of(body)
    assert own_words(code, "Reason for change") not in texts_of(body)
    assert own_words(code, "History") not in texts_of(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_once_access_is_set(account, grant, barn, manager, read_in, code):
    client = read_in(code, manager)
    body = main_part(client.get(form_of(account)))[1]
    words = {own_words(code, text) for text in (*FORM, "Reason for change", REASON_HELP)}
    words |= {own_words(code, "Portal access set")}
    assert words <= texts_of(body), words - texts_of(body)
    for label in ("Access not set", "Access ended"):
        assert own_words(code, label) not in texts_of(body)
    ended = grant_ends.end_of(grant_ends.today() - timedelta(days=3))
    PortalAccess.objects.filter(pk=grant.pk).update(ends_at=ended)
    ClientSite.objects.filter(pk=barn.pk).update(is_active=False)
    for page in (client.get(form_of(account)), client.post(form_of(account), changes(grant))):
        body = main_part(page)[1]
        assert {own_words(code, "Access ended"), own_words(code, ENDED)} <= texts_of(body)
        gone = own_words(code, "{name}, inactive", "client site")
        assert gone.replace("{name}", " North barn (NORTH) ").strip() in shown(body)


def test_no_english_is_left_on_the_form(account, grant, pat, barn, manager, read_in):
    ClientSite.objects.filter(pk=barn.pk).update(is_active=False)
    ends_at = grant_ends.end_of(grant_ends.today() - timedelta(days=3))
    PortalAccess.objects.filter(pk=grant.pk).update(ends_at=ends_at)
    records = {"Example Clinic", "Kim Example", "Pat Example", "Dana Example", "*"}
    records |= {"North barn (NORTH)"}
    english = main_part(read_in("en", manager).get(form_of(account)))[1]
    assert {"Access ended", "Portal access set", "Save access"} <= texts_of(english)
    for code in CHOSEN:
        own = main_part(read_in(code, manager).get(form_of(account)))[1]
        assert left_in_english(english, own, records) == set(), code


@pytest.mark.parametrize("code", EVERY)
def test_the_history_words_the_reason_a_reset_records(
    account, grant, dairy, manager, read_in, code
):
    """An account that moves to another organization loses its access, for a reason nobody typed."""
    set_portal_access(
        actor=manager,
        user_id=account.pk,
        expected_client_id=account.client_id,
        whole_organization=True,
        expected_revision=1,
        reason=REASON,
    )
    account.client, account.changed_by = dairy, manager
    account.save()
    page = read_in(code, manager).get(form_of(account))
    body = main_part(page)[1]
    assert {own_words(code, "Access not set"), own_words(code, NOT_SET)} <= texts_of(body)
    history = body.split('id="access-history-heading"', 1)[1]
    wanted = {own_words(code, text) for text in ("Portal access set", "Portal access reset")}
    assert wanted <= texts_of(history)
    assert f"<bdi>{REASON}</bdi>" in history
    assert own_words(code, services.ORGANIZATION_CHANGED) in texts_of(history)
    # The record keeps the English reason.
    reset = AuditEvent.objects.get(action="portal_access.reset")
    assert reset.reason == "The account's organization changed; portal access was reset."
    # The same words typed by a person are theirs.
    AuditEvent.objects.create(
        actor=manager,
        action="portal_access.set",
        object_type="clients.portalaccess",
        object_id=str(grant.pk),
        reason=services.ORGANIZATION_CHANGED,
    )
    body = main_part(read_in(code, manager).get(form_of(account)))[1]
    assert shown(f"<bdi>{services.ORGANIZATION_CHANGED}</bdi>").strip() in texts_of(body)


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_of_access_is_refused_for(
    account, grant, barn, dairy, manager, read_in, code
):
    client, url = read_in(code, manager), form_of(account)
    elsewhere = ClientSite.objects.create(client=dairy, name="Their barn")
    stranger = ClientContact.objects.create(client=dairy, name="Other", phone="555-0109")
    today = grant_ends.today()
    required = "This field is required."
    for given, field, message in (
        ({"reason": " "}, "reason", required),
        ({"scope": ""}, "scope", required),
        ({"sites": []}, "sites", NO_SITE),
        ({"contact": stranger.pk}, "contact", NOT_OFFERED),
        ({"last_day": "soon"}, "last_day", "Enter a valid date."),
        ({"last_day": today - timedelta(days=1)}, "last_day", grant_ends.PORTAL_PAST_DAY),
        ({"last_day": today + timedelta(days=36900)}, "last_day", grant_ends.TOO_LATE),
        ({}, None, services.UNCHANGED),
        # A hidden field, gone or unreadable: nothing shows that the form is current.
        ({"expected_revision": 7}, None, services.ACCESS_CHANGED),
        ({"expected_revision": ""}, None, services.ACCESS_CHANGED),
        ({"expected_revision": "one"}, None, services.ACCESS_CHANGED),
        ({"shown_last_day": "soon"}, None, services.ACCESS_CHANGED),
        ({"shown_last_day": "soon", "expected_revision": "one"}, None, services.ACCESS_CHANGED),
    ):
        page = client.post(url, changes(grant, **given))
        assert errors_of(page, field, code) == [own_words(code, message)], given
        assert list(page.context["form"].errors) == [field or "__all__"]
        if "reason" not in given:
            assert f">\n{REASON}</textarea>" in main_part(page)[1]  # what was typed is still there
    page = client.post(url, changes(grant, sites=[elsewhere.pk]))
    not_offered = shown(in_words(code, NOT_LISTED) % {"value": elsewhere.pk})
    assert errors_of(page, "sites", code) == [not_offered, own_words(code, NO_SITE)]
    page = client.post(url, changes(grant, scope="all"))
    assert errors_of(page, "scope", code) == [own_words(code, NOT_LISTED) % {"value": "all"}]
    grant.refresh_from_db()
    assert (grant.revision, list(grant.sites.all()), grant.ends_at) == (1, [barn], None)
    assert AuditEvent.objects.filter(action="portal_access.set").count() == 1


@pytest.mark.parametrize("code", EVERY)
def test_what_the_service_refuses_after_the_forms_checks(
    account, grant, barn, dairy, manager, read_in, code
):
    """The account, a contact or a site changes between the form's checks and the service's."""
    client, url = read_in(code, manager), form_of(account)
    saves = services.set_portal_access
    other_site = ClientSite.objects.create(client=dairy, name="Their barn")
    closed = ClientSite.objects.create(client=account.client, name="Barn <2> 100%", is_active=False)
    other_contact = ClientContact.objects.create(client=dairy, name="Other", phone="555-0109")
    for meanwhile, field, message in (
        ({"contact": other_contact}, "contact", services.OTHER_CONTACT),
        ({"sites": [other_site]}, "sites", services.OTHER_ACCESS_SITES),
        ({"sites": []}, "sites", services.NO_SCOPE),
        ({"expected_client_id": dairy.pk}, None, services.MOVED),
        ({"user_id": manager.pk, "expected_client_id": None}, None, services.NOT_PORTAL),
    ):
        with patch("clients.views.set_portal_access", lambda **given: saves(**given | meanwhile)):  # noqa: B023
            page = client.post(url, changes(grant))
        assert errors_of(page, field, code) == [own_words(code, message)]
    with patch(
        "clients.views.set_portal_access", lambda **given: saves(**given | {"sites": [closed]})
    ):
        page = client.post(url, changes(grant))
    with translation.override(code):
        [error] = page.context["form"].errors["sites"]
    wanted = in_words(code, services.SITE_INACTIVE) % {"site": "Barn <2> 100%"}
    assert str(error) == wanted and (wanted == "Barn <2> 100% is inactive.") is (code == "en")
    assert wanted.replace("<2>", "&lt;2&gt;") in main_part(page)[1]
    grant.refresh_from_db()
    assert (grant.revision, list(grant.sites.all())) == (1, [barn])


def test_the_limit_a_refusal_names_is_the_one_checked():
    """The sentence is translated whole, with its number."""
    assert f"the next {grant_ends.MOST_YEARS} years" in grant_ends.TOO_LATE
    for code in CHOSEN:
        assert str(grant_ends.MOST_YEARS) in in_words(code, grant_ends.TOO_LATE), code


def test_access_is_stored_the_same_in_every_language(
    clinic, pat, barn, make_user, manager, read_in
):
    last_day = grant_ends.today() + timedelta(days=30)
    kept = []
    for code in EVERY:
        client = read_in(code, manager)
        account = make_user(f"portal-{code}", client=clinic)
        given = {"contact": pat.pk, "scope": "organization", "expected_revision": 0}
        page = client.post(form_of(account), given, follow=True)
        assert own_words(code, "Portal access saved.") in shown(main_part(page)[1])
        grant = PortalAccess.objects.get(user=account)
        change = changes(grant, sites=[barn.pk], last_day=last_day)
        assert client.post(form_of(account), change).status_code == 302
        grant.refresh_from_db()
        assert (grant.revision, grant.whole_organization) == (2, False)
        assert grant.ends_at == grant_ends.end_of(last_day)
        events = AuditEvent.objects.filter(
            object_type="clients.portalaccess", object_id=str(grant.pk)
        ).order_by("occurred_at")
        assert [event.reason for event in events] == ["", REASON]
        kept.append([{**event.after, "user": None} for event in events])
    assert all(each == kept[0] for each in kept)


def test_the_dialog_says_the_forms_language(account, grant, manager, read_in):
    body = read_in("ar", manager).get(form_of(account), headers=DIALOG).content.decode()
    assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)
    assert '<span class="vr-id-text">North barn (NORTH)</span>' in body


def test_the_words_add_no_queries(account, grant, manager, read_in):
    def asked(code):
        client = read_in(code, manager)
        client.get(form_of(account))
        with CaptureQueriesContext(connection) as queries:
            assert client.get(form_of(account)).status_code == 200
        return len(queries)

    assert asked("ar") == asked("en")


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(
    account, grant, manager, read_in
):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        body = main_part(read_in(code, manager).get(form_of(account)))[1]
        assert {own_words(code, text) for text in FORM} <= texts_of(body)


def test_the_language_changes_no_permission(account, grant, make_user, dairy, manager, read_in):
    url = form_of(account)
    for user in (make_user("reader", "billing"), account):
        client = read_in("fr", user)
        assert client.get(url).status_code == client.post(url, changes(grant)).status_code == 403
    elsewhere = reverse("clients:portal-access-edit", args=[dairy.pk, account.pk])
    assert read_in("fr", manager).get(elsewhere).status_code == 404
