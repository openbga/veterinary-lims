"""Review results in the person's language (core.language): the queue's columns, filters, notes and
messages, and what it confirms after a decision, are translated, while names, tests and identifiers
stay as entered. An order's review page and Returned results are still in English."""

import html
import re

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.order_models import OrderedTest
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
from holds.tests.examples import place as place_hold
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
from results.forms import ReviewQueueFilter
from results.models import Review
from results.tests import test_narrative
from results.tests.conftest import grant_review
from results.tests.test_intervals import interval  # noqa: F401
from results.tests.test_review_views import drawn
from runs.tests.conftest import new_run

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

pathology = test_narrative.pathology
waiting = test_narrative.waiting

QUEUE = reverse("results:review-queue")
EVERY = {"reviewer": "any"}
WHY = "Synthetic reason: check the transcription."


def cells(page):
    _tag, body = main_part(page)
    return body[body.index("<tbody>") : body.index("</tbody>")]


def flagged_words(code, number):
    with translation.override(code):
        text = translation.ngettext("%(number)s flagged", "%(number)s flagged", number)
    return text % {"number": number}


def notice(page):
    """The confirmation at the top of the page, as markup."""
    body = page.content.decode()
    return re.search(r'<div class="vr-messages">.*?</div>\s*</div>', body, re.S).group(0)


def decide(client, order, decision, **values):
    url = reverse("results:review", args=[order.pk])
    page = client.post(url, {**drawn(order), "decision": decision, **values}, follow=True)
    assert page.redirect_chain == [(QUEUE, 302)]
    return page


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    marked = []
    for field in ReviewQueueFilter.base_fields.values():
        marked += [field.label, *(label for _value, label in getattr(field, "choices", ()))]
    assert len(marked) == 8
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        if (code, english) != ("fr", "Routine"):  # the same word in French
            assert (own == english) is (english == "STAT"), f"{code}: {english!r}"


@pytest.mark.parametrize("code", CHOSEN)
def test_a_count_of_flagged_lines_is_worded_in_every_language(code):
    words = {number: flagged_words(code, number) for number in (1, 2, 3, 11, 100)}
    assert all("flagged" not in text for text in words.values())
    # Arabic says one and two in the word itself.
    spelled = (1, 2) if code == "ar" else ()
    assert all((str(n) in text) is (n not in spelled) for n, text in words.items()), words


@pytest.mark.django_db
def test_the_page_is_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = grant_review(make_user("queue-words", "pathologist"))
    english = read_in("en", reader).get(QUEUE, {**EVERY, "per_page": 100})
    spanish = read_in("es", reader).get(QUEUE, {**EVERY, "per_page": 100})
    rows = [[order.pk for order in page.context["page_obj"]] for page in (english, spanish)]
    assert rows[0] and rows[0] == rows[1]
    records = {"STAT"}
    for order in english.context["page_obj"]:
        specimen = order.specimen
        records |= {
            order.accession.number,
            order.test_name,
            order.test_code,
            specimen.code,
            specimen.subject.label,
            specimen.subject.species_name,
            specimen.specimen_type.name,
        }
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    assert "<title>Revisión de resultados · " in spanish.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(reviewer, read_in, code):
    client = read_in(code, reviewer)
    for query, wanted in (
        (
            {},
            (
                "Orders here are complete: every line has a value or the reason it was not done. "
                "Your review includes orders you are authorized to review and whose values you "
                "neither entered nor changed.",
                "Nothing to review",
                "Orders appear here when an entrant marks them complete, and leave when they are "
                "reviewed or returned.",
            ),
        ),
        ({"q": "nothing", **EVERY}, ("No complete orders match these filters",)),
        (
            {"reviewer": "someone"},
            ("Correct the highlighted filter above. No orders are hidden by an invalid filter.",),
        ),
    ):
        body = shown(main_part(client.get(QUEUE, query))[1])
        for text in wanted:
            assert in_words(code, text) != text and in_words(code, text) in body, (query, text)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", "es", "ar", "zh-hans"])
def test_each_note_names_why_the_order_opens_its_results(
    order, complete_order_of, tech, sup, reviewer, make_user, read_in, code
):
    """One complete order as four people read it: one who may review it, one without a review
    grant, its entrant, and anyone while it is on hold."""
    complete_order_of(order)
    without = "Review authorization required"
    mine = "You entered or changed a value: someone else reviews it"
    review = reverse("results:review", args=[order.pk])
    results = reverse("results:order", args=[order.pk])
    names = {"test": order.test_code, "specimen": order.specimen.code}

    for text in (
        without,
        mine,
        "review %(test)s on %(specimen)s",
        "results of %(test)s on %(specimen)s",
    ):
        assert (in_words(code, text) == text) is (code == "en"), text

    def link(text):
        return ": " + in_words(code, text) % names

    page = read_in(code, reviewer).get(QUEUE)
    (row,) = page.context["page_obj"]
    drawn_row = cells(page)
    assert f'href="{review}"' in drawn_row
    assert link("review %(test)s on %(specimen)s") in shown(drawn_row)
    counted = (
        flagged_words(code, row.flagged) if row.flagged else in_words(code, "None", "flagged lines")
    )
    assert counted in shown(drawn_row)
    assert in_words(code, "Routine", "priority") in shown(drawn_row)

    ungranted = grant_review(make_user("no-review-grant", "pathologist"))
    for reader, note in ((ungranted, without), (grant_review(tech), mine)):
        drawn_row = cells(read_in(code, reader).get(QUEUE, EVERY))
        assert f'href="{results}"' in drawn_row and f'href="{review}"' not in drawn_row
        assert link("results of %(test)s on %(specimen)s") in shown(drawn_row)
        assert in_words(code, note) in shown(drawn_row)

    place_hold(sup, order)
    drawn_row = shown(cells(read_in(code, tech).get(QUEUE, EVERY)))
    assert in_words(code, "On hold", "order status") in drawn_row
    assert in_words(code, mine) not in drawn_row


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", "fr", "ur"])
def test_an_order_on_a_run_not_accepted_yet_says_so(
    order, panel, complete_order_of, tech, reviewer, read_in, code
):
    new_run(tech, panel)
    complete_order_of(order)
    row = shown(cells(read_in(code, reviewer).get(QUEUE, EVERY)))
    note = "Its run is not accepted yet: reviewed after acceptance"
    assert in_words(code, note) in row and (note in row) is (code == "en")


