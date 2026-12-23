"""The Single sign-on page (accounts.single_sign_on_views) in the person's language (core.language):
its panels, what it asks to confirm it is them (accounts.confirmation), its refusals and what the
provider's answer says to a person who is signed in. The sign-in page stays in English, and so do
the same confirmation fields on a page that is not translated yet."""

import re

import pytest
from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret
from django.conf import settings as project
from django.contrib.messages import get_messages
from django.test import Client as BrowserClient
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.html import escape

from accounts import confirmation
from accounts import single_sign_on as sso
from accounts.models import SingleSignOnLink, User
from core.models import SessionLimit, UserPreference

from .conftest import PASSWORD
from .test_confirm_identity import code_for
from .test_single_sign_on import (
    SUBJECT,
    at_provider,
    fresh_limits,  # noqa: F401 - used by every test here
    link_account,
    local,
    password_sign_in,
    sign_in,
    signed_in_as,
    start,
)

pytestmark = [pytest.mark.django_db, pytest.mark.confirmation]

CHOSEN = [code for code, _name in project.LANGUAGES if code != "en"]
PAGE = "account-single-sign-on"
NAME = "Example Identity"


def translated(code, text, context=None, **values):
    with translation.override(code):
        found = translation.pgettext(context, text) if context else translation.gettext(text)
    same = code == "id" and text in ("Status", "Single sign-on")  # Indonesian's own words too
    assert found != text or same, f"{text!r} has no {code} words"
    if "{provider}" in text:
        return found.format(**values)
    return found % values if values else found


def speaks(user, code):
    UserPreference.objects.create(user=user, key="language", value=code)


def minutes(code, count):
    with translation.override(code):
        return confirmation.duration_label(count * 60)


def main_part(response):
    """<main>'s tag and content: the Help panel beside it keeps the page's help in English."""
    assert response.status_code == 200, (response.status_code, response.headers.get("Location"))
    body = response.content.decode()
    start = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return start.group(0), body[start.end() : body.index("</main>")]


def says(main, code, text, context=None, **values):
    """The page words `text` in `code`, and never in English."""
    assert escape(translated(code, text, context, **values)) in main or (
        translated(code, text, context, **values) in main
    ), text
    english = text.format(**values) if "{provider}" in text else text % values if values else text
    if translated(code, text, context, **values) != english:
        assert f">{english}<" not in main and f">{escape(english)}<" not in main, text


