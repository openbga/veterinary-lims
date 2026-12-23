"""Assistant access in Chromium: the administrator's switch and registration, a person's approval
and its end, and the activity list. A synthetic registered assistant with a loopback callback.
The approval, the lists and the end are also run in Arabic."""

import re
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import pytest
from django.urls import reverse
from django.utils import timezone, translation
from helpers import field, sign_in
from playwright.sync_api import Page, expect

from accounts.models import User
from assistants.models import Activity, Client, Connection, Policy
from core.models import UserPreference

pytestmark = pytest.mark.django_db(transaction=True)

CALLBACK = "https://reader.example/return"


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    wide = page.locator(".vr-table-wrap").evaluate_all(
        "tables => tables.filter(table => table.scrollWidth > table.clientWidth + 1)"
        ".map(table => table.querySelector('table')?.getAttribute('aria-labelledby'))"
    )
    assert not wide
    assert page.console_errors == []


@pytest.mark.confirmation
@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width", [360, 1280])
def test_turn_on_access_and_register_an_assistant(page: Page, demo, width, theme):
    page.set_viewport_size({"width": width, "height": 860})
    page.emulate_media(color_scheme=theme)
    sign_in(page, "demo_admin", demo.password)
    page.goto(reverse("assistants:settings"))
    main = page.get_by_role("main")
    expect(main).to_contain_text("Assistant access is off")
    expect(main).to_contain_text("No registered assistants")
    expect(main).to_contain_text("See whom this connection acts for")
    fits(page)

    page.get_by_role("link", name="Edit assistant access", exact=True).press("Enter")
    edit = page.get_by_role("dialog", name="Edit assistant access")
    expect(field(edit, "Enable assistant access")).to_be_focused()
    for label in ("Enable assistant access", "Technologist", "Animals", "Text people wrote"):
        field(edit, label).press("Space")
        expect(field(edit, label)).to_be_checked()
    field(edit, "End after inactivity").fill("31")
    field(edit, "Reason").fill("Trial with the chemistry section")
    field(edit, "Your password").fill(demo.password)
    save = edit.get_by_role("button", name="Save changes")
    save.press("Enter")
    expect(field(edit, "End after inactivity")).to_be_focused()
    expect(field(edit, "Reason")).to_have_value("Trial with the chemistry section")
    field(edit, "End after inactivity").fill("5")
    fits(page)
    save.press("Enter")
    expect(edit).to_be_hidden()
    expect(main).to_contain_text("No one can connect")
    stored = Policy.objects.get()
    assert stored.is_enabled and stored.roles == ["technologist"] and stored.idle_days == 5
    assert stored.groups == ["animals"] and stored.classes == ["text"]
    tools = main.get_by_role("table", name="What an assistant can ask")
    expect(tools.get_by_role("row", name=re.compile("Open an animal"))).to_contain_text("Markings")
    expect(tools.get_by_role("row", name=re.compile("Open an accession"))).to_contain_text(
        "None while off"
    )

    main.get_by_role("link", name="Add assistant").press("Enter")
    add = page.get_by_role("dialog", name="Add assistant")
    expect(field(add, "Assistant name")).to_be_focused()
    field(add, "Assistant name").fill("Example reader")
    field(add, "Client ID").fill("reader-" + "a" * 100)
    field(add, "Return addresses").fill("http://app.example/return")
    field(add, "Reason").fill("Approved reader")
    add.get_by_role("button", name="Save changes").press("Enter")
    expect(field(add, "Return addresses")).to_be_focused()
    expect(field(add, "Assistant name")).to_have_value("Example reader")
    field(add, "Return addresses").fill(CALLBACK)
    add.get_by_role("button", name="Save changes").press("Enter")
    expect(add).to_be_hidden()
    expect(main).not_to_contain_text("No one can connect")
    assert Client.objects.get().redirect_uris == [CALLBACK]
    expect(main).to_contain_text("Approved reader")
    fits(page)
    link = main.get_by_role("link", name="Example reader")
    link.press("Enter")
    change = page.get_by_role("dialog", name="Edit assistant")
    expect(field(change, "Client ID")).to_be_disabled()
    dismiss = change.get_by_role("button", name="Close form", exact=True)
    expect(dismiss).to_be_enabled()
    dismiss.press("Escape")
    expect(change).to_be_hidden()
    expect(link).to_be_focused()

    page.goto(reverse("security-settings"))
    expect(page.get_by_role("main")).to_contain_text("Turned on by")


