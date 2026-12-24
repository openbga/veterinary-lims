"""What stops a person's work speaks their language (core.language): the warning before an
automatic sign-out, the notice about typing given back after one, and the error pages."""

import re
from datetime import UTC, datetime
from html import unescape

import pytest
from django.conf import settings
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import include, path, reverse
from django.utils import translation
from django.views import defaults

from core.models import UserPreference

CHOSEN = [code for code, _name in settings.LANGUAGES if code != "en"]
SUFFIX = " · OpenBGA Veterinary LIMS"


def broken(request):
    raise RuntimeError("Synthetic failure")


# Addresses that fail on purpose, beside the application's own.
urlpatterns = [
    path("example-400/", defaults.bad_request, {"exception": ValueError()}),
    path("example-500/", broken),
    path("", include("config.urls")),
]


def words(code, text):
    with translation.override(code):
        found = translation.gettext(text)
    assert code == "en" or found != text, f"{code}: {text!r} is not translated"
    return found


def speaks(user, code):
    UserPreference.objects.create(user=user, key="language", value=code)
    return user


def text_of(markup):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", markup))).strip()


def main_of(page):
    body = page.content.decode()
    found = re.search(r"<main\b([^>]*)>(.*?)</main>", body, re.S)
    return found.group(1), text_of(found.group(2)), body


# The warning before the sign-out ---------------------------------------------------------------

WARNING_WORDS = (
    "Still there?",
    "Your session ends soon",
    "If you are signed out, what you have typed in the form is kept for 24 hours and comes back "
    "when you sign in again. Files you chose are not kept.",
    "Sign out",
    "Stay signed in",
    "Close",
)
COUNTDOWN = '<span class="vr-session-countdown" data-vr-session-countdown aria-live="off">{}</span>'
WARNING_SENTENCES = (
    f"You will be signed out in {COUNTDOWN.format('2:00')} because there has been no activity.",
    f"Your session reaches its longest length in {COUNTDOWN.format('5:00')}. Save your work; you "
    "will need to sign in again.",
)
FAILED = "The request could not be completed. Check the connection and try again."


def warning_of(page):
    body = page.content.decode()
    start = body.index('<div class="modal fade vr-confirm-dialog vr-session-warning"')
    return body[start : body.index("<script", start)]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_sign_out_warning_is_in_the_persons_language(client, staff, code):
    user = staff("tech-warned", "technologist")
    if code != "en":
        speaks(user, code)
    client.force_login(user)
    # On a page whose own content is still English, and it names no other language than the page's.
    dialog = warning_of(client.get(reverse("dashboard")))
    assert " lang=" not in re.search(r"<div[^>]*>", dialog).group(0) and 'lang="en"' not in dialog
    for text in WARNING_WORDS:
        assert f">{words(code, text)}<" in dialog, text
    for sentence in WARNING_SENTENCES:
        assert f">{words(code, sentence)}<" in dialog
        assert code == "en" or sentence not in dialog
    # What static/js/session.js says when Stay signed in gets no answer.
    assert f'data-vr-label-failed="{words(code, FAILED)}"' in dialog


def test_the_warnings_script_reads_its_message_from_the_page():
    script = (settings.BASE_DIR / "static/js/session.js").read_text()
    assert 'getAttribute("data-vr-label-failed")' in script


# Typing given back -----------------------------------------------------------------------------

GIVEN_BACK = {
    "token": "synthetic",
    "field": "kept",
    "key": "synthetic",
    "names": "[]",
    "several": "[]",
    "given": "[]",
    "restored": True,
    "nothing": False,
    "changed": "",
    "missed": True,
    "has_files": True,
    "ended_at": datetime(2026, 12, 21, 10, 33, tzinfo=UTC),
    "date_texts": [("Collection date", "2026-1")],
    "discard_url": "/synthetic/",
}
SIGNED_OUT_AT = 'at <time dir="ltr" datetime="%(iso)s">%(when)s</time>'
BACK = f"What you were typing here when you were signed out {SIGNED_OUT_AT} is back in the form."
NOT_BACK = (
    f"What you were typing here when you were signed out {SIGNED_OUT_AT} was kept, but none of it "
    "fits the form as it is now, so it could not be put back."
)
UNKNOWN = (
    "This form was kept without the version of the record you typed it against, so saving it is "
    "refused. "
)
CHANGED = "This record changed after you typed it, so saving this form is refused. "
DISCARD = "hoose Discard to open the form as the record stands now."
CASES = [
    ({}, "Put back", [BACK, "Check it before you send it.", "Files you had chosen were not kept."]),
    ({"changed": "changed"}, "Put back", [BACK, f"{CHANGED}Copy what you need, then c{DISCARD}"]),
    ({"changed": "unknown"}, "Put back", [BACK, f"{UNKNOWN}Copy what you need, then c{DISCARD}"]),
    ({"nothing": True}, "Not put back", [NOT_BACK]),
    ({"nothing": True, "changed": "changed"}, "Not put back", [NOT_BACK, f"{CHANGED}C{DISCARD}"]),
    ({"nothing": True, "changed": "unknown"}, "Not put back", [NOT_BACK, f"{UNKNOWN}C{DISCARD}"]),
]


