"""The two pages a sign-in can be held at, in the person's language (core.language), for staff and
client portal accounts alike: Choose a new password (accounts.compromised) with the password rule
(accounts.passwords), and Set up a second sign-in factor (accounts.enrolment). English is what it
was; a role keeps the English name the account menu shows."""

import re

import pytest
from allauth.mfa.models import Authenticator
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from django.conf import settings as project
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client as BrowserClient
from django.urls import reverse
from django.utils import translation
from django.utils.html import escape

from accounts import compromised, passwords
from accounts.models import CompromisedPassword, User
from clients.models import Client
from core import second_factor
from core.models import SecondFactorRule, UserPreference

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db

CHOSEN = [code for code, _name in project.LANGUAGES if code != "en"]
NEW_PAGE = "/account/new-password/"
SETUP = "/account/second-factor/"
NEW_PASSWORD = "copper lantern orchard seventeen"
MARKED_ON = (
    'An administrator of your laboratory marked your password as compromised on <time datetime="'
    '%(iso)s">%(when)s</time>: someone else may know it. It no longer signs you in on its own, and '
    "until you choose a new one this session opens only this page. Every session of your account "
    "that was open when it was marked has ended."
)


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def proved_beyond_the_password(monkeypatch):
    """A marked account's session stays open only when its sign-in used more than the password."""
    monkeypatch.setattr(compromised, "beyond_password", lambda factor: True)


def translated(code, text, **values):
    with translation.override(code):
        found = translation.gettext(text)
    assert found != text, f"{text!r} has no {code} translation"
    return found % values if values else found


def speaks(user, code):
    UserPreference.objects.create(user=user, key="language", value=code)


def require(**parts):
    SecondFactorRule.objects.update_or_create(
        pk=1,
        defaults={"staff": False, "admin_console": False, "portal": False, "roles": [], **parts},
    )


def main_part(response):
    """<main>'s tag and content: the Help panel beside it keeps the page's help in English."""
    assert response.status_code == 200, (response.status_code, response.headers.get("Location"))
    body = response.content.decode()
    start = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return start.group(0), body[start.end() : body.index("</main>")]


def marked(user):
    """A browser signed in to `user`'s account, whose password is marked as compromised."""
    owner = User.objects.create_superuser("held-owner", "held-owner@example.invalid", "x-pass-81!")
    compromised.mark_compromised(
        actor=owner,
        account_id=user.pk,
        reason="Synthetic test",
        drawn=compromised.drawn_password(user),
    )
    user.refresh_from_db()
    browser = BrowserClient()
    browser.force_login(user)
    return browser


def choose(browser, user, password, confirmation=None):
    mark = CompromisedPassword.objects.filter(user=user).latest("pk")
    return browser.post(
        NEW_PAGE,
        {
            "new_password1": password,
            "new_password2": confirmation or password,
            "mark": str(mark.pk),
        },
    )


# --- Choose a new password -----------------------------------------------------------------------


