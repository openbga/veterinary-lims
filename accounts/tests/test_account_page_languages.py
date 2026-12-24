"""The account pages django-allauth draws for a signed-in person, in that person's language
(accounts.allauth_messages): Change password and Set password, the pages after "Forgot your
password?", Email addresses and Confirm email address, Two-factor authentication with its pages,
Confirm access and Sign out.

allauth has no Hindi, Bengali or Urdu: the pages said they were in those languages and read in
English. The pages are read here for English left in them, so a message a later allauth adds or
rewords is found too."""

import ast
import gettext as gnu_gettext
import html
import re
from pathlib import Path

import allauth
import pytest
from allauth.account.forms import default_token_generator
from allauth.account.models import EmailAddress, EmailConfirmationHMAC
from allauth.account.utils import user_pk_to_url_str
from allauth.mfa.models import Authenticator
from allauth.mfa.recovery_codes.internal.auth import RecoveryCodes
from allauth.mfa.totp.internal.auth import TOTP
from django.conf import settings as project
from django.core.cache import cache
from django.test import Client as BrowserClient
from django.urls import reverse
from django.utils import translation

from accounts import allauth_messages
from core.models import UserPreference

from .conftest import PASSWORD
from .test_confirm_identity import code_for

pytestmark = pytest.mark.django_db

