"""The report-ready email in the language of the account it is sent to (reports.notices.prepare):
read at each attempt, English for a Results and reports contact and for an account that has not
chosen, whatever language the person who released the report uses. All data is synthetic."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone, translation

from clients.models import PortalAccess
from core.models import UserPreference
from jobs import outbox
from reports.tests.conftest import LAB_NAME, release
from reports.tests.test_amendments import amend
from reports.tests.test_notices import contact
from reports.tests.test_portal import portal_account

SITE = "https://laboratory.example.invalid"


@pytest.fixture(autouse=True)
def local_mail(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PUBLIC_URL = SITE + "/"


@pytest.fixture
def accession(receive, rex, site):
    return receive(animals=[rex], submitter_site=site, client_reference="REF-853")


def choose(account, code):
    UserPreference.objects.create(user=account, key="language", value=code)


def test_each_address_gets_its_own_language_whatever_the_releaser_uses(
    make_user,
    clinic,
    site,
    accession,
    reviewed_order,
    releaser,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    reader = portal_account(make_user, "portal-fr", clinic, sites=[site])
    choose(reader, "fr")
    plain = portal_account(make_user, "portal-en", clinic, sites=[site])
    contact(clinic, "results-desk@example.invalid", site)
    # The first attempt runs as the release's request ends, in the releaser's language.
    choose(releaser, "ar")
    with translation.override("ar"), django_capture_on_commit_callbacks(execute=True):
        release(releaser, accession)
    sent = {message.to[0]: message for message in mailoutbox}
    assert set(sent) == {reader.email, plain.email, "results-desk@example.invalid"}
    link = SITE + reverse("portal_reports:accession", args=[accession.pk])

    french = sent[reader.email]
    assert french.subject == "Rapport prêt"
    assert french.extra_headers == {"Content-Language": "fr"}
    # The laboratory's name, the accession number, the reference and the link stay as recorded.
    assert french.body == (
        f"{LAB_NAME} a publié un rapport pour l’enregistrement {accession.number}.\n"
        "Votre référence\u00a0: REF-853\n\n"  # a no-break space before the colon
        "Connectez-vous au portail client pour lire le rapport.\n"
        f"{link}\n"
    )
    english = (
        f"{LAB_NAME} has released a report for accession {accession.number}.\n"
        "Your reference: REF-853\n\nSign in to the client portal to read the report.\n"
        f"{link}\n"
    )
    for address in (plain.email, "results-desk@example.invalid"):
        assert sent[address].subject == "Report ready"
        assert sent[address].extra_headers == {"Content-Language": "en"}
        assert sent[address].body == english


def test_the_language_is_the_one_chosen_when_the_email_is_sent(
    make_user, clinic, site, accession, reviewed_order, releaser, mailoutbox
):
    reader = portal_account(make_user, "portal-later", clinic, sites=[site])
    choose(reader, "es")
    release(releaser, accession)  # its first attempt is not made: no commit in this test
    UserPreference.objects.filter(user=reader, key="language").update(value="ur")
    assert outbox.deliver_due()["sent"] == 1
    (message,) = mailoutbox
    assert message.subject == "رپورٹ تیار"
    assert message.extra_headers == {"Content-Language": "ur"}
    assert message.body.startswith(
        f"{LAB_NAME} نے اکسیشن {accession.number} کی ایک رپورٹ جاری کی ہے۔\n"
    )


def test_a_value_that_cannot_be_chosen_sends_english(
    make_user, clinic, site, accession, reviewed_order, releaser, mailoutbox
):
    reader = portal_account(make_user, "portal-odd", clinic, sites=[site])
    choose(reader, "xx")
    release(releaser, accession)
    outbox.deliver_due()
    (message,) = mailoutbox
    assert message.subject == "Report ready"
    assert message.extra_headers == {"Content-Language": "en"}


def test_an_amended_report_is_announced_in_the_readers_language(
    reviewed_order,
    releaser,
    sup,
    accession,
    make_user,
    clinic,
    site,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    release(releaser, accession)
    reader = portal_account(make_user, "portal-es", clinic, sites=[site])
    choose(reader, "es")
    amend(sup, accession, details={"client_reference": "ZZ-corrected"})
    with django_capture_on_commit_callbacks(execute=True):
        release(releaser, accession)
    (message,) = mailoutbox
    assert message.subject == "Informe corregido"
    assert message.extra_headers == {"Content-Language": "es"}
    destination = SITE + reverse("portal_reports:accession", args=[accession.pk])
    assert message.body == (
        f"{LAB_NAME} ha corregido un informe del ingreso {accession.number}.\n"
        "Su referencia: ZZ-corrected\n\n"
        "Inicie sesión en el portal de clientes para leer el informe.\n"
        f"{destination}\n"
    )


@pytest.mark.parametrize("access_ends", [False, True])
def test_an_address_shared_with_a_contact_follows_the_account_while_it_qualifies(
    make_user, clinic, site, accession, reviewed_order, releaser, mailoutbox, access_ends
):
    reader = portal_account(make_user, "portal-shared", clinic, sites=[site])
    choose(reader, "fr")
    contact(clinic, reader.email, site)
    release(releaser, accession)
    if access_ends:  # before the attempt: only the contact's route still qualifies
        PortalAccess.objects.filter(user=reader).update(ends_at=timezone.now() - timedelta(days=1))
    assert outbox.deliver_due()["sent"] == 1
    (message,) = mailoutbox
    assert message.to == [reader.email]
    if access_ends:
        assert message.subject == "Report ready"
        assert message.extra_headers == {"Content-Language": "en"}
    else:
        assert message.subject == "Rapport prêt"
        assert message.extra_headers == {"Content-Language": "fr"}