@pytest.mark.parametrize("code", CHOSEN)
def test_choose_a_new_password_is_in_the_persons_language(make_user, code):
    person = make_user("held-new", "client_services")
    speaks(person, code)
    browser = marked(person)
    page = browser.get(NEW_PAGE)
    tag, main = main_part(page)
    assert f'lang="{code}"' in tag and page["Content-Language"] == code
    assert f"<title>{translated(code, 'Choose a new password')} · " in page.content.decode()
    for text in (
        "Choose a new password",
        "Your password was marked as compromised. Choose a new one before you continue.",
        "Why it is needed",
        "Choose a password you have not used before, here or anywhere else. The marked password "
        "cannot be chosen again.",
        "New password",
        "New password confirmation",
        "Enter the same password as before, for verification.",
        "Save the new password",
        "Sign out",
        # The rule under New password, Django's own lines with it.
        "Your password can’t be too similar to your other personal information.",
        "Your password can’t be a commonly used password.",
        "Your password can’t be one that was marked as compromised for your account.",
        passwords.GUIDANCE,
    ):
        assert translated(code, text) in main, text
        assert text not in main, text
    assert (
        translated(code, "Your password must contain at least %(minimum)s characters.", minimum=15)
        in main
    )
    assert 'lang="en"' not in main
    # The date the password was marked is set apart, so its digits keep their order.
    why = re.search(r"<p>([^<]*)<time datetime=\"[^\"]+\">[^<]+</time>([^<]*)</p>", main)
    assert why, "the paragraph with the date"
    sentence = translated(code, MARKED_ON)
    assert why.groups() == (sentence.split("<time")[0], sentence.split("</time>")[1])

    for typed, confirmation, refusal in (
        (NEW_PASSWORD, "something else entirely", "The two password fields didn’t match."),
        (
            PASSWORD,
            None,
            "This password was marked as compromised for this account. Choose a different one.",
        ),
    ):
        _tag, main = main_part(choose(browser, person, typed, confirmation))
        assert translated(code, refusal) in main, refusal
        assert refusal not in main, refusal

    saved = choose(browser, person, NEW_PASSWORD)
    assert saved.status_code == 302
    shown = browser.get(saved["Location"])
    assert translated(code, "Your new password is saved.") in [
        str(message) for message in shown.context["messages"]
    ]


def test_the_english_page_is_as_before(make_user):
    person = make_user("held-english", "client_services")
    browser = marked(person)
    tag, main = main_part(browser.get(NEW_PAGE))
    assert "lang=" not in tag and "lang=" not in main
    words = re.sub(r"</?time[^>]*>", "", main)
    assert "An administrator of your laboratory marked your password as compromised on " in words
    assert ": someone else may know it. It no longer signs you in on its own" in words
    assert "<li>Your password must contain at least 15 characters.</li>" in main


def test_a_portal_person_and_a_changed_mark(make_user):
    organization = Client.objects.create(name="Example Clinic")
    person = make_user("held-portal", client=organization)
    speaks(person, "fr")
    browser = marked(person)
    tag, _main = main_part(browser.get(NEW_PAGE))
    assert 'lang="fr"' in tag
    response = browser.post(
        NEW_PAGE, {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD, "mark": "999999"}
    )
    assert response.status_code == 302 and response["Location"] == NEW_PAGE
    shown = [str(message) for message in browser.get(NEW_PAGE).context["messages"]]
    assert shown == [translated("fr", compromised.NOT_THE_DRAWN_MARK)]


def test_no_way_to_choose_one_is_explained_in_the_persons_language(make_user, monkeypatch):
    person = make_user("held-sso", "client_services")
    speaks(person, "es")
    browser = marked(person)
    monkeypatch.setattr("accounts.middleware.started_by_single_sign_on", lambda request: True)
    page = browser.get(NEW_PAGE)
    _tag, main = main_part(page)
    assert page.context["form"] is None
    assert translated("es", compromised.NO_AUTHENTICATOR) in main
    assert translated("es", "Ask your administrator") in main


def test_a_shared_account_reads_why_in_the_browsers_language(make_user):
    person = make_user("held-shared", "client_services")
    browser = marked(person)
    User.objects.filter(pk=person.pk).update(credentials_locked=True)
    # A shared account keeps its choice in the browser's session (core.language).
    session = browser.session
    session["vr_language"] = "pt"
    session.save()
    _tag, main = main_part(browser.get(NEW_PAGE))
    text = (
        "This shared demonstration account cannot change its password. Sign out and sign in with "
        "another account."
    )
    assert translated("pt", text) in main and text not in main


# --- The password rule wherever it is stated ------------------------------------------------------


def test_change_password_states_the_rule_in_the_persons_language(make_user, client):
    person = make_user("rule-hindi", "client_services")
    speaks(person, "hi")
    require(staff=True)
    Authenticator.objects.create(user=person, type=Authenticator.Type.TOTP, data={})
    client.force_login(person)
    tag, main = main_part(client.get(reverse("account_change_password")))
    assert 'lang="hi"' in tag
    covered = (
        "Your password must contain at least %(minimum)s characters, because the laboratory "
        "requires a second sign-in factor of your account."
    )
    assert translated("hi", covered, minimum=8) in main
    assert "Your password" not in main