@pytest.mark.django_db
def test_flagged_lines_are_counted(
    order,
    complete_order_of,
    reviewer,
    read_in,
    interval,  # noqa: F811
):
    interval("RATIO", high="2")
    interval("ALB", low="50")
    complete_order_of(order)
    page = read_in("fr", reviewer).get(QUEUE)
    (row,) = page.context["page_obj"]
    assert row.flagged == 2 and "2 lignes signalées" in shown(cells(page))


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", "es", "ar"])
def test_the_confirmation_after_a_decision_is_worded(
    order, complete_order_of, waiting, reviewer, tech, read_in, code
):
    """Returned, reviewed and signed out: each opens the queue, which says its language."""
    client = read_in(code, reviewer)
    complete_order_of(order)

    def said(page, order, text, context=None):
        found = OrderedTest.objects.get(pk=order.pk)
        test, specimen = found.test_code, found.specimen.code
        words = in_words(code, text, context)
        assert (words == text) is (code == "en")
        marked = {
            name: f'<span class="vr-id-text">{value}</span>'
            for name, value in (("test", test), ("specimen", specimen))
        }
        assert words.format(**marked) in notice(page)

    page = decide(client, order, "returned", reason=WHY)
    said(page, order, "{test} on {specimen} is returned to the entrant.")
    test_narrative.complete(tech, order)
    said(decide(client, order, "accepted"), order, "{test} on {specimen} is reviewed.")
    page = client.post(
        reverse("results:review", args=[waiting.pk]),
        test_narrative.approval(client, waiting, reviewer),
        follow=True,
    )
    said(page, waiting, "{test} on {specimen} is signed out.", "pathology")


@pytest.mark.django_db
def test_the_confirmation_marks_a_demonstration_specimen(seeded, read_in):
    reader = User.objects.get(username="demo_pathologist")
    client = read_in("fr", reader)
    order = client.get(QUEUE).context["page_obj"][0]
    assert order.specimen.is_demonstration
    said = notice(decide(client, order, "returned", reason=WHY))
    assert (
        f"L’analyse {order.test_code} de l’échantillon {order.specimen.code} (démonstration) est "
        "renvoyée à la personne qui a saisi les résultats."
    ) in shown(said)
    assert Review.objects.filter(order=order, decision="returned").exists()


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(
    order,
    complete_order_of,
    reviewer,
    tech,
    cs,
    sup,
    receive,
    add,
    farm,
    site,
    dog,
    sources,
    panel,
    read_in,
):
    """An animal, a group and a pool."""
    complete_order_of(order)
    herd = group_specimen(cs, receive, add, farm, site, dog)
    (grouped,) = place(tech, herd, panel)
    complete_order_of(grouped)
    complete_order_of(pooled_order(cs, sup, sources, panel))
    client = read_in("ar", reviewer)

    page = client.get(QUEUE, {"q": order.accession.number})
    assert 'lang="ar"' in main_part(page)[0]
    row = cells(page)
    subject = order.specimen.subject
    assert f'<bdi>{html.escape(subject.label)}</bdi> <bdi class="vr-muted">Dog</bdi>' in row
    assert f'<span class="vr-id vr-id-wrap">{order.specimen.code}</span>' in row
    assert f"<bdi>{order.test_name}</bdi>" in row

    row = cells(client.get(QUEUE, {"q": GROUP_NAME}))
    assert f"<bdi>{herd.subject.number} {GROUP_NAME}</bdi>" in row

    row = cells(client.get(QUEUE, {"q": POOL}))
    assert f'عينة مجمَّعة <span class="vr-id-text">{POOL}</span>' in row


@pytest.mark.django_db
def test_the_pages_beside_the_queue_are_still_in_english(
    order, complete_order_of, reviewer, read_in
):
    complete_order_of(order)
    client = read_in("fr", reviewer)
    for url, words in (
        (reverse("results:review", args=[order.pk]), {"Results to review", "Marked complete"}),
        (reverse("results:order", args=[order.pk]), {"Review results"}),
        (reverse("results:returned"), {"Returned results"}),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and words <= texts(body), url