def open_request(page, settings, live_server, classes=()):
    """Open the approval page as an assistant sends the browser there, for demo_technologist, who
    is signed in. Returns the account and the assistant's return address."""
    settings.PUBLIC_URL = "https://lab.example"
    settings.ASSISTANT_DEMO_CLIENTS = ("example-reader",)
    settings.CSRF_TRUSTED_ORIGINS = [live_server.url]
    user = User.objects.get(username="demo_technologist")
    Policy.objects.create(
        changed_by=user,
        is_enabled=True,
        roles=["technologist"],
        groups=["animals"],
        classes=list(classes),
    )
    callback = live_server.url.replace("localhost", "127.0.0.1") + reverse("health")
    Client.objects.create(
        client_id="example-reader", name="Example reader", redirect_uris=[callback], changed_by=user
    )
    # Stand in for the deployment's HTTPS terminator, on the local application only.
    page.route(
        "**/oauth/authorize*",
        lambda route: route.continue_(
            headers={**route.request.headers, "X-Forwarded-Proto": "https"}
        ),
    )
    params = {
        "client_id": "example-reader",
        "redirect_uri": callback,
        "resource": settings.PUBLIC_URL + "/mcp",
        "response_type": "code",
        "code_challenge_method": "S256",
        "code_challenge": "b" * 43,
    }
    page.goto(reverse("assistants:authorize") + "?" + urlencode(params))
    return user, callback


@pytest.mark.confirmation
@pytest.mark.parametrize("width", [360, 1280])
def test_approve_then_end_a_connection(page, demo, sign_in_as, settings, live_server, width):
    page.set_viewport_size({"width": width, "height": 860})
    sign_in_as("technologist")
    user, callback = open_request(page, settings, live_server)
    main = page.get_by_role("main")
    expect(main.get_by_text("Example reader", exact=True)).to_be_visible()
    expect(main.get_by_text(urlsplit(callback).netloc, exact=True)).to_be_visible()
    expect(main).to_contain_text("Return to this computer")
    expect(main.get_by_role("listitem").filter(has_text="Open an animal")).to_be_visible()
    expect(main).to_contain_text("and nothing else")
    fits(page)
    page.get_by_role("button", name="Help", exact=True).press("Enter")
    help_dialog = page.get_by_role("dialog", name="Page documentation")
    expect(help_dialog).to_be_visible()
    help_dialog.get_by_role("button", name="Close documentation").press("Enter")
    field(page, "Your password").fill(demo.password)
    page.get_by_role("button", name="Approve connection").press("Enter")
    expect(page).to_have_url(re.compile(re.escape(callback) + r"\?code="))
    row = Connection.objects.get(user=user)
    assert row.tools == ["whoami", "find_animals", "get_animal", "find_by_identifier"]
    assert row.classes == []

    page.goto(reverse("assistants:connections"))
    fits(page)
    page.get_by_role("button", name=re.compile("End connection to Example reader")).press("Enter")
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_focused()  # opened: a key pressed while it still fades in is lost
    dialog.get_by_role("button", name=re.compile("End connection")).press("Enter")
    expect(page.get_by_text("Ended the connection to Example reader.")).to_be_visible()
    row.refresh_from_db()
    assert row.ended_by == user


