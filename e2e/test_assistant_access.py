"""Assistant access in Chromium: the administrator's switch and registration, a person's approval
and its end, and the activity list. A synthetic registered assistant with a loopback callback."""

import re
from datetime import timedelta
from urllib.parse import urlencode, urlsplit

import pytest
from django.urls import reverse
from django.utils import timezone
from helpers import field, sign_in
from playwright.sync_api import Page, expect

from accounts.models import User
from assistants.models import Activity, Client, Connection, Policy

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


@pytest.mark.confirmation
@pytest.mark.parametrize("width", [360, 1280])
def test_approve_then_end_a_connection(page, demo, sign_in_as, settings, live_server, width):
    page.set_viewport_size({"width": width, "height": 860})
    settings.PUBLIC_URL = "https://lab.example"
    settings.ASSISTANT_DEMO_CLIENTS = ("example-reader",)
    settings.CSRF_TRUSTED_ORIGINS = [live_server.url]
    sign_in_as("technologist")
    user = User.objects.get(username="demo_technologist")
    Policy.objects.create(
        changed_by=user, is_enabled=True, roles=["technologist"], groups=["animals"]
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
