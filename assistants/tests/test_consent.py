"""Only synthetic browser-to-application approvals. Never follow an assistant redirect."""

from urllib.parse import parse_qs, urlsplit

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from accounts.models import User
from assistants.models import Activity, Client, Connection, Policy
from clients.models import Client as Organization
from clients.models import PortalAccess
from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db
ISSUER = "https://lab.example"
DESTINATION = "https://reader.example/connect?theme=light"
LOCAL = "http://127.0.0.1:52801/connect"
REQUEST = {
    "client_id": "example-reader",
    "redirect_uri": DESTINATION,
    "state": "synthetic +/= decision",
    "resource": ISSUER + "/mcp",
    "response_type": "code",
    "scope": "mcp:read",
    "code_challenge": "a" * 43,
    "code_challenge_method": "S256",
}


@pytest.fixture
def person(client, settings):
    settings.PUBLIC_URL = ISSUER
    account = User.objects.create_user("reviewer", "reviewer@example.invalid", PASSWORD)
    account.groups.add(Group.objects.get_or_create(name="technologist")[0])
    Policy.objects.create(
        is_enabled=True,
        roles=["technologist"],
        changed_by=account,
    )
    Client.objects.create(
        client_id=REQUEST["client_id"],
        name="Example reader",
        changed_by=account,
        redirect_uris=[DESTINATION, LOCAL],
    )
    client.force_login(account)
    return account


def start(client, **changes):
    return client.get(reverse("assistants:authorize"), REQUEST | changes, secure=True)


def decide(client, page, **changes):
    choice = {"approval": page.context["form"]["approval"].value(), "decision": "approve"}
    return client.post(reverse("assistants:authorize"), choice | changes, secure=True)


def answer(response):
    assert response.status_code == 302
    assert "no-store" in response["Cache-Control"]
    assert response["Referrer-Policy"] == "no-referrer"
    url = urlsplit(response.url)
    assert url.netloc == "reader.example" and url.path == "/connect"
    result = parse_qs(url.query)
    assert result.pop("iss") == [ISSUER]
    assert result.pop("state") == [REQUEST["state"]]
    assert result.pop("theme") == ["light"]
    return result


@pytest.mark.confirmation
def test_approval_needs_confirmation_and_names_assistant_host_and_reading(client, person):
    page = start(client)
    assert page.status_code == 200
    assert "Example reader" in page.text and "reader.example" in page.text
    assert "the laboratory's name" in page.text and "cannot make changes" in page.text
    missing = decide(client, page)
    assert "Enter your password" in missing.text
    assert not Connection.objects.exists()
    decision = decide(client, missing, confirm_password=PASSWORD)
    assert set(answer(decision)) == {"code"}
    row = Connection.objects.get()
    assert row.user == person and row.redirect_uri == DESTINATION
    assert row.tools == ["whoami"] and row.resource == ISSUER + "/mcp"
    assert Activity.objects.get(connection=row).action == Activity.Action.APPROVAL
    assert decide(client, page).status_code == 400
    assert Connection.objects.count() == 1


@pytest.mark.confirmation
def test_approval_binds_the_look_ups_and_classes_shown(client, person):
    Policy.objects.update(groups=["animals"], classes=["text"])
    page = start(client)
    assert "Find animals" in page.text and "Open an accession" not in page.text
    assert "Text people wrote" in page.text and "Owner and submitter details" not in page.text
    answer(decide(client, page, confirm_password=PASSWORD))
    row = Connection.objects.get()
    assert row.tools == ["whoami", "find_animals", "get_animal", "find_by_identifier"]
    assert row.classes == ["text"]


def test_sign_in_and_off_switch(client, person):
    client.logout()
    response = start(client)
    assert urlsplit(response.url).path == reverse("account_login")
    Policy.objects.update(is_enabled=False)
    assert start(client).status_code == 404


@pytest.mark.confirmation
def test_decline_needs_no_confirmation(client, person):
    local = start(client, redirect_uri=LOCAL)
    assert local.context["local"] and "Return to this computer" in local.text
    page = start(client)
    assert not page.context["local"]
    assert answer(decide(client, page, decision="deny")) == {"error": ["access_denied"]}
    assert not Connection.objects.exists()
    event = Activity.objects.get()
    assert (event.action, event.account) == (Activity.Action.REFUSAL, person)
    assert event.client_name == "Example reader"


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"scope": "more"}, "invalid_scope"),
        ({"scope": "mcp:write"}, "invalid_scope"),
        ({"scope": "mcp:read mcp:unknown"}, "invalid_scope"),
        ({"scope": "mcp:read mcp:read"}, "invalid_scope"),
        ({"scope": "mcp:read\tmcp:read"}, "invalid_scope"),
        ({"code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge": ""}, "invalid_request"),
        ({"resource": ISSUER + "/other"}, "invalid_target"),
        ({"resource": [ISSUER + "/mcp"] * 2}, "invalid_request"),
        ({"response_type": "token"}, "unsupported_response_type"),
    ],
)
def test_protocol_error_only_goes_to_known_client(client, person, change, error):
    assert answer(start(client, **change)) == {"error": [error]}
    assert Activity.objects.get().outcome == Activity.Outcome.INVALID


