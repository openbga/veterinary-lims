"""Security notices in the language of the account they are about (accounts.security_notices):
read at sending, English for an account that has not chosen, whatever language the person who
made the change uses. The sign-in page's labels stay in English, like that page. All data is
synthetic."""

from datetime import UTC, datetime

import pytest
from allauth.mfa.models import Authenticator
from django.conf import settings as django_settings
from django.core import mail
from django.db import transaction
from django.test import Client as HttpClient
from django.urls import reverse
from django.utils import translation

from accounts import compromised, security_notices
from core.models import LabContact, UserPreference
from jobs import outbox

# email_on: its autouse fixture (email on, the laboratory's name and address), used here too.
from .test_security_notices import LAB, SITE, email_on, enrol, only_mail  # noqa: F401

pytestmark = pytest.mark.django_db

CHOSEN = [code for code, _name in django_settings.LANGUAGES if code != "en"]
WHEN = "2026-11-24 14:05 UTC"
AT = datetime(2026, 11, 24, 14, 5, tzinfo=UTC).isoformat()


@pytest.fixture
def person(make_user):
    return make_user("notice_person", "technologist")


@pytest.fixture
def committed(django_capture_on_commit_callbacks):
    """Run what a change registers for after its commit, as a real commit would."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


def choose(account, code):
    UserPreference.objects.create(user=account, key="language", value=code)


def recorded(user, events, *, by="self", types=()):
    with transaction.atomic():  # committed; its first attempt is not made
        notice = security_notices.record(user, list(events), by=by, types=types)
    notice.data["at"] = AT
    notice.save(update_fields=["data"])
    return notice


@pytest.mark.parametrize(
    "types, by, line",
    [
        (
            ["recovery_codes", "totp"],
            "administrator",
            "An administrator removed the authenticator app and its recovery codes from your "
            "account {username} on {when}.",
        ),
        (
            ["recovery_codes", "totp"],
            "self",
            "The authenticator app and its recovery codes were removed from your account "
            "{username} on {when}.",
        ),
        (
            ["totp"],
            "administrator",
            "An administrator removed the authenticator app from your account {username} on "
            "{when}.",
        ),
        (
            ["totp"],
            "self",
            "The authenticator app was removed from your account {username} on {when}.",
        ),
        (
            ["recovery_codes"],
            "administrator",
            "An administrator removed the recovery codes from your account {username} on {when}.",
        ),
        (
            ["recovery_codes"],
            "self",
            "The recovery codes were removed from your account {username} on {when}.",
        ),
        (
            [],
            "administrator",
            "An administrator removed a sign-in factor from your account {username} on {when}.",
        ),
        ([], "self", "A sign-in factor was removed from your account {username} on {when}."),
    ],
)
def test_every_removal_keeps_its_english_sentence(person, types, by, line):
    recorded(person, ["authenticator_removed"], by=by, types=types)
    assert outbox.deliver_due()["sent"] == 1
    sent = only_mail()
    assert sent.extra_headers == {"Content-Language": "en"}
    assert sent.body.startswith(line.format(username=person.username, when=WHEN) + "\n\n")


def test_the_notice_is_in_the_account_holders_language(person):
    choose(person, "fr")
    LabContact.objects.create(
        kind=LabContact.Kind.SECURITY, name="Information Security Office", phone="555-0100"
    )
    recorded(person, ["authenticator_added", "recovery_codes_replaced"], types=["totp"])
    assert outbox.deliver_due()["sent"] == 1
    sent = only_mail()
    assert sent.to == [person.email]
    assert sent.extra_headers == {"Content-Language": "fr"}
    # The laboratory's name and address, the username, the time and the contact stay as recorded.
    assert sent.subject == f"{LAB}: une application d’authentification a été ajoutée à votre compte"
    assert sent.body == (
        f"Une application d’authentification a été ajoutée à votre compte {person.username} le "
        f"{WHEN}.\n\n"
        "De nouveaux codes de récupération ont été émis avec elle.\n\n"
        "Si vous n’avez pas fait ou attendu ce changement, contactez sans attendre le contact "
        "sécurité du laboratoire, Information Security Office (555-0100).\n\n"
        f"{LAB}\n{SITE}\n\n"
        "Cet avis concerne la façon dont votre compte se connecte. Il est donc envoyé quel que "
        "soit votre choix pour les autres avis par e-mail.\n"
    )


def test_the_sign_in_pages_labels_stay_in_english(make_user, person, settings):
    settings.ACCOUNT_LOGIN_BY_CODE_ENABLED = True
    owner = make_user("notice_owner", is_staff=True, is_superuser=True)
    choose(person, "es")
    with transaction.atomic():
        compromised.mark_compromised(
            actor=owner,
            account_id=person.pk,
            reason="Leaked",
            drawn=compromised.drawn_password(person),
        )
    assert outbox.deliver_due()["sent"] == 1
    sent = only_mail()
    assert sent.subject == f"{LAB}: su contraseña se marcó como comprometida"
    assert (
        'Su contraseña ya no le permite iniciar sesión. Elija una nueva con "Forgot your '
        'password?" en la página de inicio de sesión, o elija "Email me a sign-in code" y luego '
        "una nueva contraseña."
    ) in sent.body
    assert "el administrador de su laboratorio" in sent.body  # no security contact recorded


def test_an_administrators_own_language_does_not_reach_the_notice(make_user, person, committed):
    owner = make_user("notice_owner", is_staff=True, is_superuser=True)
    choose(owner, "fr")
    choose(make_user("notice_other", "technologist"), "ar")
    enrol(person)
    factor = Authenticator.objects.get(user=person, type="totp")
    browser = HttpClient()
    browser.force_login(owner)
    with committed():  # the first attempt is made as the owner's French request ends
        response = browser.post(
            reverse("admin:mfa_authenticator_delete", args=[factor.pk]), {"post": "yes"}
        )
    assert response.status_code == 302 and response["Content-Language"] == "fr"
    sent = only_mail()
    assert sent.extra_headers == {"Content-Language": "en"}
    assert sent.subject == f"{LAB}: an authenticator app was removed from your account"
    assert sent.body.startswith("An administrator removed the authenticator app from your account")


EVENTS = [
    (["password_marked_compromised"], "administrator", []),
    (["authenticator_removed"], "administrator", ["recovery_codes", "totp"]),
    (["authenticator_removed"], "self", ["totp"]),
    (["authenticator_removed"], "self", ["recovery_codes"]),
    (["authenticator_removed"], "self", []),
    (["authenticator_added", "recovery_codes_replaced"], "self", ["totp"]),
    (["recovery_codes_replaced"], "self", []),
]


@pytest.mark.parametrize("code", CHOSEN)
@pytest.mark.parametrize("reach", ["", "security@example.invalid", None])
def test_every_notice_is_worded_in_every_language(person, code, reach):
    """Each sentence a notice can hold has a translation, keeping the username and the time: with
    no security contact recorded (None), and with one recorded with or without a way to reach it."""
    if reach is not None:
        LabContact.objects.create(
            kind=LabContact.Kind.SECURITY,
            name="Information Security Office",
            email=reach,
            phone="555-0100" if reach else "",
        )
    for events, by, types in EVENTS:
        notice = recorded(person, events, by=by, types=types)
        with translation.override("en"):
            english = security_notices.word(person, notice, notice.events)
        with translation.override(code):
            subject, body = security_notices.word(person, notice, notice.events)
        assert subject != english[0] and subject.startswith(f"{LAB}: ")
        paragraphs, english_paragraphs = body.split("\n\n"), english[1].split("\n\n")
        assert len(paragraphs) == len(english_paragraphs)
        footer = f"{LAB}\n{SITE}"
        for ours, theirs in zip(paragraphs, english_paragraphs, strict=True):
            assert ours == footer if theirs == footer else ours != theirs, (code, events, ours)
        assert person.username in paragraphs[0] and WHEN in paragraphs[0]
        if reach is not None:
            assert "Information Security Office" in body
            if reach:
                assert f"{reach}, 555-0100" in body
        notice.delete()
    assert mail.outbox == []
