"""The client portal's Requests pages in the person's language (core.language): the list, a
request's page and the New request form are translated, with the messages the services raise, while
records stay as entered and the staff pages for the same requests stay in English."""

import re
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import translation

from animals.models import IdentifierScheme
from submissions.forms import SCHEME_NAMES
from submissions.models import Submission
from submissions.tests.test_views import _post
from submissions.views import portal_errors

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
        r'<span class="vr-status(?: vr-status-plain)?" data-tone="\w+"[^>]*>\s*'
        r"<svg[^>]*>(?:(?!</svg>).)*</svg>\s*"
    )
    return re.search(label + re.escape(word) + "</span>", body, re.S) is not None


def assert_translated(code, body, texts):
    for text in texts:
        assert translated(code, text) in body, text
        assert f">{text}<" not in body and f'"{text}"' not in body, text


def test_the_requests_list_is_in_the_persons_language_and_the_staff_list_stays_english(
    client, submit, sender, cs
):
    record = submit()
    client.force_login(sender)
    english = client.get(reverse("portal_submissions:list")).content.decode()
    tag, body = main_part(english)
    assert "lang=" not in tag and pill(body, "Waiting for receipt")

    choose(client, "fr")
    page = client.get(reverse("portal_submissions:list")).content.decode()
    assert re.search(rf"<title>{translated('fr', 'Requests')} · ", page)
    tag, body = main_part(page)
    assert 'lang="fr"' in tag
    assert_translated(
        "fr",
        body,
        (
            "Find a request, print its requisition or check whether the laboratory has received "
            "it.",
            "New request",
            "Submitted",
            "Submitted by",
            "Any status",
            "Request number, reference, organization, site or sender",
        ),
    )
    assert pill(body, translated("fr", "Waiting for receipt", "request status"))
    # The status filter offers the portal's names.
    assert re.search(
        r'value="received"[^>]*>\s*' + translated("fr", "Received", "request status"), body
    )
    # The list's noun is the frame's.
    assert f"{translated('fr', 'requests', 'list noun')}" in body
    # Records stay as entered.
    assert record.number in body and "RX-121" in body and "Morgan Example" in body

    # The staff list of the same requests stays English inside the French frame.
    client.force_login(cs)
    choose(client, "fr")
    tag, body = main_part(client.get(reverse("submissions:list")).content.decode())
    assert 'lang="en"' in tag
    assert "Find a portal request by its number" in body and pill(body, "Waiting for receipt")


def test_a_requests_page_is_in_the_persons_language_and_the_staff_page_stays_english(
    client, submit, receive, sender, cs
):
    record = submit()
    receive(record)
    client.force_login(sender)
    choose(client, "fr")
    tag, body = main_part(
        client.get(reverse("portal_submissions:detail", args=[record.pk])).content.decode()
    )
    assert 'lang="fr"' in tag
    assert_translated(
        "fr",
        body,
        (
            "Print requisition",
            "Request details",
            "Collection date",
            "As submitted",
            "Tests and panels",
            "History",
            "Request submitted",
            "Received by the laboratory",
        ),
    )
    assert pill(body, translated("fr", "Received", "request status"))
    assert translated("fr", "Animal %(number)s") % {"number": 1} in body
    # The identifier's scheme takes the portal's name for it; the identifier stays as entered.
    scheme = translated("fr", "Client's own number", "identifier scheme")
    identifier = '<span class="vr-id vr-id-wrap">ABC-22</span>'  # keeps its order right to left
    assert f"{scheme} · {identifier}" in body and "Client&#x27;s own number" not in body
    # The record foot is the frame's.
    viewed = translated("fr", 'Viewed <time datetime="%(iso)s">%(when)s</time> by %(name)s')
    assert viewed.split("<time")[0] in body.split('class="vr-record-foot"')[1]
    assert "Hazel" in body and "RX-121" in body

    client.force_login(cs)
    choose(client, "fr")
    tag, body = main_part(
        client.get(reverse("submissions:detail", args=[record.pk])).content.decode()
    )
    assert 'lang="en"' in tag
    assert ">Request details<" in body and f"Client&#x27;s own number · {identifier}" in body
    foot = body.split('class="vr-record-foot"')[1]
    assert 'lang="fr"' in foot  # the frame's words say they are French


