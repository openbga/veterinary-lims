"""The emails django-allauth sends (a sign-in code, a password reset link, the confirmation of an
added address) in the language of the account they go to (accounts.adapter.ClosedSignupAdapter.
send_mail), read as they are sent, whatever language the page that asked for them was in. The
reply to an address no account has stays English. All data is synthetic."""

import re

import pytest
from allauth.account.adapter import get_adapter
from allauth.account.models import EmailAddress
from allauth.core.context import request_context
from django.conf import settings as django_settings
from django.core import mail
from django.core.cache import cache
from django.test import Client, RequestFactory
from django.urls import reverse
from django.utils import translation

from core.models import UserPreference

pytestmark = pytest.mark.django_db

CHOSEN = [code for code, _name in django_settings.LANGUAGES if code != "en"]
UNKNOWN = "nobody-here@example.invalid"


@pytest.fixture(autouse=True)
def mail_on(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.ACCOUNT_LOGIN_BY_CODE_ENABLED = True
    cache.clear()  # allauth's limits per address
    yield
    cache.clear()


def choose(account, code):
    UserPreference.objects.create(user=account, key="language", value=code)


def in_language(code, text):
    with translation.override(code):
        return translation.gettext(text)


def request_reset(email):
    assert Client().post(reverse("account_reset_password"), {"email": email}).status_code == 302
    return mail.outbox[-1]


def request_code(email):
    response = Client().post(reverse("account_request_login_code"), {"email": email})
    assert response.url == reverse("account_confirm_login_code")
    return mail.outbox[-1]


@pytest.mark.parametrize("code", CHOSEN)
def test_a_sign_in_code_is_worded_in_the_accounts_language(make_user, code):
    # Hindi, Bengali, Urdu and Portuguese are among them: django-allauth's own catalogues have no
    # such translation, so the application's catalogues carry the email's text.
    person = make_user(f"code_{code.lower()}", "technologist")
    choose(person, code)
    sent = request_code(person.email)
    assert sent.to == [person.email]
    assert sent.extra_headers["Content-Language"] == code
    subject = in_language(code, "Sign-In Code")
    assert subject != "Sign-In Code" and subject in sent.subject
    for line in (
        "Your sign-in code is listed below. Please enter it in your open browser window.",
        "This mail can be safely ignored if you did not initiate this action.",
    ):
        assert in_language(code, line) != line and in_language(code, line) in sent.body
    assert "Please enter it" not in sent.body
    # The code itself, alone on its line, is what the confirmation page takes.
    assert re.search(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$", sent.body, re.MULTILINE)


@pytest.mark.parametrize("code", CHOSEN)
def test_reset_and_confirmation_emails_are_worded_in_every_language(make_user, code):
    person = make_user(f"mail_{code.lower()}", "technologist")
    choose(person, code)
    reset = request_reset(person.email)
    browser = Client()
    browser.force_login(person)
    added = f"mail-{code.lower()}-second@example.invalid"
    browser.post(reverse("account_email"), {"action_add": "1", "email": added})
    confirmation = mail.outbox[-1]
    assert (reset.to, confirmation.to) == ([person.email], [added])
    for sent, subject, english, link in (
        (reset, "Password Reset Email", "You're receiving", "/accounts/password/reset/key/"),
        (
            confirmation,
            "Please Confirm Your Email Address",
            "You're receiving",
            "/accounts/confirm-email/",
        ),
    ):
        assert sent.extra_headers["Content-Language"] == code
        assert in_language(code, subject) != subject
        assert sent.subject == f"[testserver] {in_language(code, subject)}"
        assert english not in sent.body and "Hello from" not in sent.body
        assert link in sent.body and person.username in sent.body


def test_a_password_reset_link_is_worded_in_the_accounts_language(make_user):
    person = make_user("reset_fr", "technologist")
    choose(person, "fr")
    sent = request_reset(person.email)
    assert sent.extra_headers["Content-Language"] == "fr"
    assert sent.subject == "[testserver] Réinitialisation du mot de passe"
    assert sent.body.startswith("Bonjour de la part de testserver !\n\n")
    assert "Vous recevez cet e-mail parce que vous, ou quelqu’un d’autre" in sent.body
    assert "votre nom d’utilisateur est reset_fr." in sent.body
    assert re.search(r"^http://testserver/accounts/password/reset/key/\S+/$", sent.body, re.M)
    assert sent.body.endswith("Merci d’utiliser testserver !\ntestserver")


def test_an_account_that_has_not_chosen_gets_allauths_english(make_user):
    person = make_user("reset_en", "technologist")
    sent = request_reset(person.email)
    assert sent.extra_headers["Content-Language"] == "en"
    assert sent.subject == "[testserver] Password Reset Email"
    assert sent.body.startswith(
        "Hello from testserver!\n\nYou're receiving this email because you or someone else has "
        "requested a password reset for your user account.\nIt can be safely ignored"
    )
    assert "In case you forgot, your username is reset_en." in sent.body
    assert sent.body.endswith("Thank you for using testserver!\ntestserver")
    code = request_code(person.email)
    assert code.subject == "[testserver] Sign-In Code"
    assert "Please enter it in your open browser window." in code.body


def test_an_email_to_an_address_no_account_has_stays_english(make_user):
    sent = request_reset(UNKNOWN)
    assert sent.to == [UNKNOWN]
    assert sent.subject == "[testserver] Unknown Account"
    assert sent.extra_headers["Content-Language"] == "en"
    assert sent.body.startswith("Hello from testserver!")


def test_a_deactivated_account_gets_the_english_reply_of_an_unknown_address(make_user):
    # Its language would tell whoever reads the email that the account exists.
    person = make_user("inactive_fr", "technologist")
    choose(person, "fr")
    person.is_active = False
    person.save(update_fields=["is_active"])
    for sent in (request_reset(person.email), request_code(person.email)):
        assert sent.subject == "[testserver] Unknown Account"
        assert sent.extra_headers["Content-Language"] == "en"


def test_a_code_follows_the_account_that_verified_the_address(make_user):
    # Another account may add an address it has not verified; the code signs in the account that
    # verified it, and is worded for that account. Each of the same two accounts is the verified one
    # in turn, so an order in which the accounts happen to be found cannot pass both.
    accounts = {"fr": make_user("shared_fr", "technologist")}
    accounts["es"] = make_user("shared_es", "technologist")
    address = "shared-address@example.invalid"
    for code, person in accounts.items():
        choose(person, code)
    for code, owner in accounts.items():
        EmailAddress.objects.filter(email=address).delete()
        for person in accounts.values():
            EmailAddress.objects.create(user=person, email=address, verified=person == owner)
        browser = Client()
        browser.post(reverse("account_request_login_code"), {"email": address})
        sent = mail.outbox[-1]
        assert sent.to == [address]
        assert sent.extra_headers["Content-Language"] == code
        typed = re.search(r"^[A-Z0-9]{4}-[A-Z0-9]{4}$", sent.body, re.MULTILINE).group()
        browser.post(reverse("account_confirm_login_code"), {"code": typed})
        assert browser.session["_auth_user_id"] == str(owner.pk)


def test_an_added_address_is_confirmed_in_the_accounts_language(make_user):
    person = make_user("confirm_ar", "technologist")
    choose(person, "ar")
    browser = Client()
    browser.force_login(person)
    added = "confirm-ar-second@example.invalid"
    browser.post(reverse("account_email"), {"action_add": "1", "email": added})
    sent = mail.outbox[-1]
    assert sent.to == [added]
    assert sent.extra_headers["Content-Language"] == "ar"
    assert sent.subject == "[testserver] أكّد عنوان بريدك الإلكتروني"
    assert "تصلك هذه الرسالة لأن المستخدم confirm_ar أدخل عنوان بريدك الإلكتروني" in sent.body
    assert "/accounts/confirm-email/" in sent.body


def test_the_requesters_language_never_reaches_the_email(make_user):
    # Whoever's request sends it, and in whatever language their page is, the email is in the
    # language of the account it goes to, and English for an account that has not chosen.
    chosen = make_user("requested_fr", "technologist")
    choose(chosen, "fr")
    unchosen = make_user("requested_en", "technologist")
    request = RequestFactory().get("/")
    adapter = get_adapter()
    with request_context(request), translation.override("es"):
        for account in (chosen, unchosen):
            context = {"user": account, "password_reset_url": "https://lab.example/reset/"}
            adapter.send_mail("account/email/password_reset_key", account.email, context)
        assert translation.get_language() == "es"
    french, english = mail.outbox[-2:]
    assert french.extra_headers["Content-Language"] == "fr"
    assert "Réinitialisation du mot de passe" in french.subject
    assert english.extra_headers["Content-Language"] == "en"
    assert english.subject.endswith("Password Reset Email")
    assert "Restablecer" not in french.body + english.body


def test_a_resent_code_is_worded_in_the_accounts_language(make_user):
    person = make_user("resend_bn", "technologist")
    choose(person, "bn")
    browser = Client()
    browser.post(reverse("account_request_login_code"), {"email": person.email})
    first = mail.outbox[-1]
    browser.post(reverse("account_confirm_login_code"), {"action": "resend"})
    resent = mail.outbox[-1]
    assert resent is not first and resent.to == [person.email]
    assert resent.extra_headers["Content-Language"] == "bn"
    assert in_language("bn", "Sign-In Code") in resent.subject


def test_a_shared_demonstration_account_gets_english(make_user):
    # Its choice belongs to one browser's session (core.language), so a stored one is not used.
    shared = make_user("code_shared", "technologist", credentials_locked=True)
    choose(shared, "fr")
    sent = request_code(shared.email)
    assert sent.extra_headers["Content-Language"] == "en"
    assert sent.subject == "[testserver] Sign-In Code"


def test_an_email_to_no_account_is_english_whatever_language_is_active(make_user):
    request = RequestFactory().get("/")
    with request_context(request), translation.override("fr"):
        get_adapter().send_mail(
            "account/email/unknown_account", UNKNOWN, {"signup_url": "https://lab.example/"}
        )
    sent = mail.outbox[-1]
    assert sent.extra_headers["Content-Language"] == "en"
    assert sent.body.startswith("Hello from testserver!")


def test_allauths_notifications_go_by_their_account(make_user, settings):
    # Off in this application (ACCOUNT_EMAIL_NOTIFICATIONS is not set); if turned on, allauth
    # names the account outside the context, and the email still follows that account.
    settings.ACCOUNT_EMAIL_NOTIFICATIONS = True
    person = make_user("notified_fr", "technologist")
    choose(person, "fr")
    request = RequestFactory().get("/")
    with request_context(request), translation.override("es"):
        get_adapter(request).send_notification_mail("account/email/password_changed", person)
    sent = mail.outbox[-1]
    assert sent.to == [person.email]
    assert sent.extra_headers["Content-Language"] == "fr"
    with translation.override("fr"):
        assert translation.gettext("Password Changed") in sent.subject
