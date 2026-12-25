"""The staff Accessions list in the person's language (core.language): its columns, states, actions
and filters, those other apps add included, are translated, while records stay as the laboratory
entered them. An accession's own page is still in English."""

import html
import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.forms import AccessionFilter
from accessions.models import Accession, Priority, Purpose, Status, Subject
from accessions.wording import PRIORITY_NAMES, PURPOSE_NAMES, STATUS_NAMES
from clients.models import Client

from .language_fixtures import CHOSEN, in_words, left_in_english, main_part, shown
from .pool_fixtures import store

pytest_plugins = [
    "accessions.tests.language_fixtures",
    "accessions.tests.order_fixtures",
    "accessions.tests.pool_fixtures",
]

URL = reverse("accessions:list")
# Written the same in these languages; STAT is the laboratory's own mark.
SAME = {
    "STAT": set(CHOSEN),
    "Status": {"id"},
    "Final": {"es", "id", "pt"},
    "Routine": {"fr"},
    "Diagnostic": {"fr"},
    "Surveillance": {"fr"},
}


def test_every_status_purpose_and_priority_has_a_name():
    for names, choices in (
        (STATUS_NAMES, Status),
        (PURPOSE_NAMES, Purpose),
        (PRIORITY_NAMES, Priority),
    ):
        assert set(names) == set(choices)
        assert all(str(names[choice]) == choice.label for choice in choices)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    """A filter added without marking its words, by this app or another, would stay in English."""
    marked = [*PURPOSE_NAMES.values()]
    for field in AccessionFilter.base_fields.values():
        marked += [field.label, field.help_text]
        if hasattr(field, "queryset"):
            marked.append(field.empty_label)
        else:
            marked += [label for _value, label in getattr(field, "choices", ())]
    assert {"report", "billing_charges"} <= set(AccessionFilter.base_fields) and len(marked) > 40
    for word in filter(None, marked):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert own != english or code in SAME.get(english, ()), f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = make_user("list-words", "admin")  # both actions, and every filter
    address = {"per_page": 100, "received_from": "2000-01-01"}
    english = read_in("en", reader).get(URL, address)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    spanish = read_in("es", reader).get(URL, address)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Ingresos · " in spanish.content.decode()
    subjects = Subject.objects.select_related("animal", "species", "pool")
    records = {
        *Client.objects.values_list("name", flat=True),
        *Accession.objects.values_list("number", flat=True),
        *Accession.objects.values_list("client_reference", flat=True),
        *(subject.label for subject in subjects),
        *(subject.species_name for subject in subjects),
        "STAT",
        "Final",
        "Pool",
    }
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    rows = [accession.pk for accession in english.context["page_obj"]]
    assert rows and rows == [accession.pk for accession in spanish.context["page_obj"]]


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states_and_the_actions(make_user, read_in, code):
    client = read_in(code, make_user("list-states", "admin"))
    empty = shown(main_part(client.get(URL))[1])
    for text in (
        "No accessions yet",
        "Receive a submission when it arrives: it is numbered at once, with its submitter, "
        "owner and animals.",
        "Receive accession",
        "Accession numbers",
    ):
        assert in_words(code, text) != text and in_words(code, text) in empty
    unmatched = shown(main_part(client.get(URL, {"q": "nothing", "status": "final"}))[1])
    assert in_words(code, "No accessions match these filters") in unmatched
    assert in_words(code, "Final", "accession status") in unmatched  # the filter's chip
    refused = shown(
        main_part(client.get(URL, {"received_from": "2026-12-02", "received_to": "2026-12-01"}))[1]
    )
    assert (
        in_words(
            code,
            "Correct the highlighted filter above. No accessions are hidden by an invalid filter.",
        )
        in refused
    )
    assert in_words(code, "End date must be on or after the start date.") in refused


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(cs, make_user, sources, read_in):
    store(cs, sources, reference="EX 114 77")
    page = read_in("ar", make_user("list-rtl", "technologist")).get(URL, {"q": "ex 114"})
    tag, body = main_part(page)
    assert 'lang="ar"' in tag
    assert '<li>عينة مجمَّعة <span class="vr-id-text">EX 114 77</span> <bdi' in body
    assert "<td><bdi>Example Clinic</bdi></td>" in body
    # A technologist may not receive or number accessions, in any language.
    assert reverse("accessions:receive") not in body and reverse("accessions:numbering") not in body
    assert "billing_charges" not in page.context["filter_form"].fields


@pytest.mark.django_db
def test_the_accessions_own_page_is_still_in_english(make_user, seeded, read_in):
    accession = Accession.objects.filter(status=Status.RECEIVED).first()
    page = read_in("fr", make_user("list-detail", "client_services")).get(
        reverse("accessions:detail", args=[accession.pk])
    )
    tag, body = main_part(page)
    assert 'lang="en"' in tag and "Received" in shown(body) and "Reçu " not in shown(body)


@pytest.mark.django_db
def test_the_message_after_numbering_is_read_on_the_translated_list(make_user, read_in):
    client = read_in("fr", make_user("list-numbering", "admin"))
    form = client.get(reverse("accessions:numbering")).context["form"]
    page = client.post(
        reverse("accessions:numbering"),
        {
            "expected_revision": form["expected_revision"].value(),
            "number_prefix": "EX",
            "reason": "Synthetic example",
        },
        follow=True,
    )
    assert page.redirect_chain == [(URL, 302)]
    said = "Accession numbering saved. New numbers use it."
    assert in_words("fr", said) != said and in_words("fr", said) in shown(main_part(page)[1])


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", "ar", "ur"])
def test_an_active_filters_value_is_set_apart_and_escaped(make_user, read_in, code):
    """In the chips and in the phone's summary: after a right-to-left label, 2026-03-04 is
    otherwise drawn as 04-03-2026. What was typed is shown as typed."""
    typed = "<b>985 112</b> {0} %(text)s"
    client = read_in(code, make_user("list-chips", "billing"))
    _tag, body = main_part(client.get(URL, {"received_from": "2026-03-04", "q": typed}))
    chips = re.search(r'<ul class="vr-chips".*?</ul>', body, re.S).group(0)
    summary = re.search(
        r"<span data-vr-filter-state[^>]*>.*?<span data-vr-sort-state>", body
    ).group(0)
    for part in (chips, summary):
        values = re.findall(r'<span class="vr-id-text">(.*?)</span>', part)
        assert sorted(map(html.unescape, values)) == sorted(["2026-03-04", typed])
        assert "<b>" not in part