@pytest.mark.parametrize("code", CHOSEN)
def test_another_accounts_rule_names_the_account_in_every_language(make_user, code):
    """The admin console's page for someone else's password never says "your password"."""
    person = make_user("rule-other", "client_services")
    english = passwords.guidance(person, own=False)
    with translation.override(code):
        lines = passwords.guidance(person, own=False)
        own = passwords.guidance(person, own=True)
    assert len(lines) == len(english) == len(own)
    assert not set(lines) & set(english), "a line stayed in English"
    # Only the advice is the same whoever the password is for.
    assert set(lines) & set(own) == {translated(code, passwords.GUIDANCE)}


@pytest.mark.parametrize("code", CHOSEN)
@pytest.mark.parametrize(
    ("typed", "refusal"),
    [
        ("aaaaaaaaaaaaaaaaaaaa", "This password repeats one character or a short text."),
        ("abcdefghijklmnopqrst", "This password is a run of letters, digits or keyboard keys."),
        (
            "Veterinary LIMS 2026!",
            "This password is a name of this laboratory, this application or the account with only "
            "digits, symbols, spaces or letter case changed.",
        ),
    ],
)
def test_a_refusal_is_in_the_active_language(make_user, code, typed, refusal):
    person = make_user("rule-refused", "client_services")
    with translation.override(code), pytest.raises(ValidationError) as raised:
        passwords.ExpectedPasswordValidator().validate(typed, person)
    assert raised.value.messages == [translated(code, refusal)]
    with translation.override(code), pytest.raises(ValidationError) as raised:
        passwords.LengthByFactorValidator().validate("short", person)
    assert raised.value.messages == [
        translated(
            code,
            "This password is too short. It must contain at least %(min_length)s characters.",
            min_length=15,
        )
    ]


@pytest.mark.parametrize("code", CHOSEN)
def test_djangos_own_refusals_are_translated_in_every_language(make_user, code):
    """Django has no Hindi, Bengali or Urdu for these: the application's catalogues do."""
    person = make_user("rule-similar", "client_services")
    with translation.override(code), pytest.raises(ValidationError) as raised:
        passwords.AccountSimilarityValidator().validate("rule-similar-12", person)
    assert raised.value.messages == [
        translated(
            code,
            "The password is too similar to the %(verbose_name)s.",
            verbose_name=translated(code, "username"),
        )
    ]


def test_the_admin_consoles_page_for_another_account_states_the_rule_for_it(make_user, client):
    person = make_user("rule-managed", "client_services")
    owner = make_user("rule-owner", is_staff=True, is_superuser=True)
    speaks(owner, "fr")
    client.force_login(owner)
    page = client.get(reverse("admin:auth_user_password_change", args=[person.pk]))
    body = page.content.decode()
    for text in (
        "The password can’t be too similar to the account’s other personal information.",
        "The password can’t be a commonly used password.",
    ):
        assert translated("fr", text) in body, text
    assert (
        translated("fr", "The password must contain at least %(minimum)s characters.", minimum=15)
        in body
    )
    assert translated("fr", "Your password can’t be a commonly used password.") not in body


# --- Set up a second sign-in factor ---------------------------------------------------------------


