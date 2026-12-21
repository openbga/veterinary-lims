"""Where you are signed in and Sign-in history in the person's language (core.language), for staff
and client portal accounts alike: headings, columns, notices, dialogs, messages, each entry's
words and the browser's description are translated; times, addresses and the names of browsers
and systems stay as they are."""

import re

import pytest
from django.template import Context, Template
from django.test import Client as BrowserClient
from django.urls import reverse
from django.utils import translation

from accounts import session_list, sessions, signin_history
from accounts.models import AccountSession, SignInEvent, SignInFactor, User

pytestmark = pytest.mark.django_db

Kind = SignInEvent.Kind
Ending = AccountSession.Ending
SESSIONS = "/account/sessions/"
SIGN_INS = "/account/sign-ins/"
FIREFOX = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
LINUX = "Mozilla/5.0 (X11; Linux x86_64) SomeBrowser/1.0"


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


def translated(code, text, context=None):
    with translation.override(code):
        return translation.pgettext(context, text) if context else translation.gettext(text)


def plural(code, singular, plural_text, number):
    with translation.override(code):
        return translation.ngettext(singular, plural_text, number) % {
            "count": number,
            "counter": number,
        }


def signed_in(user, agent=None, address=None, language=None):
    browser = BrowserClient()
    browser.force_login(user)
    changes = {"user_agent": agent} if agent else {}
    if address:
        changes["address"] = address
    if changes:
        AccountSession.objects.filter(pk=browser.session[sessions.SESSION_KEY]).update(**changes)
    if language:
        response = browser.post(reverse("account-language"), {"language": language})
        assert response.status_code == 302
        browser.get(response["Location"])  # takes the Language page's own message
    return browser


def main_part(body):
    """<main> alone: the Help panel beside it keeps the page's help in English."""
    start = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return start.group(0), body[start.start() : body.index("</main>")]


def messages_of(response):
    return [str(message) for message in response.context["messages"]]


def follow(browser, response):
    assert response.status_code == 302, response.status_code
    return browser.get(response["Location"])


def test_where_you_are_signed_in_is_in_a_staff_persons_language(staff):
    person = staff("lang-sessions", "client_services")
    signed_in(person, agent=FIREFOX, address="198.51.100.40")
    me = signed_in(person, agent=LINUX, language="fr")
    page = me.get(SESSIONS).content.decode()
    tag, main = main_part(page)
    assert 'lang="fr"' in tag
    assert f"<title>{translated('fr', 'Where you are signed in')} · " in page
    for text in (
        "The browsers where your account is signed in now. Sign out any you do not recognize or "
        "no longer use.",
        "Open sessions",
        "Browser",
        "Address at sign-in",
        "Last activity",
        "This browser",
        "Use Sign out in the account menu",
        "Sign out of all other sessions",
        "Sign out this session?",
        "That browser goes to the sign-in page at its next request. Anything typed there and not "
        "saved is lost.",
    ):
        assert translated("fr", text) in main, text
        assert f">{text}<" not in main, text
    assert translated("fr", "Signed in", "session start") in main
    # The browser's description is worded in French; the names of browsers and systems are not.
    firefox = translated("fr", "%(browser)s on %(system)s") % {
        "browser": "Firefox",
        "system": "Windows",
    }
    assert firefox in main and "Firefox on Windows" not in main
    assert translated("fr", "Browser on %(system)s") % {"system": "Linux"} in main
    # Records stay as they are.
    assert "198.51.100.40" in main
    # The dialogs are the page's: in French, with French Cancel and Close.
    dialog = re.search(
        r'<div class="modal fade vr-confirm-dialog" id="sign-out-others"[^>]*>', main
    )
    assert 'lang="fr"' in dialog.group(0)
    assert f">{translated('fr', 'Cancel')}</button>" in main and ">Cancel</button>" not in main
    assert f'aria-label="{translated("fr", "Close")}"' in main
    # Ending another session is not the account menu's Sign out, which ends one's own.
    ending = translated("fr", "Sign out", "another session")
    assert ending != translated("fr", "Sign out") and f">{ending}<span" in main
    label = translated("fr", "Sign out %(browser)s", "another session") % {"browser": firefox}
    assert f">{label}</button>" in main
    # The footer's link to Sign-in history is kept inside the translated sentence.
    assert f'<a href="{SIGN_INS}">{translated("fr", "Sign-in history")}</a>' in main


def test_the_english_pages_are_unchanged(staff):
    person = staff("lang-english", "client_services")
    signed_in(person, agent=FIREFOX)
    me = signed_in(person)
    tag, main = main_part(me.get(SESSIONS).content.decode())
    assert "lang=" not in tag
    assert "Firefox on Windows" in main and ">Cancel</button>" in main
    assert ">Sign out<span" in main and ">Sign out Firefox on Windows</button>" in main
    assert 'aria-label="Close"' in main
    dialog = re.search(
        r'<div class="modal fade vr-confirm-dialog" id="sign-out-others"[^>]*>', main
    )
    assert "lang=" not in dialog.group(0)
    assert (
        'See <a href="/account/sessions/">Where you are signed in</a> to sign out a session.'
        in me.get(SIGN_INS).content.decode()
    )


