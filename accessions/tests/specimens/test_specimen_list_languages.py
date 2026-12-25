"""The staff Specimens list in the person's language (core.language): its columns, states and
filters, the one reports adds included, are translated, while records stay as the laboratory
entered them. A specimen's own page is still in English."""

import html

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.models import Specimen
from accessions.specimen_list import SpecimenFilter
from accessions.specimen_models import Decision, RejectionReason
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.pool_fixtures import store
from accessions.wording import DECISION_NAMES

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

URL = reverse("accessions:specimen-list")
SAME = {"No": {"es"}}  # written the same in these languages


@pytest.fixture
def unconsulted(add):
    return add(decision="deviation", deviation="Haemolysed.", report_statement="May read high.")


def test_every_decision_has_a_name():
    assert set(DECISION_NAMES) == set(Decision)
    assert all(str(DECISION_NAMES[choice]) == choice.label for choice in Decision)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    """A filter added without marking its words, by this app or another, would stay in English."""
    marked = []
    for field in SpecimenFilter.base_fields.values():
        marked += [field.label, field.help_text]
        if hasattr(field, "queryset"):
            marked.append(field.empty_label)
        else:
            marked += [label for _value, label in getattr(field, "choices", ())]
    assert "final_report" in SpecimenFilter.base_fields and len(marked) > 30
    for word in filter(None, marked):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert own != english or code in SAME.get(english, ()), f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = make_user("list-words", "admin")
    address = {"per_page": 100, "received_from": "2000-01-01"}
    english = read_in("en", reader).get(URL, address)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    spanish = read_in("es", reader).get(URL, address)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Muestras · " in spanish.content.decode()
    specimens = Specimen.objects.select_related(
        "accession", "specimen_type", "subject__animal", "subject__pool"
    )
    records = {
        *RejectionReason.objects.values_list("label", flat=True),
        *(specimen.code for specimen in specimens),
        *(specimen.accession.number for specimen in specimens),
        *(specimen.specimen_type.name for specimen in specimens),
        *(specimen.subject.number for specimen in specimens),
        *(specimen.subject.name for specimen in specimens),
        "No",
    }
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    rows = [specimen.pk for specimen in english.context["page_obj"]]
    assert rows and rows == [specimen.pk for specimen in spanish.context["page_obj"]]


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(make_user, read_in, code):
    client = read_in(code, make_user("list-states", "technologist"))
    empty = shown(main_part(client.get(URL))[1])
    for text in (
        "No specimens yet",
        "Specimens are recorded on an accession's page when it is received.",
    ):
        assert in_words(code, text) != text and in_words(code, text) in empty
    unmatched = shown(main_part(client.get(URL, {"q": "nothing", "decision": "rejected"}))[1])
    assert in_words(code, "No specimens match these filters") in unmatched
    assert in_words(code, "Rejected", "specimen decision") in unmatched  # the filter's chip
    refused = shown(
        main_part(client.get(URL, {"decided_from": "2026-12-02", "decided_to": "2026-12-01"}))[1]
    )
    assert (
        in_words(
            code,
            "Correct the highlighted filter above. No specimens are hidden by an invalid filter.",
        )
        in refused
    )
    assert in_words(code, "End date must be on or after the start date.") in refused


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_each_decision_and_its_notes_are_worded(make_user, read_in, add, leaked, unconsulted, code):
    add()
    add(decision="accepted")
    add(decision="rejected", rejection_reason=leaked.pk, rejection_note="Arrived empty.")
    page = read_in(code, make_user("list-decisions", "pathologist")).get(URL)
    _tag, body = main_part(page)
    table = texts(body[body.index("<tbody>") : body.index("</tbody>")])
    for decision in Decision:
        name = in_words(code, decision.label, "specimen decision")
        assert (name == decision.label) is (code == "en") and name in table, decision
    assert in_words(code, "Client not consulted") in table
    assert "<td><bdi>Container leaked in transit</bdi></td>" in body  # the laboratory's own words


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(cs, make_user, sources, read_in):
    pool = store(cs, sources, reference="EX 114 77")
    client = read_in("ar", make_user("list-rtl", "technologist"))
    tag, body = main_part(client.get(URL, {"q": "ex 114"}))
    assert 'lang="ar"' in tag and pool.code in body
    assert '<td>عينة مجمَّعة <span class="vr-id vr-id-wrap">EX 114 77</span></td>' in body
    _tag, body = main_part(client.get(URL, {"q": sources[0].code}))
    animal = sources[0].subject.animal
    assert f"{animal.number}</span> <bdi>{html.escape(animal.name)}</bdi></td>" in body
    assert "<td><bdi>Serum</bdi></td>" in body


@pytest.mark.django_db
def test_the_demonstration_mark_is_worded(make_user, read_in, add):
    """English shows the identifier as the specimen's own page does (display_code)."""
    specimen = add(is_demonstration=True)
    reader = make_user("list-demo", "client_services")
    _tag, body = main_part(read_in("en", reader).get(URL))
    assert f">{specimen.display_code}</a>" in body
    _tag, body = main_part(read_in("fr", reader).get(URL))
    assert f">{specimen.code} (démonstration)</a>" in body
    assert "(demonstration)" not in body
    _tag, body = main_part(read_in("ar", reader).get(URL))
    marked = f'<span class="vr-id-text">{specimen.code}</span> (تجريبية)'
    assert f'<span dir="rtl">{marked}</span></a>' in body


@pytest.mark.django_db
def test_the_specimens_own_page_is_still_in_english(make_user, read_in, unconsulted):
    page = read_in("fr", make_user("list-detail", "client_services")).get(
        reverse("accessions:specimen-detail", args=[unconsulted.pk])
    )
    tag, body = main_part(page)
    assert 'lang="en"' in tag
    assert "Accepted with a deviation" in shown(body) and "Accepté" not in shown(body)