def test_the_new_request_form_is_in_the_persons_language_and_receipt_stays_english(
    client, submit, sender, cs
):
    client.force_login(sender)
    choose(client, "fr")
    page = client.get(reverse("portal_submissions:new"))
    tag, body = main_part(page.content.decode())
    assert 'lang="fr"' in tag
    assert_translated(
        "fr",
        body,
        (
            "Request details",
            "Reference",
            "Submitting site",
            "Animal name",
            "Identifier scheme",
            "No identifier",
            "Specimen type",
            "Containers",
            "Add animal",
            "Submit request",
        ),
    )
    assert translated("fr", "Microchip", "identifier scheme") in body
    assert translated("fr", "Animal %(number)s") % {"number": 1} in body

    record = submit()
    client.force_login(cs)
    choose(client, "fr")
    tag, body = main_part(
        client.get(reverse("submissions:receive", args=[record.pk])).content.decode()
    )
    assert 'lang="en"' in tag
    for text in ("Animal name", "Identifier scheme", "Specimen type", "Containers", "Microchip"):
        assert f">{text}<" in body, text
    assert translated("fr", "Animal name") not in body


def test_the_portal_shows_the_services_messages_in_the_persons_language(client, sender, draft, cs):
    client.force_login(sender)
    choose(client, "fr")
    new = reverse("portal_submissions:new")
    data = _post(client.get(new), draft)
    # Raised by the declaration's check (submissions.declarations) and by the animal's identifier.
    future = client.post(
        new, {**data, "collected_on": (draft.collected_on + timedelta(days=2)).isoformat()}
    )
    assert translated("fr", "This day has not come yet.") in future.content.decode()
    chip = client.post(new, {**data, "a1_scheme": "microchip", "a1_identifier": "12"})
    assert translated("fr", "A microchip number is 9 to 15 digits.") in chip.content.decode()
    assert not Submission.objects.exists()

    saved = client.post(new, data, follow=True)
    assert Submission.objects.count() == 1
    message = translated("fr", "Request submitted. You can now print the requisition.")
    assert message in saved.content.decode()


def test_every_identifier_scheme_has_a_portal_name_saying_what_staff_pages_say():
    assert list(SCHEME_NAMES) == list(IdentifierScheme)
    with translation.override("en"):
        assert [str(name) for name in SCHEME_NAMES.values()] == list(IdentifierScheme.labels)


def test_a_service_message_stays_english_on_the_staff_receipt_page(client, submit, draft, cs):
    record = submit()
    client.force_login(cs)
    choose(client, "fr")
    path = reverse("submissions:receive", args=[record.pk])
    values = {
        **_post(client.get(path), draft),
        "route": "courier",
        "purpose": "other",
        "s1_coolant": "none",
        "a1_match": "new",
        "collected_on": (draft.collected_on + timedelta(days=2)).isoformat(),
        "reason": "Checked at the desk.",
    }
    body = client.post(path, values).content.decode()
    assert "This day has not come yet." in body
    assert translated("fr", "This day has not come yet.") not in body


def test_portal_errors_translate_each_shape_and_keep_codes_and_params():
    nested = ValidationError(
        {
            "s1_requested": ValidationError(
                "Choose one to %(count)s tests or panels.", code="many", params={"count": 25}
            ),
            "collected_on": "This day has not come yet.",
        }
    )
    with translation.override("fr"):
        shown = portal_errors(nested)
        assert shown.message_dict == {
            "s1_requested": [
                translated("fr", "Choose one to %(count)s tests or panels.") % {"count": 25}
            ],
            "collected_on": [translated("fr", "This day has not come yet.")],
        }
        row = shown.error_dict["s1_requested"][0]
        assert (row.code, row.params) == ("many", {"count": 25})
        single = portal_errors(
            ValidationError(
                "Give between one and %(count)s animals.", code="rows", params={"count": 12}
            )
        )
        assert single.messages == [
            translated("fr", "Give between one and %(count)s animals.") % {"count": 12}
        ]
        assert single.error_list[0].code == "rows"
        # A message no catalogue has stays as it was raised.
        assert portal_errors(ValidationError("Unlisted words.")).messages == ["Unlisted words."]
