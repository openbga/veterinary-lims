"""The pages where an assistant is approved, listed and ended, in the person's language
(core.language). What an approval is bound to, what an assistant is told and what is kept stay in
English, whatever language the person chose."""

import re

import pytest
from django.conf import settings as project
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.html import escape

from accounts import confirmation
from accounts.models import User
from assistants import base, registry
from assistants.models import OPTIONAL_CLASSES, Activity, Client, Connection, Disclosure, Policy
from clients.models import Client as Organization
from clients.models import PortalAccess
from core.models import UserPreference
from tests.conftest import PASSWORD

from .test_connection_views import path, rows  # noqa: F401 - rows is a fixture
from .test_consent import DESTINATION, LOCAL, answer, decide, person, start  # noqa: F401 - person is a fixture

pytestmark = [pytest.mark.django_db, pytest.mark.confirmation]

CHOSEN = [code for code, _name in project.LANGUAGES if code != "en"]
# Words two languages share with English.
SAME = {("fr", "Assistant")}
ACCEPT = {"Accept": "text/html"}


def speaks(user, code):
    UserPreference.objects.update_or_create(user=user, key="language", defaults={"value": code})


def worded(code, text, context=None, **values):
    with translation.override(code):
        found = translation.pgettext(context, text) if context else translation.gettext(text)
    assert found != text or (code, text) in SAME, f"{text!r} has no {code} words"
    return found % values if values else found


def days(code, count):
    with translation.override(code):
        return translation.ngettext("%(counter)s day", "%(counter)s days", count) % {
            "counter": count
        }


def main_part(response, status=200):
    """<main>'s tag and content: the Help panel beside it keeps the page's help in English."""
    assert response.status_code == status, (response.status_code, response.get("Location"))
    body = response.content.decode()
    tag = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return tag.group(0), body[tag.end() : body.index("</main>")]


def says(main, code, text, context=None, **values):
    found = worded(code, text, context, **values)
    assert found in main or escape(found) in main, text
    if (code, text) not in SAME:
        english = text % values if values else text
        assert f">{english}<" not in main and f">{escape(english)}<" not in main, text


