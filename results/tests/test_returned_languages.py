"""Returned results in the person's language (core.language): the list's columns, filters and
messages are translated, while the reviewer's reason, names, tests and identifiers stay as entered.
Result entry and an order's results page are still in English."""

import html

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
from accessions.tests.order_fixtures import place
from accounts.models import User
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
from results.forms import ReturnedFilter
from results.review_selectors import returned_url
from results.tests.conftest import review

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

RETURNED = reverse("results:returned")
WHY = "Synthetic reason: is ALB < 50 g/L & right? Check the transcription."


@pytest.fixture
def send_back(complete_order_of, reviewer):
    """`order` completed by the technologist and returned with a reason."""

    def run(order):
        review(reviewer, complete_order_of(order), "returned", WHY)
        return order

    return run


def cells(page):
    _tag, body = main_part(page)
    return body[body.index("<tbody>") : body.index("</tbody>")]


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    marked = []
    for field in ReturnedFilter.base_fields.values():
        marked += [field.label, *(label for _value, label in getattr(field, "choices", ()))]
    assert len(marked) == 8
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        if (code, english) != ("fr", "Routine"):  # the same word in French
            assert (own == english) is (english == "STAT"), f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_page_is_in_the_persons_language_with_records_as_entered(seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = User.objects.get(username="demo_technologist")
    english = read_in("en", reader).get(RETURNED, {"per_page": 100})
    spanish = read_in("es", reader).get(RETURNED, {"per_page": 100})
    rows = [[order.pk for order in page.context["page_obj"]] for page in (english, spanish)]
    assert rows[0] and rows[0] == rows[1]
    records = {"STAT"}
    for order in english.context["page_obj"]:
        specimen = order.specimen
        records |= {
            order.accession.number,
            order.test_name,
            order.test_code,
            order.return_reason,
            specimen.code,
            specimen.subject.label,
            specimen.subject.species_name,
            specimen.specimen_type.name,
        }
        assert order.return_reason in shown(cells(spanish))
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    assert "<title>Resultados devueltos · " in spanish.content.decode()
    assert f'<a href="{reverse("results:worklists")}">Entrada de resultados</a>' in own


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(tech, read_in, code):
    client = read_in(code, tech)
    for query, wanted in (
        (
            {},
            (
                "A reviewer returned these orders with a reason. Change the values that need it, "
                "with a reason, and mark the order complete again: it then waits for review again.",
                "Nothing returned",
                "Orders appear here when a reviewer returns them to the entrant, and leave when "
                "they are marked complete again.",
            ),
        ),
        ({"q": "nothing"}, ("No returned orders match these filters",)),
        (
            {"entrant": "someone"},
            ("Correct the highlighted filter above. No orders are hidden by an invalid filter.",),
        ),
    ):
        body = shown(main_part(client.get(RETURNED, query))[1])
        for text in wanted:
            assert in_words(code, text) != text and in_words(code, text) in body, (query, text)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_row_is_worded_and_the_reason_stays_as_written(
    order, send_back, tech, reviewer, read_in, code
):
    """The dashboard's Returned to you opens the entrant's list; the reviewer has none there."""
    send_back(order)
    page = read_in(code, tech).get(returned_url(mine=True))
    assert [row.pk for row in page.context["page_obj"]] == [order.pk]
    drawn_row = cells(page)
    assert f'href="{reverse("results:order", args=[order.pk])}"' in drawn_row
    link = "returned results of %(test)s on %(specimen)s"
    names = {"test": order.test_code, "specimen": order.specimen.code}
    assert (in_words(code, link) == link) is (code == "en")
    assert ": " + in_words(code, link) % names in shown(drawn_row)
    assert in_words(code, "Routine", "priority") in shown(drawn_row)
    assert f"<bdi>{html.escape(WHY)}</bdi>" in drawn_row
    body = main_part(page)[1]
    for text, context in (("Returned", "column"), ("Reason", None)):
        assert f'data-vr-col-label="{in_words(code, text, context)}"' in body
    assert f'aria-label="{in_words(code, "Orders returned to the entrant")}"' in body

    page = read_in(code, reviewer).get(returned_url(mine=True))
    assert not page.context["page_obj"].object_list
    assert in_words(code, "No returned orders match these filters") in shown(main_part(page)[1])


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(
    order, send_back, tech, cs, sup, receive, add, farm, site, dog, sources, panel, read_in
):
    """An animal, a group and a pool."""
    send_back(order)
    herd = group_specimen(cs, receive, add, farm, site, dog)
    (grouped,) = place(tech, herd, panel)
    send_back(grouped)
    send_back(pooled_order(cs, sup, sources, panel))
    client = read_in("ar", tech)

    page = client.get(RETURNED, {"q": order.accession.number})
    assert 'lang="ar"' in main_part(page)[0]
    row = cells(page)
    subject = order.specimen.subject
    assert f'<bdi>{html.escape(subject.label)}</bdi> <bdi class="vr-muted">Dog</bdi>' in row
    assert f'<span class="vr-id vr-id-wrap">{order.specimen.code}</span>' in row
    assert f"<bdi>{order.test_name}</bdi>" in row

    row = cells(client.get(RETURNED, {"q": GROUP_NAME}))
    assert f"<bdi>{herd.subject.number} {GROUP_NAME}</bdi>" in row

    row = cells(client.get(RETURNED, {"q": POOL}))
    assert f'عينة مجمَّعة <span class="vr-id-text">{POOL}</span>' in row


@pytest.mark.django_db
def test_the_pages_beside_the_list_are_still_in_english(order, send_back, tech, read_in):
    send_back(order)
    client = read_in("fr", tech)
    for url, words in (
        (reverse("results:worklists"), {"Sections", "Open orders"}),
        (reverse("results:order", args=[order.pk]), {"Enter results"}),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and words <= texts(body), url
