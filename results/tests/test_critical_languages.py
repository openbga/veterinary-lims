"""Critical results without a call in the person's language (core.language): the list's columns,
search and messages are translated, while each value with its unit, names, codes and identifiers
stay as entered. The call log and the form that records a call are still in English."""

import html

import pytest
from django.urls import reverse

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accounts.models import User
from results import calls
from results.models import Flag
from results.tests.conftest import enter
from results.tests.test_critical_results import call_data, marked  # noqa: F401
from results.tests.test_intervals import interval  # noqa: F401

pytest_plugins = ["accessions.tests.language_fixtures"]

QUEUE = reverse("results:critical-results")
SEARCHED = "Accession, specimen, test or component code"
WAITING = "No critical results waiting for a call"


def cells(page):
    _tag, body = main_part(page)
    return body[body.index("<tbody>") : body.index("</tbody>")]


@pytest.mark.django_db
def test_the_page_is_in_the_persons_language_with_records_as_entered(seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = User.objects.get(username="demo_technologist")
    english = read_in("en", reader).get(QUEUE, {"per_page": 100})
    spanish = read_in("es", reader).get(QUEUE, {"per_page": 100})
    rows = [[row.pk for row in page.context["page_obj"]] for page in (english, spanish)]
    assert rows[0] and rows[0] == rows[1]
    records = set()
    for result in english.context["page_obj"]:
        order, line = result.order, result.ordered_component
        subject = order.specimen.subject
        value = f"{result.value_text} {result.unit_symbol}"
        records |= {
            order.accession.number,
            order.specimen.code,
            subject.label,
            subject.species.common_name,
            f"{order.test_code} · {line.code}",
            line.name,
            value,
        }
        assert value in shown(cells(spanish))
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    assert "<title>Resultados críticos sin llamada · " in spanish.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(tech, read_in, code):
    client = read_in(code, tech)
    for query, wanted in (
        (
            {},
            (
                "Open an accession’s call log to check the results given. Each new critical "
                "revision needs its own record.",
                WAITING,
                "A result appears here when it crosses a critical limit set by the laboratory. "
                "A call about that revision removes it from this list.",
            ),
        ),
        ({"q": "nothing"}, ("No critical results match this search",)),
        ({"q": "x" * 201}, ("Correct the highlighted filter above.",)),
    ):
        body = main_part(client.get(QUEUE, query))[1]
        for text in wanted:
            own = in_words(code, text)
            assert own != text and own in shown(body), (query, text)
        assert in_words(code, SEARCHED) != SEARCHED
        assert f'placeholder="{in_words(code, SEARCHED)}"' in body


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_row_is_worded_and_leaves_once_a_call_is_recorded(
    order,
    marked,  # noqa: F811
    tech,
    cs,
    read_in,
    code,
):
    """An entrant gets Record call; the rest of the staff read the same row without it."""
    page = read_in(code, tech).get(QUEUE)
    row = cells(page)
    specimen = order.specimen.code
    for text, names in (
        ("call log for %(line)s on %(specimen)s", {"line": "RATIO", "specimen": specimen}),
        ("Revision %(number)s", {"number": 1}),
        ("Demonstration limits", {}),
        ("Record call", {}),
    ):
        # The French for a revision is the same word with an accent.
        assert (in_words(code, text) == text) is (code == "en"), text
        assert in_words(code, text) % names in shown(row), text
    high = in_words(code, "High", "critical result")
    assert (high == "High") is (code == "en")
    assert high != in_words(code, "Low", "critical result")
    assert high in texts(row)
    for text, context in (
        ("Critical", "column"),
        ("Test and line", None),
        ("Result", "column"),
        ("Marked", "column"),
        ("Actions", None),
    ):
        assert f'data-vr-col-label="{in_words(code, text, context)}"' in main_part(page)[1]
    body = main_part(page)[1]
    assert in_words(code, "results", "list noun") in shown(body[body.index("vr-pagination") :])
    record = reverse("results:record-call", args=[order.accession_id])
    button = row[row.index(f'href="{record}"') :]
    named = in_words(code, "%(line)s on %(specimen)s") % {"line": "RATIO", "specimen": specimen}
    assert f": {named}" in shown(button[: button.index("</a>")])

    row = cells(read_in(code, cs).get(QUEUE))
    assert high in texts(row) and record not in row

    calls.record_call(**call_data(tech, marked))
    page = read_in(code, tech).get(QUEUE)
    assert not page.context["page_obj"].object_list
    assert in_words(code, WAITING) in shown(main_part(page)[1])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("typed", "flag", "word"), [("<0.9", Flag.LOW, "منخفضة"), (">9", Flag.HIGH, "مرتفعة")]
)
def test_right_to_left_sets_each_record_apart(
    order,
    tech,
    interval,  # noqa: F811
    read_in,
    typed,
    flag,
    word,
):
    """A value keeps its sign, number and unit together; the flag is the one saved with it."""
    interval("ALB", "2.0", "7.0", critical_low="1.0", critical_high="8.0")
    enter(tech, order, {"ALB": typed})
    result = order.results.get()
    assert result.critical_flag == flag and result.unit_symbol
    page = read_in("ar", tech).get(QUEUE)
    assert 'lang="ar"' in main_part(page)[0]
    row = cells(page)
    assert word in texts(row)
    value = html.escape(f"{typed} {result.unit_symbol}")
    assert f'<span class="vr-id-text">{value}</span>' in row
    assert f'<span class="vr-id-text">{order.test_code} · ALB</span>' in row
    assert f'<span class="vr-id vr-id-wrap">{order.specimen.code}</span>' in row
    subject = order.specimen.subject
    assert f"<bdi>{html.escape(subject.label)}</bdi> <bdi>Dog</bdi>" in row


@pytest.mark.django_db
def test_the_pages_beside_the_list_are_still_in_english(
    order,
    marked,  # noqa: F811
    tech,
    read_in,
):
    client = read_in("fr", tech)
    for name, words in (
        ("call-log", {"Critical results without a call", "No calls recorded"}),
        ("record-call", {"Spoke to"}),
    ):
        page = client.get(reverse(f"results:{name}", args=[order.accession_id]))
        assert 'lang="en"' in main_part(page)[0], name
        assert words <= texts(page.content.decode()), name