def told(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


@pytest.mark.parametrize("code", CHOSEN)
def test_the_approval_is_in_the_persons_language(client, person, code):  # noqa: F811
    speaks(person, code)
    Policy.objects.update(
        groups=["accessions", "animals", "orders", "results", "catalog", "clients"],
        classes=[key.value for key in OPTIONAL_CLASSES],
        idle_days=1,
    )
    page = start(client, redirect_uri=LOCAL)
    tag, main = main_part(page)
    assert f'lang="{code}"' in tag and page["Content-Language"] == code
    assert f"<title>{worded(code, 'Connect an assistant')} · " in page.text
    for text in (
        "Assistant connections",
        "Approve only a request you started in an assistant you trust.",
        "Return to this computer",
        "A program on this computer will receive your decision. Continue only if you just started "
        "the connection in that program.",
        "Connection request",
        "Assistant",
        "Return to",
        "Your account",
        "Connection limits",
        "Assistant ID",
        "What the assistant can read",
        "The assistant acts as you and as nobody else.",
        "It can read your name, your roles, the laboratory's name and the look-ups this connection "
        "may use.",
        "It can also read what these look-ups return of the records you can open yourself.",
        "It cannot make changes.",
        "You can end this connection at any time from <strong>Assistant connections</strong> in "
        "your account menu.",
        "Approve connection",
        "Decline",
        "Your password",
    ):
        says(main, code, text)
    says(
        main,
        code,
        "Up to %(lifetime)s, ending after %(idle)s without use",
        lifetime=days(code, 30),
        idle=days(code, 1),
    )
    # Every look-up offered to staff and every optional class, each in the person's words.
    shown = re.findall(r"<li>(.*?)</li>", main[main.index("<ul>") :])
    offered = [tool.title for tool in registry.TOOLS if tool.audience != "portal"]
    assert shown == [escape(worded(code, title)) for title in offered]
    says(
        main,
        code,
        "Look-ups return record facts such as numbers, statuses, species, tests, results and "
        "dates, and also: %(classes)s.",
        classes=_joined(code),
    )
    # The records' own: the assistant's name and ID, the host and the username.
    for kept in ("Example reader", "example-reader", "127.0.0.1:52801", person.username):
        assert f">{kept}<" in main, kept

    refused = main_part(decide(client, page))[1]
    says(refused, code, "Enter your password to save this change.")
    approved = client.post(
        reverse("assistants:authorize"),
        {
            "approval": page.context["form"]["approval"].value(),
            "decision": "approve",
            "confirm_password": PASSWORD,
        },
        secure=True,
        headers=ACCEPT,
    )
    assert f"<title>{worded(code, 'Return to the assistant')} · " in approved.text
    says(main_part(approved)[1], code, "Continue")
    says(
        approved.text,
        code,
        'If you are still here, continue to <strong class="text-break" dir="ltr">%(host)s</strong> '
        "to send your decision.",
        host="127.0.0.1:52801",
    )
    row = Connection.objects.get()
    assert row.tools == [tool.name for tool in registry.TOOLS if tool.audience != "portal"]
    assert row.classes == [key.value for key in OPTIONAL_CLASSES]


def _joined(code):
    with translation.override(code):
        between = translation.gettext("; ")
    return between.join(worded(code, Disclosure(key).label) for key in OPTIONAL_CLASSES)


def test_a_language_changed_while_the_page_is_open_leaves_the_approval_as_it_was(
    client,
    person,  # noqa: F811
):
    Policy.objects.update(groups=["animals"], classes=["text"])
    page = start(client)
    speaks(person, "ar")
    assert set(answer(decide(client, page, confirm_password=PASSWORD))) == {"code"}
    page = start(client)
    speaks(person, "bn")
    assert set(answer(decide(client, page))) == {"code"}
    assert Connection.objects.count() == 2


@pytest.mark.parametrize("code", CHOSEN)
def test_a_portal_account_reads_what_it_offers_in_its_language(client, person, code):  # noqa: F811
    organization = Organization.objects.create(name="Example clinic")
    portal = User.objects.create_user("portal", "portal@example.invalid", client=organization)
    PortalAccess.objects.create(user=portal, client=organization, whole_organization=True)
    Policy.objects.update(allow_portal=True, groups=["results"])
    speaks(portal, code)
    client.force_login(portal)
    _tag, main = main_part(start(client))
    says(
        main,
        code,
        "It can read your name, your organization, the laboratory's name and the look-ups this "
        "connection may use.",
    )
    for text in ("List your submissions", "List a submission's reports"):
        says(main, code, text)
    says(
        main,
        code,
        "Look-ups return record facts such as numbers, statuses, species, tests, results and "
        "dates, and nothing else.",
    )
    # The account has no password to confirm with: told in its language, and nothing to approve.
    says(main, code, confirmation.NO_METHOD)
    assert re.search(r'value="approve" disabled', main)


@pytest.mark.parametrize("code", CHOSEN)
def test_a_request_that_cannot_be_checked_says_so(client, person, code):  # noqa: F811
    speaks(person, code)
    tag, main = main_part(start(client, client_id="unknown"), status=400)
    assert f'lang="{code}"' in tag
    says(main, code, "Connection unavailable")
    says(
        main,
        code,
        "This request is invalid or has expired. Start again from your assistant. If the problem "
        "continues, contact your administrator.",
    )


@pytest.mark.parametrize("code", CHOSEN)
def test_a_persons_connections_and_their_end(client, rows, code):  # noqa: F811
    own, _other = rows
    speaks(own.user, code)
    client.force_login(own.user)
    address = reverse("assistants:connections")
    page = client.get(address)
    tag, main = main_part(page)
    assert f'lang="{code}"' in tag
    assert f"<title>{worded(code, 'Assistant connections')} · " in page.text
    for text in (
        "Assistants you connected act as you. End any connection you no longer use or recognize.",
        "Filter assistant connections",
        "Assistant name",
        "Last used",
        "End connection",
        "End this connection?",
        "The assistant loses this access immediately. To connect again, start a new request from "
        "your assistant.",
    ):
        says(main, code, text)
    for text, context in (
        ("Approved", "assistant connection"),
        ("End", "assistant connection"),
        ("Never", "last used"),
        ("connections", "list noun"),
    ):
        says(main, code, text, context)
    approved = own.approved_at.astimezone(timezone.get_default_timezone())
    says(
        main,
        code,
        "to %(assistant)s, approved %(approved)s",
        assistant="Alpha reader",
        approved=f"{approved:%Y-%m-%d %H:%M}",
    )
    says(main, code, "End connection %(assistant)s", assistant="Alpha reader")
    assert re.search(rf'id="end-{own.pk}" lang="{code}"', main)
    until = _until(own)
    says(main, code, ENDS, "assistant connection", iso=until.isoformat(), when=_shown(until))

    for message in ("Ended the connection to %(assistant)s.", None):
        ended = client.post(path("disconnect", own))
        assert ended.url == address
        assert told(ended)[-1] == (
            worded(code, message, assistant="Alpha reader")
            if message
            else worded(code, "This connection has already ended.")
        )
    own.refresh_from_db()
    assert own.end_reason == "Ended by the account holder."  # kept in English
    main = main_part(client.get(address))[1]
    says(main, code, "Ended", "assistant connection")
    until = own.ended_at.astimezone(timezone.get_default_timezone())
    says(main, code, ENDED, "assistant connection", iso=until.isoformat(), when=_shown(until))
    says(
        main_part(client.get(address, {"q": "no such assistant"}))[1],
        code,
        "Check the spelling or clear the filters.",
    )
    empty = User.objects.create_user("third", "third@example.invalid", PASSWORD)
    speaks(empty, code)
    client.force_login(empty)
    main = main_part(client.get(address))[1]
    says(main, code, "No assistant connections yet")
    says(main, code, "A connection appears here once its approval is given.")


TIME = '<time class="vr-nowrap" dir="ltr" datetime="%(iso)s">%(when)s</time>'
ENDS, ENDED, EXPIRED = f"Ends {TIME}", f"Ended {TIME}", f"Expired {TIME}"


def _until(row):
    return base.live_until(row, base.current_policy()).astimezone(timezone.get_default_timezone())


def _shown(moment):
    return f"{moment:%Y-%m-%d %H:%M}"


@pytest.mark.parametrize("rows", [8], indirect=True)
@pytest.mark.parametrize("code", CHOSEN)
def test_a_connection_past_a_limit_says_it_expired(client, rows, code):  # noqa: F811
    own, _other = rows
    speaks(own.user, code)
    client.force_login(own.user)
    main = main_part(client.get(reverse("assistants:connections")))[1]
    until = _until(own)
    says(main, code, EXPIRED, "assistant connection", iso=until.isoformat(), when=_shown(until))


@pytest.mark.parametrize("code", CHOSEN)
def test_an_administrator_ends_a_connection_in_their_language(client, rows, code):  # noqa: F811
    admin, other = rows
    admin.user.groups.add(Group.objects.get_or_create(name="admin")[0])
    speaks(admin.user, code)
    client.force_login(admin.user)
    listed = client.get(reverse("assistants:all-connections"))
    tag, main = main_part(listed)
    assert f'lang="{code}"' in tag
    assert f"<title>{worded(code, 'All assistant connections')} · " in listed.text
    says(main, code, "Assistant or username")
    says(main, code, "Account")
    says(
        main,
        code,
        'Review connections across accounts. Manage who may connect in <a href="%(settings_url)s">'
        "Assistant access</a>.",
        settings_url=reverse("assistants:settings"),
    )
    says(main, code, "to %(assistant)s for %(account)s", assistant="Beta reader", account="second")

    url = path("end", other)
    # As the form dialog fetches it: the fragment says which language it is in.
    fragment = client.get(url, headers={"X-VR-Form": "1"}).text
    assert re.search(rf'<section lang="{code}" data-vr-form-page', fragment)
    page = client.get(url)
    tag, main = main_part(page)
    assert f'lang="{code}"' in tag
    assert f"<title>{worded(code, 'End connection')} · " in page.text
    approved = other.approved_at.astimezone(timezone.get_default_timezone())
    says(
        main,
        code,
        'End access for <strong class="text-break">%(assistant)s</strong> through <strong '
        'class="text-break">%(account)s</strong>, approved <time class="vr-nowrap" '
        'dir="ltr" datetime="%(iso)s">'
        "%(when)s</time>. The account holder must approve a new connection to restore access.",
        assistant="Beta reader",
        account="second",
        iso=approved.isoformat(timespec="microseconds"),
        when=_shown(approved),
    )
    for text in (
        "All assistant connections",
        "Access stops immediately",
        "End access",
        "Reason",
        "Kept with the ended connection.",
        confirmation.LEGEND,
        "Your password",
    ):
        says(main, code, text)
    refused = main_part(client.post(url, {"reason": "Review", "confirm_password": "wrong"}))[1]
    says(refused, code, "Incorrect password.")
    ended = client.post(url, {"reason": "Retiring this assistant", "confirm_password": PASSWORD})
    assert told(ended) == [
        worded(code, "Ended the connection to %(assistant)s.", assistant="Beta reader")
    ]
    assert told(client.get(url))[-1] == worded(code, "This connection has already ended.")
    other.refresh_from_db()
    assert other.end_reason == "Retiring this assistant" and other.ended_by == admin.user
    assert Activity.objects.get().action == Activity.Action.ENDED


@pytest.mark.parametrize("code", ["ar", "ur"])
def test_the_address_to_check_reads_left_to_right(client, person, code):  # noqa: F811
    """Laid out right to left, [::1]:52801 would read 52801:[1::]."""
    host = "[::1]:52801"
    Client.objects.update(
        redirect_uris=[DESTINATION, f"http://{host}/connect"], client_id="https://reader.example/"
    )
    speaks(person, code)
    page = start(client, client_id="https://reader.example/", redirect_uri=f"http://{host}/connect")
    main = main_part(page)[1]
    for value in (host, "https://reader.example/"):
        assert f'<bdi dir="ltr">{value}</bdi>' in main
    declined = client.post(
        reverse("assistants:authorize"),
        {"approval": page.context["form"]["approval"].value(), "decision": "deny"},
        secure=True,
        headers=ACCEPT,
    )
    assert f'dir="ltr">{host}</strong>' in main_part(declined)[1]


def test_an_administrator_who_cannot_confirm_is_told_in_their_language(client, rows):  # noqa: F811
    admin, other = rows
    admin.user.groups.add(Group.objects.get_or_create(name="admin")[0])
    admin.user.set_unusable_password()
    admin.user.save(update_fields=["password"])
    speaks(admin.user, "ur")
    client.force_login(admin.user)
    main = main_part(client.get(path("end", other)))[1]
    says(main, "ur", confirmation.NO_METHOD)
    assert 'type="submit"' not in main


def test_an_address_with_an_unknown_page_size_is_refused_in_the_persons_language(
    client,
    rows,  # noqa: F811
):
    own, _other = rows
    speaks(own.user, "fr")
    client.force_login(own.user)
    refused = client.get(reverse("assistants:connections"), {"per_page": "7"})
    assert refused.status_code == 400
    assert refused.text == worded("fr", "Choose a valid sort order and page size.")


def test_the_english_pages_mark_no_language(client, rows, person):  # noqa: F811
    own, _other = rows
    for page in (start(client), client.get(reverse("assistants:connections"))):
        tag, main = main_part(page)
        assert "lang=" not in tag and "lang=" not in main
    client.force_login(own.user)
    main = main_part(client.get(reverse("assistants:connections")))[1]
    assert "Ends <time" in main and ">End connection Alpha reader</button>" in main


def test_names_are_escaped_once(client, rows, person):  # noqa: F811
    own, _other = rows
    name = "Reader <b>& Co</b>"
    escaped = "Reader &lt;b&gt;&amp; Co&lt;/b&gt;"
    own = Connection.objects.create(
        user=own.user,
        client_name=name,
        client_id="escaped",
        tools=["whoami"],
        redirect_uri=own.redirect_uri,
        resource=own.resource,
        expires_at=own.expires_at,
    )
    Client.objects.update(name=name)
    speaks(own.user, "es")
    speaks(person, "es")
    pages = [main_part(start(client))[1]]
    client.force_login(own.user)
    pages.append(main_part(client.get(reverse("assistants:connections")))[1])
    assert f">Finalizar conexión con {escaped}</button>" in pages[-1]
    own.user.groups.add(Group.objects.get_or_create(name="admin")[0])
    pages.append(main_part(client.get(reverse("assistants:all-connections")))[1])
    pages.append(main_part(client.get(path("end", own)))[1])
    for main in pages:
        assert escaped in main and "<b>" not in main and "&amp;amp;" not in main


def test_what_an_assistant_is_told_stays_english(person):  # noqa: F811
    Policy.objects.update(groups=["animals"], classes=["text"])
    policy = Policy.objects.get()
    with translation.override("ar"):
        offer = registry.offer(person, policy)
        assert offer.descriptions[1] == "Find animals"
        assert offer.class_labels == ("Text people wrote",)
        row = Connection(user=person, tools=list(offer.tools), classes=list(offer.classes))
        listed = registry.list_tools(row, policy)
        answered = registry.invoke(row, policy, "whoami", {}).result["structuredContent"]
    assert [tool["title"] for tool in listed] == list(offer.descriptions)
    assert answered["look_ups"] == list(offer.descriptions[1:])