def told(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


def linked(user, provider, **values):
    return SingleSignOnLink.objects.create(
        user=user,
        **{"issuer": provider.issuer, "subject": SUBJECT, "label": "pat.example", **values},
    )


@pytest.mark.parametrize("code", CHOSEN)
def test_linking_and_unlinking_read_in_the_persons_language(client, staff, provider, code):
    speaks(staff, code)
    password_sign_in(client, staff)
    page = client.get(reverse(PAGE))
    tag, main = main_part(page)
    assert f'lang="{code}"' in tag and page["Content-Language"] == code
    assert f"<title>{translated(code, 'Single sign-on')} · " in page.content.decode()
    for text in (
        "Your link",
        "Status",
        "Not linked",
        "Provider",
        "Link your account",
        "Your password",
        "Pages that ask you to confirm it is you still ask for your password here.",
    ):
        says(main, code, text)
    for text in (
        "Sign in through %(provider)s instead of typing your password. Linking changes nothing "
        "else about your account: your roles stay as the laboratory set them.",
        "If your account has an authenticator app, signing in through %(provider)s still asks for "
        "a code from it, as after your password.",
        "Confirm it is you, then continue to %(provider)s and sign in there as yourself. One "
        "identity at %(provider)s links to one account here.",
        "After this you continue to %(provider)s, which asks you to sign in there, and come back "
        "here with the link made.",
    ):
        says(main, code, text, provider=NAME)
    says(main, code, confirmation.HELP[True, False], window=minutes(code, 5))
    # What opens the form in the shared dialog, and the Cancel the script adds there.
    assert f'data-vr-local-form="{translated(code, "Link your account")}"' in main
    assert f'data-vr-label-cancel="{translated(code, "Cancel")}"' in main

    # Refused: nothing typed, then a wrong password.
    says(main_part(client.post(reverse(PAGE)))[1], code, "Enter your password to save this change.")
    wrong = client.post(reverse(PAGE), {"confirm_password": "not-the-password"})
    says(main_part(wrong)[1], code, "Incorrect password.")

    provider.next_subject = SUBJECT
    confirmed = client.post(reverse(PAGE), {"confirm_password": PASSWORD})
    assert confirmed.status_code == 302, confirmed.content
    _tag, main = main_part(client.get(confirmed["Location"]))
    says(main, code, "Continue to %(provider)s", provider=NAME)
    says(
        main,
        code,
        "Your identity is confirmed. Continue to %(provider)s and sign in there as yourself; you "
        "then come back here with the link made. The button works once, in this browser, for "
        "%(pending_window)s.",
        provider=NAME,
        pending_window=minutes(code, 10),
    )
    address = re.search(r'class="btn btn-primary" href="([^"]+)"', main).group(1)
    back = client.get(local(at_provider(address.replace("&amp;", "&"))))
    assert told(back) == [
        translated(
            code,
            "Your account is linked to %(identity)s at %(provider)s. You can now sign in with it.",
            identity="pat.example",
            provider=NAME,
        )
    ]

    _tag, main = main_part(client.get(reverse(PAGE)))
    says(main, code, "Linked", "single sign-on")
    says(main, code, "Linked", "single sign-on date")
    for text in ("Identity at the provider", "Last sign-in with it", "Not yet", "Unlink"):
        says(main, code, text)
    for text in (
        "After unlinking, %(provider)s no longer signs you in; sign in with your password. "
        "Sessions already open stay open until they end.",
        "Unlink your identity at %(provider)s from this account. Sessions already open stay open.",
    ):
        says(main, code, text, provider=NAME)
    # The provider's name and the identity's label are the records' own.
    assert "pat.example" in main and NAME in main
    # The date reads left to right, also in a page that does not.
    assert re.search(r'<time dir="ltr" datetime="[^"]+">\d{4}-\d\d-\d\d \d\d:\d\d</time>', main)

    link = SingleSignOnLink.objects.get(user=staff)
    ended = client.post(reverse(PAGE), {"drawn": link.pk})
    assert ended.status_code == 302
    assert told(ended) == [
        translated(
            code,
            "Your account is no longer linked: %(provider)s no longer signs you in. Sign in with "
            "your password.",
            provider=NAME,
        )
    ]
    link.refresh_from_db()
    assert link.unlinked_at is not None


@pytest.mark.parametrize("code", CHOSEN)
def test_every_message_of_a_refusal_is_translated_and_keeps_the_provider(settings, code):
    settings.OIDC_PROVIDER_NAME = NAME
    for text in (
        sso.UNAVAILABLE,
        sso.EXPIRED,
        sso.ALREADY_LINKED,
        sso.NOT_LINKED,
        sso.NOT_YOURS,
        sso.STAFF_ONLY,
        sso.SHARED,
        sso.CHANGED_MEANWHILE,
        sso.UNLINK_ENDED,
        sso.NO_LOCAL_FACTOR,
        sso.ISOLATION,
        "Your account is no longer available.",
        "You are already signed in.",
        *confirmation.ALLAUTH_REFUSALS,
        confirmation.AGAIN,
        confirmation.NO_METHOD,
        confirmation.LEGEND,
    ):
        translated(code, text)
    for text in (sso.REFUSED, sso.CANCELLED, sso.LINKED_ELSEWHERE):
        assert translated(code, text, provider=NAME).count(NAME) == 1
        with translation.override(code):
            assert sso._text(text) == translated(code, text, provider=NAME)


def test_the_english_page_is_as_before(client, staff, provider):
    password_sign_in(client, staff)
    tag, main = main_part(client.get(reverse(PAGE)))
    assert "lang=" not in tag and "lang=" not in main
    for text in (
        "Sign in through Example Identity instead of typing your password. Linking changes nothing "
        "else about your account: your roles stay as the laboratory set them.",
        "Confirm it is you, then continue to Example Identity and sign in there as yourself. One "
        "identity at Example Identity links to one account here.",
        "Saving this change asks for your password again. Once you have confirmed, you are not "
        "asked again in this browser for 5 minutes.",
    ):
        assert text in main, text
    provider.next_subject = SUBJECT
    confirmed = client.post(reverse(PAGE), {"confirm_password": PASSWORD})
    _tag, main = main_part(client.get(confirmed["Location"]))
    assert "The button works once, in this browser, for 10 minutes." in main
    assert ">Continue to Example Identity</a>" in main


def test_a_provider_without_a_name_is_worded_and_a_name_never_is(client, staff, provider, settings):
    settings.OIDC_PROVIDER_NAME = "single sign-on"  # config.settings, with none given
    speaks(staff, "fr")
    password_sign_in(client, staff)
    _tag, main = main_part(client.get(reverse(PAGE)))
    assert "Connectez-vous via votre service d’authentification unique au lieu" in main
    assert "single sign-on" not in main
    settings.OIDC_PROVIDER_NAME = "Provider"  # also a word of the page
    _tag, main = main_part(client.get(reverse(PAGE)))
    assert "Connectez-vous via Provider au lieu" in main


def test_a_provider_name_is_escaped_once(client, staff, provider, settings):
    settings.OIDC_PROVIDER_NAME = "Example <b>& Co</b>"
    speaks(staff, "es")
    password_sign_in(client, staff)
    confirmed = client.post(reverse(PAGE), {"confirm_password": PASSWORD})
    _tag, main = main_part(client.get(confirmed["Location"]))
    assert "<b>" not in main and "&amp;amp;" not in main and "&amp;lt;" not in main
    assert main.count("Continuar con Example &lt;b&gt;&amp; Co&lt;/b&gt;") >= 2


def test_a_page_drawn_before_the_link_changed_says_so_in_the_persons_language(
    client, staff, provider
):
    speaks(staff, "ar")
    password_sign_in(client, staff)
    _tag, main = main_part(client.post(reverse(PAGE), {"drawn": 999999}))
    says(main, "ar", "Nothing was changed")
    says(main, "ar", sso.UNLINK_ENDED)
    link = linked(staff, provider)
    _tag, main = main_part(client.post(reverse(PAGE), {"confirm_password": PASSWORD}))
    says(main, "ar", sso.ALREADY_LINKED)
    # The link was replaced since the page was drawn: the refusal comes from the service.
    _tag, main = main_part(
        client.post(reverse(PAGE), {"drawn": link.pk + 1, "confirm_password": PASSWORD})
    )
    says(main, "ar", sso.CHANGED_MEANWHILE)
    link.refresh_from_db()
    assert link.unlinked_at is None


def test_other_states_of_the_page_are_in_the_persons_language(client, staff, provider, settings):
    speaks(staff, "pt")
    password_sign_in(client, staff)
    link = linked(staff, provider, issuer="https://old.example.invalid")
    SingleSignOnLink.objects.filter(pk=link.pk).update(last_used_at=timezone.now())
    settings.OIDC_SECOND_FACTOR_AT_PROVIDER = True
    _tag, main = main_part(client.get(reverse(PAGE)))
    says(main, "pt", "Made with another provider")
    says(
        main,
        "pt",
        "This link was made with a provider the laboratory no longer uses, so it does not sign you "
        "in. Unlink it, then link your account again.",
    )
    says(
        main,
        "pt",
        "Signing in through %(provider)s does not ask for your authenticator app here: the "
        "laboratory has set its provider to ask for a second factor itself.",
        provider=NAME,
    )


def test_an_account_that_cannot_confirm_is_told_in_its_language(staff, provider):
    speaks(staff, "hi")
    staff.set_unusable_password()
    staff.save(update_fields=["password"])
    browser = BrowserClient()
    browser.force_login(staff)
    _tag, main = main_part(browser.get(reverse(PAGE)))
    says(main, "hi", "Ask your administrator")
    says(main, "hi", sso.NO_LOCAL_FACTOR)
    assert "<form" not in main


def test_a_shared_account_reads_why_in_the_browsers_language(staff, provider):
    User.objects.filter(pk=staff.pk).update(credentials_locked=True)
    browser = BrowserClient()
    browser.force_login(staff)
    session = browser.session
    session["vr_language"] = "id"  # a shared account keeps its choice here (core.language)
    session.save()
    _tag, main = main_part(browser.get(reverse(PAGE)))
    says(main, "id", sso.SHARED)


@pytest.mark.parametrize("code", ["hi", "bn", "ur", "fr"])
def test_the_code_of_an_authenticator_is_asked_for_in_the_persons_language(staff, provider, code):
    """Hindi, Bengali and Urdu are the languages django-allauth's own catalogues leave out."""
    speaks(staff, code)
    secret = generate_totp_secret()
    TOTP.activate(staff, secret)
    browser = BrowserClient()
    browser.force_login(staff)
    _tag, main = main_part(browser.get(reverse(PAGE)))
    says(main, code, "Authenticator or recovery code")
    says(main, code, confirmation.HELP[True, True], window=minutes(code, 5))
    _tag, main = main_part(browser.post(reverse(PAGE), {"confirm_password": PASSWORD}))
    says(
        main,
        code,
        "Enter a code from your authenticator app, or a recovery code, to save this change.",
    )
    refused = {"confirm_password": PASSWORD, "confirm_code": "000000"}
    if code_for(secret) == "000000":  # one draw in a million
        refused["confirm_code"] = "111111"
    _tag, main = main_part(browser.post(reverse(PAGE), refused))
    says(main, code, "Incorrect code.")
    says(main, code, "Enter your password again with the code.")


def test_the_providers_refusals_are_in_the_language_of_the_person_signed_in(
    client, staff, provider
):
    speaks(staff, "es")
    password_sign_in(client, staff)
    # An answer nobody here asked for.
    answer = client.get(reverse("account-sso-callback") + "?state=x&code=y")
    assert told(answer)[-1] == translated("es", sso.EXPIRED)
    # A sign-in finished after this browser signed in another way.
    other = BrowserClient()
    answered = local(at_provider(start(other)))
    pending = other.session[sso.PENDING_KEY]
    other.force_login(staff)
    session = other.session
    session[sso.PENDING_KEY] = pending
    session.save()
    linked(staff, provider)
    assert told(other.get(answered))[-1] == translated("es", "You are already signed in.")


def test_linking_an_identity_of_another_account_is_refused_in_the_persons_language(
    client, staff, make_user, provider
):
    other = make_user("quillon-other", "technologist")
    linked(other, provider)
    speaks(staff, "ur")
    password_sign_in(client, staff)
    client.post(reverse(PAGE), {"confirm_password": PASSWORD})  # confirmed for the next minutes
    back = link_account(client, staff, provider)
    assert told(back) == [translated("ur", sso.LINKED_ELSEWHERE, provider=NAME)]
    # The provider's own refusal.
    provider.error = "access_denied"
    back = link_account(client, staff, provider)
    assert told(back) == [translated("ur", sso.CANCELLED, provider=NAME)]
    assert not SingleSignOnLink.objects.filter(user=staff).exists()


def test_a_refused_sign_in_is_in_english_like_the_sign_in_page(client, staff, provider):
    """Nobody is signed in: which account it was for, and so its language, is not given away."""
    speaks(staff, "ar")
    linked(staff, provider)
    User.objects.filter(pk=staff.pk).update(is_active=False)
    refused = sign_in(client)
    assert signed_in_as(client) is None
    assert told(refused) == [sso.NOT_SIGNED_IN]
    # Also a refusal that has a translation, in a browser that chose a language and signed out.
    User.objects.filter(pk=staff.pk).update(is_active=True)
    browser = BrowserClient()
    password_sign_in(browser, staff)
    browser.post(reverse("account_logout"))
    provider.error = "access_denied"
    refused = sign_in(browser)
    assert signed_in_as(browser) is None
    assert told(refused)[-1] == sso.CANCELLED.format(provider=NAME)


def test_the_same_fields_stay_english_on_a_page_that_is_not_translated(client, make_user):
    """Security settings is in English for everyone still: a section of it in another language
    would be read out as English."""
    owner = make_user("quillon-admin", "admin")
    speaks(owner, "fr")
    client.force_login(owner)
    address = reverse("session-limits-edit", args=[SessionLimit.Audience.STAFF])
    tag, main = main_part(client.get(address))
    assert 'lang="en"' in tag
    for text in (
        confirmation.LEGEND,
        "Your password",
        confirmation.HELP[True, False] % {"window": "5 minutes"},
    ):
        assert text in main, text
    refused = client.post(address, {"confirm_password": "not-the-password"})
    assert "Incorrect password." in main_part(refused)[1]


def test_the_admin_consoles_unlink_page_stays_english(client, staff, provider):
    owner = User.objects.create_superuser("quillon-super", "super@example.invalid", PASSWORD)
    speaks(owner, "fr")
    client.force_login(owner)
    link = linked(staff, provider)
    address = reverse("admin:accounts_user_single_sign_on", args=[staff.pk])
    body = client.get(address).content.decode()
    for text in (
        confirmation.LEGEND,
        "Your password",
        confirmation.HELP[True, False] % {"window": "5 minutes"},
    ):
        assert text in body, text
    refused = client.post(
        address,
        {"reason": "Synthetic test", "drawn": link.pk + 1, "confirm_password": PASSWORD},
    ).content.decode()
    assert sso.CHANGED_MEANWHILE in refused
    link.refresh_from_db()
    assert link.unlinked_at is None