@pytest.mark.confirmation
def test_administrator_ends_a_connection_and_reads_the_activity(page, demo, sign_in_as):
    sign_in_as("admin")
    row = Connection.objects.create(
        user=User.objects.get(username="demo_technologist"),
        client_name="Example reader",
        client_id="example-reader",
        redirect_uri=CALLBACK,
        resource="https://lab.example/mcp",
        tools=["whoami"],
        expires_at=timezone.now() + timedelta(days=30),
    )
    page.goto(reverse("assistants:all-connections"))
    fits(page)
    page.get_by_role("link", name=re.compile("End connection to Example reader")).press("Enter")
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("demo_technologist")
    field(dialog, "Reason").fill("Retiring this assistant")
    field(dialog, "Your password").fill(demo.password)
    dialog.get_by_role("button", name="End connection").press("Enter")
    expect(page.get_by_text("Ended the connection to Example reader.")).to_be_visible()
    row.refresh_from_db()
    assert row.ended_by.username == "demo_admin" and row.end_reason == "Retiring this assistant"
    assert Activity.objects.get().action == Activity.Action.ENDED

    page.goto(reverse("assistants:activity"))
    main = page.get_by_role("main")
    expect(main).to_contain_text("Connection ended")
    expect(main).to_contain_text("By demo_admin")
    fits(page)
    with page.expect_download() as download:
        page.get_by_role("link", name="Export CSV").press("Enter")
    assert download.value.suggested_filename.startswith("assistant-activity-")


def ar(text, context=None, **values):
    with translation.override("ar"):
        found = translation.pgettext(context, text) if context else translation.gettext(text)
    assert found != text, text
    return found % values if values else found


@pytest.mark.confirmation
@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width", [360, 1280])
def test_connect_and_end_in_arabic(page, demo, sign_in_as, settings, live_server, width, theme):
    """The approval, the person's list and its dialog read right to left and say they are Arabic;
    so do the administrator's list and the End connection form in the shared dialog."""
    page.set_viewport_size({"width": width, "height": 860})
    page.emulate_media(color_scheme=theme)
    for username in ("demo_technologist", "demo_admin"):
        person = User.objects.get(username=username)
        UserPreference.objects.create(user=person, key="language", value="ar")
    sign_in_as("technologist")
    user, callback = open_request(page, settings, live_server, classes=["owners", "text"])
    main = page.locator("#main")

    def translated(title):
        expect(main).to_have_attribute("lang", "ar")
        assert page.evaluate("document.documentElement.dir") == "rtl"
        expect(main.get_by_role("heading", level=1, name=title, exact=True)).to_be_visible()
        fits(page)

    translated(ar("Connect an assistant"))
    expect(main.get_by_role("listitem").filter(has_text=ar("Open an animal"))).to_be_visible()
    expect(main).to_contain_text(ar("Owner and submitter details"))
    expect(main.get_by_text(urlsplit(callback).netloc, exact=True)).to_be_visible()
    approve = main.get_by_role("button", name=ar("Approve connection"), exact=True)
    approve.press("Enter")
    expect(main).to_contain_text(ar("Enter your password to save this change."))
    fits(page)
    field(page, ar("Your password")).fill(demo.password)
    approve.press("Enter")
    expect(page).to_have_url(re.compile(re.escape(callback) + r"\?code="))
    row = Connection.objects.get(user=user)
    assert row.tools == ["whoami", "find_animals", "get_animal", "find_by_identifier"]
    assert row.classes == ["owners", "text"]

    page.goto(reverse("assistants:connections"))
    translated(ar("Assistant connections"))
    end = ar("End connection")
    main.get_by_role("button", name=re.compile(end)).press("Enter")
    dialog = page.get_by_role("dialog", name=ar("End this connection?"))
    expect(dialog).to_have_attribute("lang", "ar")
    expect(dialog).to_be_focused()
    dialog.get_by_role("button", name=ar("Cancel"), exact=True).press("Enter")
    expect(dialog).to_be_hidden()

    page.context.clear_cookies()
    sign_in_as("admin")
    page.goto(reverse("assistants:all-connections"))
    translated(ar("All assistant connections"))
    main.get_by_role("link", name=re.compile(end)).press("Enter")
    dialog = page.get_by_role("dialog", name=end)
    expect(dialog.locator("[data-vr-form-page]")).to_have_attribute("lang", "ar")
    expect(dialog).to_contain_text(ar("Access stops immediately"))
    field(dialog, ar("Reason")).fill("Retiring this assistant")
    field(dialog, ar("Your password")).fill(demo.password)
    fits(page)
    dialog.get_by_role("button", name=end, exact=True).press("Enter")
    expect(
        page.get_by_text(ar("Ended the connection to %(assistant)s.", assistant="Example reader"))
    ).to_be_visible()
    row.refresh_from_db()
    assert row.ended_by.username == "demo_admin" and row.end_reason == "Retiring this assistant"
    fits(page)