@pytest.mark.parametrize("code", ["en", *CHOSEN])
@pytest.mark.parametrize(("state", "label", "sentences"), CASES)
def test_the_notice_on_typing_given_back_is_in_the_persons_language(code, state, label, sentences):
    with translation.override(code):
        notice = render_to_string("includes/kept_notice.html", {"kept": GIVEN_BACK | state})
    ended = {"iso": "2026-12-21T05:33:00-05:00", "when": "2026-12-21 05:33"}
    for sentence in sentences:
        found = words(code, sentence)
        assert (found % ended if "%(iso)s" in found else found) in notice
    assert f"{words(code, label)}</span>" in notice
    assert ("Discard" in notice) == (
        code == "en" and (not state.get("nothing") or "changed" in state)
    )
    if code == "en":
        assert "lang=" not in notice
        return
    # The page around it may be English, so each part names its language...
    parts = re.findall(r"<(?:p|a)\b[^>]*>|<span class=\"vr-status[ \"][^>]*>", notice)
    dates = [part for part in parts if part == '<p class="mb-2">']
    assert len(parts) - len(dates) >= 2
    assert all(f' lang="{code}"' in part for part in parts if part not in dates), parts
    # ... but for the dates listed without scripts, whose labels are the form's own.
    listed = "<noscript>" in notice
    assert len(dates) == listed and listed == (not state.get("nothing"))


@pytest.mark.parametrize("code", CHOSEN)
def test_discard_is_told_apart_from_cancel_and_quoted_as_its_button_reads(code):
    """Both can stand in one form: Cancel leaves it, Discard opens it again as the record stands."""
    discard = words(code, "Discard")
    assert discard != words(code, "Cancel")
    for start in (UNKNOWN, CHANGED):
        for quoting in (f"{start}C{DISCARD}", f"{start}Copy what you need, then c{DISCARD}"):
            assert discard in words(code, quoting)


# The error pages -------------------------------------------------------------------------------

DENIED = (
    "Access denied",
    "You do not have access to this page",
    "Your account does not include the role or client access this page needs. Nothing was changed.",
    "If you need access, ask a laboratory administrator.",
)
MISSING = (
    "Not found",
    "Page not found",
    "The address may be mistyped, or the record is not available to your account.",
)
REJECTED = (
    "Request not accepted",
    "The request could not be accepted",
    "The page may have expired. Go back, reload the page and try again.",
)
UNVERIFIED = (
    "Form not submitted",
    "The form could not be submitted",
    "This form could not be verified. Reload the page and try again. Nothing was changed.",
)
KEPT = (
    "What you had typed in it is kept for 24 hours: open the same page again in this browser to "
    "get it back."
)
FAILURE = (
    "Server error",
    "Something went wrong",
    "The server could not complete the request. If you were saving, check whether the change was "
    "recorded before trying again.",
)
HOME = "Go to your home page"


def check_error(page, status, code, texts):
    assert page.status_code == status and page["Content-Language"] == code
    title, *shown = texts
    attributes, main, body = main_of(page)
    bidi = "rtl" if code in ("ar", "ur") else "ltr"
    assert f'<html lang="{code}" dir="{bidi}"' in body
    assert f"<title>{words(code, title)}{SUFFIX}</title>" in body
    assert 'lang="en"' not in attributes
    for text in (*shown, HOME):
        assert words(code, text) in main, text


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_error_pages_are_in_the_persons_language(
    staff, client_org, portal_user, settings, monkeypatch, code
):
    settings.ROOT_URLCONF = __name__
    technologist, sender = staff("tech-stopped", "technologist"), portal_user(client_org)
    if code != "en":
        speaks(technologist, code)
        speaks(sender, code)
    client = Client(raise_request_exception=False, enforce_csrf_checks=True)
    for user, elsewhere in ((technologist, "portal:home"), (sender, "clients:client-list")):
        client.force_login(user)
        check_error(client.get("/no-such-page/"), 404, code, MISSING)
        check_error(client.get(reverse(elsewhere)), 403, code, DENIED)
        check_error(client.get("/example-400/"), 400, code, REJECTED)
        check_error(client.get("/example-500/"), 500, code, FAILURE)
        check_error(client.post(reverse("account-language")), 403, code, UNVERIFIED)
        with monkeypatch.context() as patched:
            patched.setattr("accounts.kept.keep_posted", lambda request: True)
            check_error(client.post(reverse("account-language")), 403, code, (*UNVERIFIED, KEPT))


