"""An organization's timeline in the person's language (core.language): its title, filters, what
each entry says happened, the count and every state are translated, while names and typed reasons
stay as entered. A filter that cannot be read shows its error and no entry."""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from accessions.tests.language_fixtures import CHOSEN, in_words, left_in_english, main_part, shown
from accessions.tests.language_fixtures import texts as texts_of
from clients.models import Client, ClientSite
from clients.services import (
    ORGANIZATION_CHANGED,
    add_contact,
    create_client,
    create_site,
    reset_portal_access,
    set_portal_access,
    update_client,
    update_contact,
    update_site,
)
from clients.timeline import OBJECT_KINDS, PAGE_SIZE, timeline_page
from clients.wording import ACTION_NAMES, TIMELINE_KINDS
from core.audit import record_event

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
NAME = "Clinic {site} <2>"
SITE = "<b>Barn</b> {2} (3)"
REASON = "Moved (unit 2)."
KIND = "kind of change"
# Written the same in these languages.
SAME = {("Site", "fr"), ("Sites", "fr"), ("Contacts", "fr")}
FRAME = (
    ("Client organizations", None),
    ("Timeline", None),
    ("Filter the timeline", None),
    ("Kind", None),
    ("All kinds", KIND),
    ("Organization", None),
    ("Sites", None),
    ("Contacts", None),
    ("Portal access", KIND),
    ("Site", None),
    ("All sites", "client site"),
)
ENGLISH_ACTIONS = (
    "Client created",
    "Client updated",
    "Site created",
    "Site updated",
    "Client contact added",
    "Client contact updated",
    "Portal access set",
    "Portal access reset",
)
NO_MATCH = "Nothing matches these filters"
UNREADABLE = (
    "These filters cannot be applied",
    "Correct the highlighted filter above. No results are shown until every filter is valid.",
    "Clear filters",
)
EMPTY = (
    "Nothing recorded yet",
    "Changes to this organization, its sites, contacts and portal access appear here.",
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def timeline_of(organization):
    return reverse("clients:client-timeline", args=[organization.pk])


def titles(body):
    found = re.findall(r'<span class="vr-timeline-title">(.*?)</span>', body)
    return [shown(each) for each in found]


def in_the_language(page, code):
    tag, body = main_part(page)
    assert page.status_code == 200
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    return body


@pytest.fixture
def manager(make_user):
    return make_user("manager", "client_services", first_name="Dana", last_name="Example")


@pytest.fixture
def full(manager, make_user):
    """An organization with one change of every kind its timeline shows."""
    client = create_client(actor=manager, name=NAME)
    update_client(
        actor=manager, client_id=client.pk, expected_revision=1, reason=REASON, phone="555-0100"
    )
    site = create_site(actor=manager, client_id=client.pk, name=SITE, code="B-2", kind="premises")
    update_site(
        actor=manager, site_id=site.pk, expected_revision=1, reason=REASON, phone="555-0101"
    )
    contact = add_contact(actor=manager, client_id=client.pk, name="Pat Example", phone="555-0102")
    update_contact(
        actor=manager, contact_id=contact.pk, expected_revision=1, reason=REASON, phone="555-0103"
    )
    account = make_user("clinic-portal", client=client)
    set_portal_access(
        actor=manager, user_id=account.pk, expected_client_id=client.pk, contact=None, sites=[site]
    )
    reset_portal_access(actor=manager, user_id=account.pk, expected_client_id=client.pk)
    return client


@pytest.mark.parametrize("code", EVERY)
def test_the_timeline_is_in_the_persons_language(full, manager, read_in, code):
    page = read_in(code, manager).get(timeline_of(full))
    body = in_the_language(page, code)
    title = in_words(code, "Timeline of {organization}")
    assert (title == "Timeline of {organization}") is (code == "en")
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = '<span class="vr-id-text">Clinic {site} &lt;2&gt;</span>'
    assert f'<h1 class="vr-page-title">{title.replace("{organization}", apart)}</h1>' in body
    record = reverse("clients:client-detail", args=[full.pk])
    assert f'<a href="{record}">{apart}</a>' in body
    assert f"<title>{own_words(code, 'Timeline')} · Clinic {{site}} &lt;2&gt; · " in (
        page.content.decode()
    )
    words = {own_words(code, *each) for each in FRAME}
    assert words <= texts_of(body), words - texts_of(body)

    assert f">{own_words(code, 'Timeline, newest first')}</h2>" in body
    # Every action the page can show, newest first, as the record's own History names it.
    assert titles(body) == [own_words(code, name) for name in reversed(ENGLISH_ACTIONS)]
    by = in_words(code, "by <bdi>%(name)s</bdi>", "history") % {"name": "Dana Example"}
    assert body.count(f'<span class="vr-timeline-actor">{by}</span>') == len(ENGLISH_ACTIONS)
    assert body.count(f"<bdi>{REASON}</bdi>") == 3
    assert own_words(code, ORGANIZATION_CHANGED) in texts_of(body)
    counted = in_words(
        code,
        "Showing <strong>%(start)s–%(end)s</strong> of <strong>%(total)s</strong> %(noun)s",
    ) % {"start": 1, "end": 8, "total": 8, "noun": in_words(code, "items", "list noun")}
    assert shown(counted) in shown(body)


@pytest.mark.parametrize("code", CHOSEN)
def test_no_english_is_left(full, manager, read_in, code):
    english = main_part(read_in("en", manager).get(timeline_of(full)))[1]
    own = main_part(read_in(code, manager).get(timeline_of(full)))[1]
    records = {NAME, REASON, "Dana Example", f"{SITE} ({NAME})"}
    same = {text for text, language in SAME if language == code}
    assert left_in_english(english, own, records | same) == set()


@pytest.mark.parametrize("code", ["en", "fr", "ar"])
def test_a_filter_narrows_and_is_named_in_the_language(full, manager, read_in, code):
    client, site = read_in(code, manager), full.sites.get()
    page = client.get(timeline_of(full), {"kind": "portal", "page": "9"})
    body = in_the_language(page, code)
    assert titles(body) == [
        own_words(code, "Portal access reset"),
        own_words(code, "Portal access set"),
    ]
    chip = body.split('<ul class="vr-chips"')[1].split("</ul>")[0]
    assert f"{own_words(code, 'Kind')}:" in texts_of(chip)
    assert own_words(code, "Portal access", KIND) in texts_of(chip)
    by_site = client.get(timeline_of(full), {"site": site.pk})
    body = in_the_language(by_site, code)
    assert titles(body) == [own_words(code, "Site updated"), own_words(code, "Site created")]
    # Both filters stand, and the site's name is as entered.
    page = client.get(timeline_of(full), {"site": site.pk, "kind": "portal"})
    body = in_the_language(page, code)
    assert own_words(code, NO_MATCH) in texts_of(body) and titles(body) == []
    assert own_words(code, "Clear filters") in texts_of(body)
    assert "&lt;b&gt;Barn&lt;/b&gt; {2} (3)" in body and "<b>Barn" not in body


@pytest.mark.parametrize("code", EVERY)
def test_a_filter_that_cannot_be_read_shows_its_error_and_no_entry(
    full, dairy, manager, read_in, code
):
    """The count of entries the filter hides is not shown either."""
    theirs = ClientSite.objects.create(client=dairy, name="Their barn")
    client = read_in(code, manager)
    for query in ({"site": theirs.pk}, {"site": "x"}, {"kind": "invoices"}):
        page = client.get(timeline_of(full), query)
        body = in_the_language(page, code)
        words = {own_words(code, text) for text in UNREADABLE}
        assert words <= texts_of(body), words - texts_of(body)
        assert titles(body) == [] and "vr-pagination" not in body and "Their barn" not in body
        assert 'class="vr-field-errors' in body
        with translation.override(code):  # the message is read again here, after the answer
            ((error,),) = page.context["filter_form"].errors.values()
            assert shown(str(error)).strip() in shown(body)


@pytest.mark.parametrize("code", EVERY)
def test_an_organization_without_a_recorded_change(dairy, manager, read_in, code):
    body = in_the_language(read_in(code, manager).get(timeline_of(dairy)), code)
    words = {own_words(code, text) for text in EMPTY}
    assert words <= texts_of(body), words - texts_of(body)
    assert "vr-pagination" not in body


def test_only_the_reason_a_reset_records_is_worded(full, manager, read_in):
    """The same words typed by a person are theirs, and an action without a name says it is
    English."""
    record_event(actor=manager, action="client.updated", obj=full, reason=ORGANIZATION_CHANGED)
    record_event(actor=manager, action="client.price_list_set", obj=full, reason=REASON)
    body = in_the_language(read_in("fr", manager).get(timeline_of(full)), "fr")
    typed = ORGANIZATION_CHANGED.replace("'", "&#x27;")
    assert body.count(f"<bdi>{typed}</bdi>") == 1
    assert '<span lang="en">Client price list set</span>' in body


def test_the_next_page_keeps_the_filter(full, manager, read_in):
    for _ in range(PAGE_SIZE):
        record_event(actor=manager, action="client.updated", obj=full, reason=REASON)
    client = read_in("ar", manager)
    first = in_the_language(client.get(timeline_of(full), {"kind": "organization"}), "ar")
    assert len(titles(first)) == PAGE_SIZE and "?kind=organization&amp;page=2" in first
    pages = in_words("ar", "%(noun)s pages") % {"noun": in_words("ar", "items", "list noun")}
    assert f'<nav aria-label="{pages}" lang="ar">' in first
    second = client.get(timeline_of(full), {"kind": "organization", "page": "2"})
    assert len(titles(in_the_language(second, "ar"))) == 2


def test_the_kinds_the_filter_offers_are_those_the_timeline_reads(full, manager):
    assert list(TIMELINE_KINDS) == list(OBJECT_KINDS.values())
    assert [str(ACTION_NAMES[key]) for key in ACTION_NAMES] == list(ENGLISH_ACTIONS)
    assert len(timeline_page(manager, full)) == len(ENGLISH_ACTIONS)
    assert [len(timeline_page(manager, full, kinds=[kind])) for kind in TIMELINE_KINDS] == [
        2,
        2,
        2,
        2,
    ]
    assert len(timeline_page(manager, full, kinds=[])) == 0


def test_the_language_changes_no_permission_and_adds_no_query(full, manager, make_user, read_in):
    url = timeline_of(full)

    def asked(code):
        client = read_in(code, manager)
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            assert client.get(url).status_code == 200
        return len(queries)

    assert asked("ar") == asked("en")
    for role in ("billing", "technologist", "pathologist"):
        assert read_in("fr", make_user(f"reads-{role}", role)).get(url).status_code == 200
    portal = make_user("page-portal", client=full)
    assert read_in("fr", portal).get(url).status_code == 403
    assert (
        read_in("fr", manager).get(reverse("clients:client-timeline", args=[0])).status_code == 404
    )
    assert Client.objects.get(pk=full.pk).name == NAME