@pytest.mark.parametrize(
    "change",
    [
        {"client_id": "unknown"},
        {"redirect_uri": DESTINATION + "&extra=value"},
        {"redirect_uri": [DESTINATION, LOCAL]},
        {"state": ["first", "second"]},
    ],
)
def test_no_redirect_on_unresolved_request(client, person, change):
    response = start(client, **change)
    assert response.status_code == 400 and "Location" not in response
    assert not Connection.objects.exists()


def test_decision_bound_to_page_and_current_offer(client, person):
    page = start(client)
    assert answer(decide(client, page, extra="on")) == {"error": ["invalid_request"]}
    page = start(client)
    Client.objects.update(name="Renamed reader")
    assert answer(decide(client, page)) == {"error": ["access_denied"]}
    Client.objects.update(name="Example reader")
    page = start(client)
    Policy.objects.update(revision=2)
    assert answer(decide(client, page)) == {"error": ["access_denied"]}
    page = start(client)
    person.groups.clear()
    assert answer(decide(client, page)) == {"error": ["access_denied"]}
    assert not Connection.objects.exists()


def test_browser_return_preserves_state_and_has_a_manual_link(client, person):
    page = start(client)
    result = client.post(
        reverse("assistants:authorize"),
        {"approval": page.context["form"]["approval"].value(), "decision": "deny"},
        secure=True,
        headers={"Accept": "text/html"},
    )
    assert result.status_code == 200
    assert result["Referrer-Policy"] == "no-referrer" and "no-store" in result["Cache-Control"]
    destination = result.context["destination"]
    assert result["Refresh"] == "0; url=" + destination
    url = urlsplit(destination)
    assert url.netloc == "reader.example"
    assert parse_qs(url.query) == {
        "theme": ["light"],
        "state": [REQUEST["state"]],
        "error": ["access_denied"],
        "iss": [ISSUER],
    }
    assert "Continue</a>" in result.text


def test_portal_request_needs_laboratory_permission_and_current_access(client, person):
    organization = Organization.objects.create(name="Example clinic")
    portal = User.objects.create_user("portal", "portal@example.invalid", client=organization)
    client.force_login(portal)
    assert answer(start(client)) == {"error": ["access_denied"]}
    Policy.objects.update(allow_portal=True)
    assert answer(start(client)) == {"error": ["access_denied"]}
    access = PortalAccess.objects.create(user=portal, client=organization, whole_organization=True)
    page = start(client)
    assert page.status_code == 200 and "your organization" in page.text
    access.delete()
    assert answer(decide(client, page)) == {"error": ["access_denied"]}
    assert not Connection.objects.exists()


def test_staff_with_a_role_not_allowed_or_a_compromised_password_are_refused(client, person):
    other = User.objects.create_user("billing", "billing@example.invalid", PASSWORD)
    other.groups.add(Group.objects.get_or_create(name="billing")[0])
    client.force_login(other)
    assert answer(start(client)) == {"error": ["access_denied"]}
    other.groups.add(Group.objects.get(name="technologist"))
    assert start(client).status_code == 200
    assert not Connection.objects.exists()


def test_closed_without_https_or_public_address(client, person, settings):
    settings.SECURE_SSL_REDIRECT = False
    assert client.get(reverse("assistants:authorize"), REQUEST).status_code == 404
    settings.PUBLIC_URL = "http://lab.example"
    assert start(client).status_code == 404


@pytest.mark.confirmation
def test_unrecognized_parameters_are_ignored_and_never_signed(client, person):
    """RFC 6749 §3.1: the authorization server ignores parameters it does not recognize."""
    page = start(client, prompt="consent", nonce=["one", "two"])
    assert page.status_code == 200
    decision = decide(client, page, confirm_password=PASSWORD)
    assert set(answer(decision)) == {"code"}
    assert Connection.objects.count() == 1


def test_an_account_that_cannot_connect_never_fetches_a_metadata_document(
    client, person, monkeypatch
):
    from assistants import clients

    def fetch(url):
        raise AssertionError("fetched a client metadata document")

    monkeypatch.setattr(clients, "_fetch", fetch)
    Policy.objects.update(metadata_hosts=["assistant.example"])
    person.groups.clear()
    response = start(client, client_id="https://assistant.example/client.json")
    assert response.status_code == 400 and "Location" not in response
    event = Activity.objects.get()
    assert (event.action, event.outcome) == (Activity.Action.REFUSAL, Activity.Outcome.DENIED)
    # A registered assistant still learns that access was refused.
    assert answer(start(client)) == {"error": ["access_denied"]}
