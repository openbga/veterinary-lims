"""The staff Submission requests list in the person's language (core.language): its columns,
statuses, filter and messages are translated, while records stay as submitted. A request's staff
page and Receive request are still in English."""

import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from submissions.models import Submission
from submissions.selectors import RequestFilter

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("submissions:list")
INTRO = "Find a portal request by its number and compare it with what arrived."
# Written the same in these languages.
SAME = {"Status": {"id"}, "Site": {"fr"}}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_is_worded_in_every_language(code):
    status = RequestFilter.base_fields["status"]
    for word in (status.label, *(label for _value, label in status.choices)):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert own != english or code in SAME.get(english, ()), f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_submitted(
    submit, receive, cs, read_in
):
    """Every text of the English page either changes or is a record. The rows are the same."""
    receive(submit())
    submit()
    english = read_in("en", cs).get(URL)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert INTRO in body and {"Waiting for receipt", "Received"} <= texts(body)
    spanish = read_in("es", cs).get(URL)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Solicitudes de envío · " in spanish.content.decode()
    fields = ("number", "organization", "site_name", "reference", "sender")
    records = set().union(*Submission.objects.values_list(*fields))
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    rows = [row.pk for row in english.context["page_obj"]]
    assert len(rows) == 2 and rows == [row.pk for row in spanish.context["page_obj"]]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_and_each_rows_status(submit, receive, cs, read_in, code):
    received = submit()
    receive(received)
    waiting = submit()
    page = read_in(code, cs).get(URL)
    body = main_part(page)[1]
    rows = re.findall(r"<tr>.*?</tr>", body[body.index("<tbody>") :], re.S)
    assert len(rows) == 2
    names = {
        name: own_words(code, name, "request status")
        for name in ("Waiting for receipt", "Received")
    }
    assert len(set(names.values())) == 2
    for record, name in ((waiting, "Waiting for receipt"), (received, "Received")):
        (row,) = [row for row in rows if record.number in row]
        found = texts(row)
        assert [own for own in names.values() if own in found] == [names[name]]
        assert {record.organization, record.site_name, "RX-121", "Morgan Example"} <= found
    for text in (
        "Request",
        "Submitted",
        "Status",
        "Organization",
        "Site",
        "Reference",
        "Submitted by",
    ):
        assert f'data-vr-col-label="{own_words(code, text)}"' in body, text
    assert own_words(code, INTRO) in shown(body)
    noun = own_words(code, "requests", "list noun")
    assert noun in shown(body[body.index("vr-pagination") :])


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(cs, submit, read_in, code):
    client = read_in(code, cs)
    refusal = "Correct the highlighted filter to see requests."
    for query, wanted in (
        ({}, ("No requests yet", "Requests submitted in the portal will appear here.")),
        ({"q": "nothing"}, ("No requests match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"status": "unknown"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)
    searched = "Request number, reference, organization, site or sender"
    assert f'placeholder="{own_words(code, searched)}"' in body

    # The chip names the filter and what was chosen, and the filter still narrows the rows.
    submit()
    page = client.get(URL, {"status": "waiting"})
    chips = shown(main_part(page)[1].split('class="vr-chips"')[1].split("</table>")[0])
    status, waiting = own_words(code, "Status"), "Waiting for receipt"
    assert f"{status}: {own_words(code, waiting, 'request status')}" in chips
    assert len(page.context["page_obj"]) == 1
    assert not client.get(URL, {"status": "received"}).context["page_obj"]


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(submit, cs, read_in):
    record = submit()
    tag, body = main_part(read_in("ar", cs).get(URL))
    assert 'lang="ar"' in tag
    for text in (record.organization, record.site_name, record.sender):
        assert text and f"<td><bdi>{text}</bdi></td>" in body, text
    assert '<td class="vr-id-text">RX-121</td>' in body
    assert re.search(rf'<a class="vr-row-link vr-id"[^>]*>{record.number}</a>', body)


@pytest.mark.django_db
def test_the_pages_beside_the_list_are_still_in_english(submit, cs, read_in):
    """The path back to the list is part of the English page and names it in English."""
    record = submit()
    client = read_in("fr", cs)
    for name, words in (
        ("detail", {"Submission requests", "Waiting for receipt", "Request details"}),
        ("receive", {"Submission requests", "Animal name"}),
    ):
        tag, body = main_part(client.get(reverse(f"submissions:{name}", args=[record.pk])))
        assert 'lang="en"' in tag, name
        assert words <= texts(body), name


@pytest.mark.django_db
def test_the_list_keeps_its_readers_in_every_language(make_user, sender, submit, read_in):
    submit()
    for user in (sender, make_user("bench", "technologist")):
        assert read_in("fr", user).get(URL).status_code == 403