CHOSEN = [code for code, _name in project.LANGUAGES if code != "en"]
# Languages in another script: a Latin word in one of their pages is English left behind.
OTHER_SCRIPT = ["hi", "bn", "ur", "ar", "zh-hans"]
SECRET = "JBSWY3DPEHPK3PXP"
COUNT = (
    "There is %(unused_count)s out of %(total_count)s recovery codes available.",
    "There are %(unused_count)s out of %(total_count)s recovery codes available.",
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


def translated(code, text, **values):
    with translation.override(code):
        found = translation.gettext(text)
    assert found != text, f"{text!r} has no {code} translation"
    return found % values if values else found


@pytest.fixture
def signed_in(make_user):
    """A browser whose person chose `code` and typed the password a moment ago."""

    def sign_in(code, username="page-person"):
        person = make_user(username, "client_services")
        UserPreference.objects.create(user=person, key="language", value=code)
        browser = BrowserClient()
        browser.force_login(person)
        confirmed = browser.post(reverse("account_reauthenticate"), {"password": PASSWORD})
        assert confirmed.status_code == 302
        return person, browser

    return sign_in


def app_and_codes(person):
    TOTP.activate(person, SECRET)
    RecoveryCodes.activate(person)


def main_part(response, code):
    """<main>'s content, on a page that says it is in this language."""
    assert response.status_code == 200, (response.status_code, response.headers.get("Location"))
    assert response["Content-Language"] == code
    body = response.content.decode()
    start = re.search(r'<main [^>]*id="main"[^>]*>', body)
    assert 'lang="en"' not in start.group(0)
    main = body[start.end() : body.index("</main>")]
    # The line at the foot of every page: the product, its licence and its source.
    return main.split('<footer class="vr-app-foot', 1)[0]


def english_left(main, *kept):
    """The Latin words a person reads or hears in this part of the page, without `kept` (names,
    addresses and codes) and without what the page itself marks as English."""
    main = re.sub(r"<(script|style)\b.*?</\1>", " ", main, flags=re.S)
    main = re.sub(r'<(\w+)\b[^>]*\blang="en"[^>]*>.*?</\1>', " ", main, flags=re.S)
    spoken = re.findall(r'\b(?:placeholder|title|aria-label|alt)="([^"]*)"', main)
    text = html.unescape(" ".join([re.sub(r"<[^>]+>", " ", main), *spoken]))
    for word in sorted(kept, key=len, reverse=True):
        text = text.replace(word, " ")
    return re.findall(r"[A-Za-z]{2,}", text)


def notices(response):
    return [str(message) for message in response.context["messages"]]


# --- The messages marked --------------------------------------------------------------------------


def marked_messages():
    calls = ast.walk(ast.parse(Path(allauth_messages.__file__).read_text()))
    return [
        argument.value
        for call in calls
        if isinstance(call, ast.Call)
        for argument in call.args[: 2 if call.func.id == "ngettext_lazy" else 1]
    ]


def test_every_message_marked_is_one_allauth_has():
    """A message allauth rewords would keep its translation here and lose it on the page."""
    keys = {"Enter a valid email address."}  # Django's
    compiled = Path(allauth.__file__).parent / "locale/es/LC_MESSAGES/django.mo"
    with compiled.open("rb") as file:
        keys |= gnu_gettext.GNUTranslations(file)._catalog.keys()
    known = {key[0] if isinstance(key, tuple) else key for key in keys}
    marked = marked_messages()
    assert len(marked) > 70 and len(marked) == len(set(marked))
    assert [text for text in marked if text not in known and text != COUNT[1]] == []


# --- The pages ------------------------------------------------------------------------------------


@pytest.mark.parametrize("code", OTHER_SCRIPT)
def test_no_account_page_keeps_english(signed_in, code):
    person, browser = signed_in(code)
    address = person.email
    EmailAddress.objects.create(user=person, email=address, primary=True, verified=True)
    second = EmailAddress.objects.create(user=person, email="second@example.invalid")
    kept = (person.username, address, second.email)

    def left(name, *more):
        return english_left(main_part(browser.get(reverse(name)), code), *kept, *more)

    # The password rule names a run of keyboard keys as it is typed.
    assert left("account_change_password", "qwertyuiop") == []
    for name in ("account_email", "account_logout", "mfa_index"):
        assert left(name) == [], name
    setup = browser.get(reverse("mfa_activate_totp"))
    secret = setup.context["form"].secret
    # "QR" is written so in every language.
    assert english_left(main_part(setup, code), secret, "QR") == []

    app_and_codes(person)
    codes = Authenticator.objects.get(user=person, type=Authenticator.Type.RECOVERY_CODES).wrap()
    for name in ("mfa_index", "mfa_deactivate_totp", "mfa_generate_recovery_codes"):
        assert left(name) == [], name
    assert left("mfa_view_recovery_codes", *codes.get_unused_codes()) == []

    # An entrance page: the product's name stands over the panel.
    kept += ("OpenBGA", "Veterinary", "LIMS")
    link = reverse("account_confirm_email", args=[EmailConfirmationHMAC(second).key])
    assert english_left(main_part(browser.get(link), code), *kept) == []
    expired = reverse("account_confirm_email", args=["no-such-key"])
    assert english_left(main_part(browser.get(expired), code), *kept) == []


@pytest.mark.parametrize("code", OTHER_SCRIPT)
def test_confirm_access_keeps_no_english(signed_in, code):
    """Asked before a change to the sign-in factors: with the password, or with a code."""
    person, browser = signed_in(code)
    app_and_codes(person)
    # The laboratory's name and the product's stay as they are at the foot of the page.
    for name in ("account_reauthenticate", "mfa_reauthenticate"):
        main = main_part(browser.get(reverse(name)), code)
        panel = main[main.index("<h1") : main.index('<p class="vr-entrance-foot"')]
        assert translated(code, "Confirm Access") in panel
        assert english_left(panel) == [], name


@pytest.mark.parametrize("code", OTHER_SCRIPT)
def test_set_password_and_an_account_without_an_address_keep_no_english(signed_in, code):
    person, browser = signed_in(code)
    EmailAddress.objects.filter(user=person).delete()
    type(person).objects.filter(pk=person.pk).update(email="")
    main = main_part(browser.get(reverse("account_email")), code)
    assert translated(code, "Warning:") in main and english_left(main) == []

    person.refresh_from_db()
    person.set_unusable_password()
    person.save(update_fields=["password"])
    browser.force_login(person)
    main = main_part(browser.get(reverse("account_set_password")), code)
    for text in ("Set Password", "Password", "Password (again)"):
        assert translated(code, text) in main
    assert english_left(main, "qwertyuiop") == []


def reset_link(person):
    """The link the password reset email carries."""
    key = default_token_generator.make_token(person)
    return reverse("account_reset_password_from_key", args=[user_pk_to_url_str(person), key])


@pytest.mark.parametrize("code", OTHER_SCRIPT)
def test_the_password_reset_pages_keep_no_english(signed_in, settings, code):
    """A signed-in person who follows "Forgot your password?" on Change password, to the form the
    emailed link opens."""
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    person, browser = signed_in(code)
    # An entrance page: the product's name stands over the panel.
    kept = (person.username, person.email, "OpenBGA", "Veterinary", "LIMS")
    ask = reverse("account_reset_password")
    with translation.override(code):
        already = translation.gettext("You are already logged in as %(user_display)s.")

    asked = main_part(browser.get(ask), code)
    assert already % {"user_display": person.username} in asked
    assert english_left(asked, *kept) == []
    mistyped = main_part(browser.post(ask, {"email": "no-address"}), code)
    assert translated(code, "Enter a valid email address.") in mistyped
    assert english_left(mistyped, "no-address", *kept) == []
    sent = main_part(browser.post(ask, {"email": person.email}, follow=True), code)
    assert already % {"user_display": person.username} in sent
    assert english_left(sent, *kept) == []

    refused = browser.get(reverse("account_reset_password_from_key", args=["1", "used-link"]))
    refused = main_part(refused, code)
    assert f'href="{ask}"' in refused
    assert english_left(refused, *kept) == []
    chosen = main_part(browser.get(reset_link(person), follow=True), code)
    # The password rule names a run of keyboard keys as it is typed.
    assert english_left(chosen, "qwertyuiop", *kept) == []
    done = main_part(browser.get(reverse("account_reset_password_from_key_done")), code)
    assert english_left(done, *kept) == []

    settings.EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
    for name in ("account_reset_password", "account_reset_password_done"):
        assert english_left(main_part(browser.get(reverse(name)), code), *kept) == [], name


@pytest.mark.parametrize("own", [True, False], ids=["own link", "another account's link"])
def test_each_notice_of_a_reset_is_in_the_language_of_its_page(signed_in, make_user, own):
    """Another account's link signs the person out and shows its form at once, still in their
    language. Saving the password signs the browser out, so the page that follows is in English."""
    person, browser = signed_in("ur")
    account = person if own else make_user("page-other", "client_services")
    form = browser.get(reset_link(account), follow=True)
    assert form["Content-Language"] == "ur"
    assert notices(form) == ([] if own else [translated("ur", "You have signed out.")])
    new = "copper lantern orchard seventeen"
    fields = {"password1": new, "password2": new}
    saved = browser.post(form.request["PATH_INFO"], fields, follow=True)
    assert saved.request["PATH_INFO"] == reverse("account_reset_password_from_key_done")
    assert saved["Content-Language"] == "en" and not saved.context["user"].is_authenticated
    assert notices(saved) == ["Password successfully changed."]
    account.refresh_from_db()
    assert account.check_password(new)


@pytest.mark.parametrize("code", CHOSEN)
def test_each_heading_is_in_every_language(signed_in, code):
    person, browser = signed_in(code)
    app_and_codes(person)
    for name, heading in (
        ("account_change_password", "Change Password"),
        ("account_reset_password_done", "Password Reset"),
        ("account_email", "Email Addresses"),
        ("account_logout", "Sign Out"),
        ("mfa_index", "Two-Factor Authentication"),
        ("mfa_view_recovery_codes", "Recovery Codes"),
        ("mfa_deactivate_totp", "Deactivate Authenticator App"),
        ("account_reauthenticate", "Confirm Access"),
    ):
        main = main_part(browser.get(reverse(name)), code)
        shown = html.unescape(re.search(r"<h1[^>]*>(.*?)</h1>", main, re.S).group(1)).strip()
        assert shown == translated(code, heading), name


def test_the_english_pages_are_as_they_were(signed_in):
    person, browser = signed_in("en")
    main = main_part(browser.get(reverse("mfa_index")), "en")
    assert "An authenticator app is not active." in main and "lang=" not in main
    app_and_codes(person)
    main = main_part(browser.get(reverse("mfa_index")), "en")
    assert "There are 10 out of 10 recovery codes available." in main


# --- What the pages answer ------------------------------------------------------------------------


# allauth writes these messages once the change is committed.
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("code", ["hi", "bn", "ur"])
def test_what_the_two_factor_pages_answer_is_translated(signed_in, code):
    _person, browser = signed_in(code)
    activate = reverse("mfa_activate_totp")
    secret = browser.get(activate).context["form"].secret
    refused = browser.post(activate, {"code": "000"})
    assert translated(code, "Incorrect code.") in main_part(refused, code)

    added = browser.post(activate, {"code": code_for(secret)}, follow=True)
    assert translated(code, "Authenticator app activated.") in notices(added)

    generated = browser.post(reverse("mfa_generate_recovery_codes"), follow=True)
    told = translated(code, "A new set of recovery codes has been generated.")
    assert told in [notice.strip() for notice in notices(generated)]

    removed = browser.post(reverse("mfa_deactivate_totp"), follow=True)
    assert translated(code, "Authenticator app deactivated.") in notices(removed)


@pytest.mark.parametrize("code", ["hi", "bn", "ur"])
def test_what_the_email_and_password_pages_answer_is_translated(signed_in, code):
    person, browser = signed_in(code)
    first = person.email
    EmailAddress.objects.create(user=person, email=first, primary=True, verified=True)
    page = reverse("account_email")

    def act(action, email):
        return browser.post(page, {action: "", "email": email}, follow=True)

    again = act("action_add", first)
    mistyped = main_part(act("action_add", "no-address"), code)
    assert translated(code, "Enter a valid email address.") in mistyped
    known = translated(code, "This email address is already associated with this account.")
    assert known in main_part(again, code)
    second = "second@example.invalid"
    sent = translated(code, "Confirmation email sent to %(email)s.", email=second)
    assert sent in notices(act("action_add", second))
    unverified = translated(code, "Your primary email address must be verified.")
    assert unverified in notices(act("action_primary", second))
    kept = translated(
        code, "You cannot remove your primary email address (%(email)s).", email=first
    )
    assert kept in notices(act("action_remove", first))
    gone = translated(code, "Removed email address %(email)s.", email=second)
    assert gone in notices(act("action_remove", second))

    change = reverse("account_change_password")
    new = "copper lantern orchard seventeen"
    wrong = browser.post(change, {"oldpassword": "x", "password1": new, "password2": new + "x"})
    main = main_part(wrong, code)
    assert translated(code, "Please type your current password.") in main
    assert translated(code, "You must type the same password each time.") in main
    fields = {"oldpassword": PASSWORD, "password1": new, "password2": new}
    saved = browser.post(change, fields, follow=True)
    assert translated(code, "Password successfully changed.") in notices(saved)


# --- Wording corrected ----------------------------------------------------------------------------


@pytest.mark.parametrize("code", CHOSEN)
def test_the_count_of_codes_left_names_both_numbers(code):
    """allauth's Arabic shows "6(unused_count)s" for none and for one."""
    with translation.override(code):
        for count in (0, 1, 2, 5, 10):
            shown = translation.ngettext(*COUNT, count) % {"unused_count": count, "total_count": 99}
            assert sorted(map(int, re.findall(r"\d+", shown))) == sorted([count, 99]), shown


def test_the_primary_address_is_not_the_primary_navigation():
    """One English word for two things: Chinese called a person's main address "main menu"."""
    with translation.override("zh-hans"):
        assert translation.gettext("Primary") == "首选"
        assert translation.pgettext("navigation", "Primary") == "主导航"


@pytest.mark.parametrize("code", CHOSEN)
def test_a_page_has_the_name_its_menu_item_gives_it(code):
    """allauth's Portuguese pages said "palavra-passe" beside the menu's "senha"."""
    with translation.override(code):
        for page, item in (
            ("Two-Factor Authentication", "Two-factor authentication"),
            ("Change Password", "Change password"),
            ("Password Reset", "Reset password"),
            ("Email Addresses", "Email addresses"),
            ("Sign Out", "Sign out"),
        ):
            assert translation.gettext(page) == translation.gettext(item)
        # Set password's two fields use one word (they had two in Portuguese, Hindi and Urdu).
        again = translation.gettext("Password (again)")
        assert again.startswith(translation.gettext("Password"))