def test_sign_in_history_is_in_a_portal_persons_language(client_org, portal_user):
    person = portal_user(client_org, "lang-history")
    signin_history.record(person, Kind.FAILED, None, factor=SignInFactor.PASSWORD)
    signin_history.record(person, Kind.FAILED, None, factor=SignInFactor.CODE)
    me = signed_in(person, language="ar")
    page = me.get(SIGN_INS).content.decode()
    tag, main = main_part(page)
    assert 'lang="ar"' in tag and 'dir="rtl"' in page
    for text in ("Recent activity", "When", "Event", "Details", "Address", "Not recorded"):
        assert translated("ar", text) in main, text
        assert f">{text}<" not in main, text
    for text in ("Password not accepted", "Emailed code not accepted", "Unknown browser"):
        assert translated("ar", text) in main and text not in main, text
    assert translated("ar", "Sign-in failed", "sign-in history") in main
    # The person's own sign-in: its event and what it proved.
    assert translated("ar", "Signed in", "sign-in history") in main
    # The warning counts the two failures in Arabic, and tells a portal account to tell the
    # laboratory.
    with translation.override("ar"):
        warning = translation.ngettext(
            "%(counter)s attempt listed below was not let through. If you do not recognize it, "
            "change your password from the account menu and tell the laboratory.",
            "%(counter)s attempts listed below were not let through. If you do not recognize them, "
            "change your password from the account menu and tell the laboratory.",
            2,
        ) % {"counter": 2}
    assert warning in main
    assert f'<a href="{SESSIONS}">{translated("ar", "Where you are signed in")}</a>' in main
    # A date with its time keeps its order right to left.
    assert '<time dir="ltr" datetime=' in main and "<time datetime=" not in main


def test_the_empty_history_is_translated(staff):
    person = staff("lang-empty", "client_services")
    me = signed_in(person, language="es")
    # The sign-in itself is an entry (entries cannot be deleted), so only the state's text is read.
    with translation.override("es"):
        body = translation.gettext(
            "Nothing was recorded for your account in the last %(days)s days."
        ) % {"days": signin_history.RECENT_DAYS}
    page = me.get(SIGN_INS)
    assert page.context["empty_body"] == body
    assert not body.startswith("Nothing was recorded")


def test_each_kind_factor_and_ending_has_a_translated_name():
    assert set(signin_history.KIND_NAMES) == set(Kind)
    assert set(signin_history.FACTOR_NAMES) == set(SignInFactor)
    assert set(signin_history.ENDING_NAMES) == set(Ending)
    # In English the page reads as the model's labels, but for the ending Sign out.
    with translation.override("en"):
        assert {key: str(name) for key, name in signin_history.KIND_NAMES.items()} == dict(
            Kind.choices
        )
        assert {key: str(name) for key, name in signin_history.FACTOR_NAMES.items()} == dict(
            SignInFactor.choices
        )
        endings = {key: str(name) for key, name in signin_history.ENDING_NAMES.items()}
        assert endings == {**dict(Ending.choices), Ending.SIGNED_OUT: "With Sign out"}
    # Each name is translated in every catalogue (tests/test_language.py checks that every
    # message is); here, that each name is a message at all.
    for names in (
        signin_history.KIND_NAMES,
        signin_history.FACTOR_NAMES,
        signin_history.ENDING_NAMES,
    ):
        with translation.override("en"):
            english = {key: str(name) for key, name in names.items()}
        with translation.override("hi"):
            same = [key for key, name in names.items() if str(name) == english[key]]
        assert not same, same


def test_signing_out_other_sessions_says_so_in_the_persons_language(staff):
    person = staff("lang-sign-out", "client_services")
    first = signed_in(person)
    second = signed_in(person)
    me = signed_in(person, language="es")
    page = follow(me, me.post("/account/sessions/others/sign-out/", {"drawn_at": ""}))
    assert messages_of(page) == [
        plural(
            "es",
            "Signed out of %(count)s other session.",
            "Signed out of %(count)s other sessions.",
            2,
        )
    ]
    # Nothing left to sign out, and a session that already ended.
    page = follow(me, me.post("/account/sessions/others/sign-out/", {"drawn_at": ""}))
    assert messages_of(page) == [
        translated("es", "No other session was open, so none was signed out.")
    ]
    ended = first.session[sessions.SESSION_KEY]
    page = follow(me, me.post(f"/account/sessions/{ended}/sign-out/"))
    assert messages_of(page) == [translated("es", session_list.NOT_OPEN)]
    assert translated("es", session_list.NOT_OPEN) != session_list.NOT_OPEN
    assert AccountSession.objects.get(pk=second.session[sessions.SESSION_KEY]).ended_at


def test_the_services_refusals_are_english_and_shown_translated(staff):
    person = staff("lang-refused", "client_services")
    other = signed_in(person)
    # A shared demonstration account keeps its language in the browser's session.
    User.objects.filter(pk=person.pk).update(credentials_locked=True)
    me = signed_in(person, language="pt")
    page = follow(me, me.post("/account/sessions/others/sign-out/", {"drawn_at": ""}))
    assert messages_of(page) == [translated("pt", session_list.LOCKED_REFUSAL)]
    assert translated("pt", session_list.LOCKED_REFUSAL) != session_list.LOCKED_REFUSAL
    assert AccountSession.objects.get(pk=other.session[sessions.SESSION_KEY]).ended_at is None
    # The services raise English, whatever language is active.
    with translation.override("pt"):
        with pytest.raises(Exception) as raised:
            session_list.sign_out_other(
                actor=person, current=me.session[sessions.SESSION_KEY], session_id="x"
            )
    assert str(raised.value.args[0]) == session_list.LOCKED_REFUSAL


def test_a_confirm_dialog_not_marked_translated_stays_english():
    template = Template(
        '{% load ui %}{% confirm_dialog id="d" label="Close account" body="Closing is final." '
        'action="/close/" %}'
    )
    with translation.override("fr"):
        html = template.render(Context({}))
    assert 'id="d" lang="en"' in html
    assert ">Cancel</button>" in html and 'aria-label="Close"' in html