@pytest.mark.django_db
def test_a_visitor_who_is_not_signed_in_reads_the_error_pages_in_english(settings):
    settings.ROOT_URLCONF = __name__
    client = Client(raise_request_exception=False, headers={"accept-language": "fr"})
    check_error(client.get("/no-such-page/"), 404, "en", MISSING)
    check_error(client.get("/example-500/"), 500, "en", FAILURE)


def test_the_server_error_page_needs_no_database_in_another_language():
    # Without the django_db mark, a query here fails.
    with translation.override("ar"):
        body = defaults.server_error(RequestFactory().get("/")).content.decode()
    assert '<html lang="ar" dir="rtl"' in body and "bootstrap.rtl.min" in body


# What the browser says about a request -----------------------------------------------------------

REQUEST_WORDS = {
    "working": "Working. Please wait.",
    "forbidden": "You do not have permission for that action. Nothing was changed.",
    "failed": "The server could not complete the request (%(status)s). Your input was kept; try "
    "again.",
    "unreachable": "The server could not be reached. Check the connection and try again.",
    "setting-full": "Your display setting applies to this page only: your account already keeps "
    "as many saved list settings and layouts as it can.",
    "setting-refused": "Your display setting could not be saved and applies to this page only. "
    "Reload the page and try again.",
    "setting-unknown": "Your display setting may not have been saved: the server did not confirm "
    "it. Reload the page to see what is saved.",
    "history-order": "The order of the history could not be saved and applies to this page only. "
    "Reload the page and try again.",
}


def request_notice(page):
    found = re.search(
        r'<template id="vr-request-error"([^>]*)>(.*?)</template>', page.content.decode(), re.S
    )
    return dict(re.findall(r'data-vr-label-([a-z-]+)="([^"]*)"', found.group(1))), found.group(2)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_what_the_browser_says_about_a_request_is_in_the_persons_language(client, staff, code):
    user = staff("tech-requests", "technologist")
    if code != "en":
        speaks(user, code)
    client.force_login(user)
    carried, notice = request_notice(client.get(reverse("dashboard")))
    assert {name: unescape(text) for name, text in carried.items()} == {
        name: words(code, text).replace("%(status)s", "{status}")
        for name, text in REQUEST_WORDS.items()
    }
    # The notice is put into a <main> that may be English, so its message names its language.
    named = "" if code == "en" else f' lang="{code}"'
    assert f"<span data-vr-notice-text{named}></span>" in notice


@pytest.mark.django_db
def test_the_portal_and_the_sign_in_page_carry_the_same_words(client, client_org, portal_user):
    english, _notice = request_notice(client.get(reverse("account_login")))
    assert english["working"] == REQUEST_WORDS["working"]
    client.force_login(speaks(portal_user(client_org), "ur"))
    carried, _notice = request_notice(client.get(reverse("portal:home")))
    assert carried["setting-refused"] == words("ur", REQUEST_WORDS["setting-refused"])


def test_the_scripts_name_every_message_about_a_request_and_word_none():
    scripts = {
        name: (settings.BASE_DIR / f"static/js/{name}.js").read_text()
        for name in ("app", "preferences", "history")
    }
    named = set(re.findall(r'requestWords\("([a-z-]+)"\)', scripts["app"]))
    full = re.findall(
        r'"Too many saved preferences\." \? "(\w+)" : "(\w+)"', scripts["preferences"]
    )
    named |= {f"setting-{name}" for name in full[0]}
    named |= {
        f"setting-{name}" for name in re.findall(r'notSaved\("(\w+)"\)', scripts["preferences"])
    }
    named |= set(re.findall(r'detail: \{ name: "([a-z-]+)" \}', scripts["history"]))
    assert named == set(REQUEST_WORDS)
    for name, script in scripts.items():
        for text in REQUEST_WORDS.values():
            # The opening words: a long sentence was split over several strings.
            assert " ".join(text.split()[:4]) not in script, f"{name}.js words {text!r}"