@pytest.mark.parametrize("code", CHOSEN)
def test_the_setup_page_is_in_the_persons_language(make_user, client, code):
    person = make_user("held-setup", "supervisor", "technologist")
    speaks(person, code)
    require(staff=True, roles=["supervisor", "technologist"])
    client.force_login(person)
    page = client.get(SETUP)
    tag, main = main_part(page)
    assert f'lang="{code}"' in tag
    assert f"<title>{translated(code, 'Set up a second sign-in factor')} · " in (
        page.content.decode()
    )
    for text in (
        "Your laboratory requires a second sign-in factor for your account before you continue.",
        "Why it is needed",
        "every staff account",
        "Until your account has one, this session opens only the pages that set it up.",
        "How to set it up",
        "Set up authenticator app",
        "Install an authenticator app on your phone, if you have none.",
        "Save the recovery codes shown next somewhere safe. Each one signs you in once if you "
        "lose your phone.",
        "Sign out",
    ):
        assert translated(code, text) in main, text
        assert text not in main, text
    with translation.override(code):
        reasons = translation.gettext(", ").join(second_factor.reasons(person))
    assert (
        translated(code, "The laboratory requires a second factor of %(reasons)s.", reasons=reasons)
        in main
    )
    # Each step names a button in the words the button has.
    setup = translated(code, "Set up authenticator app")
    assert f">{setup}</a>" in main
    for step, label in (
        (
            "Select %(setup_label)s and enter your password again when asked. Scan the code shown "
            "with the app and enter the 6-digit code the app gives.",
            {"setup_label": setup},
        ),
        (
            "Select %(continue_label)s to go on to the page you were opening, or to the start "
            "page.",
            {"continue_label": translated(code, "Continue")},
        ),
    ):
        assert translated(code, step, **label) in main, step
    # The roles keep the names the account menu shows, marked as English.
    for role in ("Laboratory supervisor", "Technologist"):
        assert f'<bdi lang="en">{role}</bdi>' in main
    assert "&lt;bdi" not in main and "%(" not in main


def test_reasons_are_plain_words_in_english_and_joined_in_the_persons_language(make_user):
    person = make_user("held-reasons", "supervisor", "technologist")
    require(staff=True, roles=["supervisor", "technologist"])
    assert second_factor.reasons(person) == [
        "every staff account",
        "the Laboratory supervisor or Technologist role",
    ]
    with translation.override("ar"):
        staff, roles = second_factor.reasons(person)
    assert staff == translated("ar", "every staff account")
    assert "أو" in roles and " or " not in roles


def test_the_recovery_code_steps_name_the_translated_buttons(make_user, client):
    person = make_user("held-codes", "client_services")
    speaks(person, "ur")
    require(staff=True)
    codes = RecoveryCodes.activate(person)
    client.force_login(person)
    labels = {
        "two_factor_label": translated("ur", "Two-factor authentication"),
        "generate_label": translated("ur", "Generate"),
    }
    kept = (
        "Your account keeps its recovery codes. %(two_factor_label)s opens next: check how many "
        "are left there, and select %(generate_label)s for new ones if you need them."
    )
    used = (
        "Your account's recovery codes are all used. %(two_factor_label)s opens next: select "
        "%(generate_label)s there to get new ones, and keep them somewhere safe."
    )
    assert translated("ur", kept, **labels) in main_part(client.get(SETUP))[1]
    for unused in codes.get_unused_codes():
        assert codes.validate_code(unused)
    assert translated("ur", used, **labels) in main_part(client.get(SETUP))[1]


@pytest.mark.parametrize("code", CHOSEN)
def test_the_page_a_step_names_has_that_heading(make_user, client, code):
    person = make_user("held-heading", "client_services")
    speaks(person, code)
    client.force_login(person)
    _tag, main = main_part(client.get(reverse("mfa_index")))
    assert translated(code, "Two-factor authentication") in main


def test_continue_after_the_setup_is_in_the_persons_language(make_user, client):
    person = make_user("held-continue", "client_services")
    speaks(person, "bn")
    require(staff=True)
    client.force_login(person)
    client.get("/clients/", headers={"Sec-Fetch-Dest": "document"})
    RecoveryCodes.activate(person)
    Authenticator.objects.create(user=person, type=Authenticator.Type.TOTP, data={})
    _tag, main = main_part(client.get(reverse("mfa_index")))
    label = escape(translated("bn", "Continue"))
    assert f'<a class="btn btn-primary" href="{SETUP}">{label}</a>' in main
