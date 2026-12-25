"""The client portal's Reports pages in the person's language (core.language): the list, one
accession and their shared list parts are translated, while records stay as the laboratory entered
them."""

import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.models import Status
from accessions.wording import STATUS_NAMES
from core.templatetags.interface_language import in_order
from reports.tests.conftest import release
from reports.tests.test_portal import portal_account

pytestmark = pytest.mark.django_db


def translated(code, text, context=None):
    with translation.override(code):
        return translation.pgettext(context, text) if context else translation.gettext(text)


def choose(client, code):
    assert client.post(reverse("account-language"), {"language": code}).status_code == 302


def main_part(body):
    """<main> alone: the Help panel beside it keeps the page's help in English."""
    start = re.search(r'<main [^>]*id="main"[^>]*>', body)
    return start.group(0), body[start.start() : body.index("</main>")]


def pill(body, word):
    """Whether a status label reads `word` (includes/status.html), not merely the word anywhere."""
    label = (
        r'<span class="vr-status vr-status-plain" data-tone="\w+"[^>]*>\s*'
        r"<svg[^>]*>(?:(?!</svg>).)*</svg>\s*"
    )
    return re.search(label + re.escape(word) + "</span>", body, re.S) is not None


def test_the_reports_list_is_in_the_persons_language_with_records_as_entered(
    client, make_user, clinic, accession, reviewed_order, releaser
):
    release(releaser, accession)
    account = portal_account(make_user, "p-words", clinic, whole=True)
    client.force_login(account)
    english = client.get(reverse("portal_reports:accessions")).content.decode()
    tag, _ = main_part(english)
    assert "lang=" not in tag and "Showing <strong>1–1</strong>" in english

    choose(client, "fr")
    page = client.get(reverse("portal_reports:accessions"))
    assert re.search(r"<title>Rapports · ", page.content.decode())
    tag, body = main_part(page.content.decode())
    assert 'lang="fr"' in tag
    for text in (
        "Your organization’s submissions and any reports the laboratory shared with you.",
        "Client reference",
        "Animals and groups",
        "Filter and sort",
        "Apply",
        "Rows per page",
        "Any status",
        "All submissions",
        "Number, client reference, animal or group",
    ):
        assert translated("fr", text) in body, text
        assert f">{text}<" not in body and f'"{text}"' not in body, text
    # The row's status is the portal's name for it, in French.
    accession.refresh_from_db()
    assert pill(body, translated("fr", accession.get_status_display(), "accession status"))
    # The list's noun is the frame's: the footer reads in French throughout.
    assert "sur <strong>1</strong> enregistrements" in body
    # The column names the script shows in Columns and the phone's sort summary are French.
    assert f'data-vr-col-label="{translated("fr", "Animals and groups")}"' in body
    sorted_by = translated("fr", "Sorted by %(column)s") % {"column": "{column}"}
    assert f'data-vr-label-sorted-by="{sorted_by}"' in body
    # Records stay as entered.
    assert accession.number in body


def test_the_reports_filters_and_their_chips_are_translated(
    client, make_user, clinic, accession, reviewed_order, releaser
):
    release(releaser, accession)
    account = portal_account(make_user, "p-chips", clinic, whole=True)
    client.force_login(account)
    choose(client, "es")
    body = client.get(
        reverse("portal_reports:accessions"), {"status": "preliminary", "show": "new"}
    ).content.decode()
    _, main = main_part(body)
    status, show = translated("es", "Status"), translated("es", "Show")
    preliminary = translated("es", "Preliminary", "accession status")
    assert f'{status}:</span> <span class="vr-id-text">{preliminary}</span>' in main
    new = translated("es", "New reports")
    assert f'{show}:</span> <span class="vr-id-text">{new}</span>' in main
    assert (
        translated("es", "Remove filter %(label)s: %(value)s")
        % {
            "label": status,
            "value": preliminary,
        }
        in main
    )
    assert translated("es", "Clear all") in main

    nothing = client.get(reverse("portal_reports:accessions"), {"q": "no-such-animal"})
    assert translated("es", "No accessions match these filters") in nothing.content.decode()


def test_one_accession_is_in_the_persons_language(
    client, make_user, clinic, accession, reviewed_order, releaser
):
    type(accession).objects.filter(pk=accession.pk).update(client_reference="2026 114 77")
    version = release(releaser, accession).version
    account = portal_account(make_user, "p-one", clinic, whole=True)
    client.force_login(account)
    choose(client, "ar")
    tag, body = main_part(
        client.get(reverse("portal_reports:accession", args=[accession.pk])).content.decode()
    )
    assert 'lang="ar"' in tag
    for text in ("Submission", "Accession number", "Report versions", "Animals and groups"):
        assert translated("ar", text) in body, text
    accession.refresh_from_db()
    kind = version.get_kind_display()
    assert f"<td>{translated('ar', kind, 'report kind')}</td>" in body
    assert pill(body, translated("ar", "Current", "report version"))
    assert pill(body, translated("ar", accession.get_status_display(), "accession status"))
    opened = translated("ar", 'Open report <span class="vr-id">%(code)s</span>')
    assert opened % {"code": version.code} in body
    crumbs = re.search(
        r'<nav aria-label="([^"]+)">\s*<ol class="breadcrumb">(.*?)</ol>', body, re.S
    )
    assert crumbs.group(1) == translated("ar", "Breadcrumb")
    assert f">{translated('ar', 'Reports')}</a>" in crumbs.group(2)
    assert accession.number in body
    # The client's reference follows an Arabic label: set apart, its groups keep their order.
    reference = in_order("2026 114 77")
    labelled = translated("ar", "Client reference %(reference)s") % {"reference": reference}
    assert f"<li>{labelled}</li>" in body


def test_every_accession_status_has_a_portal_name():
    assert set(STATUS_NAMES) == set(Status)
    assert all(str(STATUS_NAMES[status]) == status.label for status in Status)
