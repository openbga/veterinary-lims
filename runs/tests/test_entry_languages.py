"""Entering a run's results by line in the person's language (core.language): title, columns, help,
spoken names, what a cell that takes no value says and every refusal a person can meet are
translated, while numbers, tests, lines, units, choices, values, animals and reasons stay as
recorded. The accession's own column shares the form and stays in English."""

import html
import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.db import OperationalError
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
from accessions.tests.order_fixtures import cancel
from catalog.models import ChoiceValue
from catalog.services import update_unit
from results import bulk, bulk_views, services, values
from results.models import NUMBER_TEXT_MAX, TEXT_MAX, WHOLE_DIGITS, Result
from results.tests.conftest import enter
from runs import entry, wording
from runs.models import Decision, Layout

from .conftest import decide, line_id, new_run
from .test_material_form_languages import DIALOG, errors_of, markup, says_its_language

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
TITLE = "Enter results by line"
INTRO = (
    "Enter completed results down the column in the order of the run. Blank cells stay empty. A "
    "value saved on a run the order left without acceptance is entered again here, and its history "
    "says why. Use each order to change a saved value, record a reason for a missing result or "
    "mark the order complete."
)
CLOSED = "Use the individual orders for corrections and completion."
AGAIN = "Enter again: saved on a run not accepted as %(value)s"
REFUSALS = (
    *(bulk.STALE, bulk.NOTHING_ENTERED, bulk_views.CHOICE_RETIRED, services.CHOICE_NOT_OFFERED),
    *(services.UNIT_CHANGED, services.CHOICE_CHANGED),
    *(values.EMPTY, values.TOO_LONG, values.QUALIFIER_ALONE, values.ONE_QUALIFIER),
    *(values.NOT_LESS_EQUAL, values.NO_PLUS, values.COMMA, values.EXPONENT, values.DIGITS),
    *(values.SPACES, values.AFTER_QUALIFIER, values.NUL, values.UNENCODABLE, values.LEADING_POINT),
    *(values.NOT_A_NUMBER, values.TOO_LARGE, values.WHOLE_ONLY, values.PLACES, values.ONE_PLACE),
    *(values.TEXT_EMPTY, values.TEXT_TOO_LONG),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return shown(own)


def column_url(run, order, line):
    pk = line_id(order.test_revision.test, line)
    return reverse("runs:enter", args=[run.pk, order.test_revision_id, pk])


def plain(text):
    """Text without the characters that set a part of it apart."""
    return re.sub("[\u2066-\u2069]", "", text)


def cells(page):
    """Each row's cells as a reader gets them."""
    body = markup(page).split("<tbody>")[1].split("</tbody>")[0]
    rows = [re.findall(r"<t[hd][ >].*?</t[hd]>", row) for row in body.split("</tr>")[:-1]]
    return [[shown(re.sub(r"</?(?:bdi|span)[^>]*>", "", cell)).strip() for cell in r] for r in rows]


def refused(client, code, url, typed, *wanted):
    """Posting `typed`, one text for each open cell, is refused with `wanted` (a message, or one
    with its params) at each cell in turn, keeps the texts and saves nothing. Returns the page."""
    form = client.get(url).context["form"]
    names = list(form.names)
    before = Result.objects.count()
    page = client.post(
        url, {"shown": form.initial["shown"], **dict(zip(names, typed, strict=True))}
    )
    for name, text, message in zip(names, typed, wanted, strict=True):
        message, params = message if isinstance(message, tuple) else (message, None)
        assert own_words(code, message)
        words = in_words(code, message)
        words = html.escape(words % params if params else words)  # a sign is not a tag
        assert errors_of(page, name, code) == [shown(words)]
        assert page.context["form"][name].value() == text
    assert Result.objects.count() == before
    return page


@pytest.mark.parametrize("code", EVERY)
def test_the_column_reads_in_the_persons_language(
    sup, tech, second, order, more_orders, panel, read_in, code
):
    saved, undone, stopped = more_orders(3)
    left = new_run(tech, panel)
    enter(tech, order, {"ALB": "<9.1"})
    decide(second, left, Decision.REJECTED, reason="Control failed.")
    run = new_run(tech, panel, layout=Layout.PLATE_24)
    enter(tech, saved, {"ALB": "12.0"}, demo=True)
    enter(tech, undone, {"ALB": ("not done", "Too small (0.2 mL).")})
    cancel(sup, stopped)
    url = column_url(run, order, "ALB")
    page = read_in(code, tech).get(url)
    body = markup(page)
    title = own_words(code, TITLE)
    assert says_its_language(page, code)
    assert f"<title>{title} · " in page.content.decode()
    assert f'<h1 class="vr-page-title">{title}</h1>' in body
    wanted = {own_words(code, text) for text in ("Runs", INTRO, "Results by position")}
    wanted |= {own_words(code, text) for text in ("Accession", "Subject", "Specimen")}
    wanted |= {own_words(code, "Well", "plate"), own_words(code, "Save results"), "Alb line"}
    assert wanted <= texts(body), wanted - texts(body)
    assert (
        f'<legend><span class="vr-id-text">{run.number}</span> · <bdi>{panel.name}</bdi> '
        f'(<span class="vr-id-text">{panel.code}</span>)</legend>' in body
    )
    assert '<bdi>Alb line</bdi> (<span class="vr-id-text">g/L</span>)</th>' in body
    revision = in_words(code, "Revision %(number)s") % {"number": order.test_revision.number}
    assert shown(revision) in shown(body)
    with translation.override(code):
        help_text = shown(wording.line_help(page.context["column"].component))
    assert help_text in shown(body)
    if code == "en":
        # A tag leaves a space in `shown`.
        assert re.sub(r" (?=[,.])", "", help_text).strip() == (
            "g/L, up to 1 decimal place. Include a minus sign, < or > when shown on the reading."
        )
    rows = cells(page)
    assert [row[0] for row in rows] == ["A1", "B1", "C1"]  # a cancelled order is not drawn
    again = in_words(code, AGAIN) % {"value": "<9.1 g/L"}
    assert plain(rows[0][-1]).endswith(shown(again))
    assert rows[1][-1] == f"12.0 g/L {shown(in_words(code, '(demonstration value)'))}"
    reason = in_words(code, "Not done: {reason}").format(reason="Too small (0.2 mL).")
    assert rows[2][-1] == shown(reason)
    subject = order.specimen.subject
    assert rows[0][1:4] == [
        order.accession.number,
        f"{subject.label} {subject.species_name}",
        order.specimen.code,
    ]
    # Each box says its line, place and specimen aloud.
    parts = {"line": "Alb line", "place": "A1", "specimen": order.specimen.code}
    if code in ("ar", "ur"):
        parts = {name: f"\u2066{text}\u2069" for name, text in parts.items()}
    spoken = in_words(code, "{line} for {place}, {specimen}").format(**parts)
    assert f'aria-label="{spoken}"' in body


@pytest.mark.parametrize("code", EVERY)
def test_a_choice_and_a_column_without_empty_cells(tech, order, panel, read_in, code):
    run = new_run(tech, panel)
    client = read_in(code, tech)
    body = markup(client.get(column_url(run, order, "HW")))
    options = re.findall(r'<option value="(\d*)"[^>]*>([^<]+)</option>', body)
    assert [html.unescape(text) for _value, text in options] == [
        own_words(code, "Not entered"),
        "Negative",
        "Positive",
    ]
    # "Position" is the French word too.
    assert shown(in_words(code, "Position", "laboratory run")) in texts(body)
    enter(tech, order, {"NOTE": "Clear <b>."})
    page = client.get(column_url(run, order, "NOTE"))
    body = markup(page)
    assert {own_words(code, "No empty cells"), own_words(code, CLOSED)} <= texts(body)
    assert own_words(code, "Save results") not in texts(body)
    assert "<bdi>Clear &lt;b&gt;.</bdi>" in body and own_words(code, INTRO) not in texts(body)


def test_no_english_is_left_in_the_column(tech, second, order, more_orders, panel, read_in):
    [saved] = more_orders(1)
    left = new_run(tech, panel)
    enter(tech, order, {"ALB": "31.5"})
    decide(second, left, Decision.REJECTED, reason="Control failed.")
    run = new_run(tech, panel)
    enter(tech, saved, {"ALB": ("not done", "Clotted.")})
    subject = order.specimen.subject
    records = {run.number, panel.name, panel.code, subject.label, subject.species_name}
    records |= {
        order.specimen.code,
        saved.specimen.code,
        "Clotted.",
        "31.5 g/L",
        "g/L",
        "mmol/L",
        "<",
        ">",
    }
    records |= {"Negative", "Positive", "(", ")", ").", "."}
    for line in panel.components.all():
        records |= {line.name, line.code}
    urls = [column_url(run, order, line) for line in ("ALB", "GLU", "RATIO", "HW", "NOTE")]
    english = {url: main_part(read_in("en", tech).get(url))[1] for url in urls}
    for code in CHOSEN:
        client = read_in(code, tech)
        for url in urls:
            left = left_in_english(english[url], main_part(client.get(url))[1], records)
            assert left <= ({"Position"} if code == "fr" else set()), (code, url)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_refusal_has_words_in_every_language(code):
    for text in REFUSALS:
        assert own_words(code, text)


def test_a_number_is_refused_in_the_same_english_words_as_before():
    """The values a refusal names stand apart from its words; read together they say the same."""
    for typed, decimals, words in (
        ("<", 1, "Give the number after <."),
        (">  5", 1, "Put at most one space between > and the number."),
        ("1.25", 1, "This line reports 1 decimal place: enter at most 1."),
        ("1.255", 2, "This line reports 2 decimal places: enter at most 2."),
        ("1" * (WHOLE_DIGITS + 1), 0, "Use 12 digits or fewer before the point."),
        ("1" * (NUMBER_TEXT_MAX + 1), 0, "Keep the value to 40 characters."),
    ):
        with pytest.raises(values.ValidationError) as caught:
            values.read_number(typed, decimals=decimals)
        assert caught.value.messages == [words]
    with pytest.raises(values.ValidationError) as caught:
        values.read_text("x" * (TEXT_MAX + 1))
    assert caught.value.messages == [f"Keep the text to {TEXT_MAX} characters."]


@pytest.mark.parametrize("code", EVERY)
def test_what_a_value_is_refused_for(tech, order, more_orders, panel, read_in, code):
    more_orders(3)
    run = new_run(tech, panel)
    client = read_in(code, tech)
    typed = ("1,5", "<", "31.55", "٣")
    wanted = (
        values.COMMA,
        (values.QUALIFIER_ALONE, {"qualifier": "<"}),
        values.ONE_PLACE,
        values.DIGITS,
    )
    refused(client, code, column_url(run, order, "ALB"), typed, *wanted)
    typed = (".5", ">  2", "1.255", "1" * 13)
    wanted = (
        values.LEADING_POINT,
        (values.AFTER_QUALIFIER, {"qualifier": ">"}),
        (values.PLACES, {"places": 2}),
        (values.TOO_LARGE, {"most": 12}),
    )
    refused(client, code, column_url(run, order, "GLU"), typed, *wanted)
    typed = ("1.5", "low", "1e3", "≤4")
    wanted = (values.WHOLE_ONLY, values.NOT_A_NUMBER, values.EXPONENT, values.NOT_LESS_EQUAL)
    url = column_url(run, order, "RATIO")
    refused(client, code, url, typed, *wanted)
    page = client.post(url, {"shown": client.get(url).context["form"].initial["shown"]})
    assert errors_of(page, None, code) == [own_words(code, bulk.NOTHING_ENTERED)]
    # One value too many characters long is refused by the form, in the framework's words.
    form = client.get(url).context["form"]
    (first, *_rest) = form.names
    [error] = errors_of(
        client.post(url, {"shown": form.initial["shown"], first: "1" * 41}), first, code
    )
    assert "40" in error and "41" in error and ("Ensure" in error) is (code == "en")


@pytest.mark.parametrize("code", EVERY)
def test_a_column_changed_since_it_was_drawn_is_refused(
    sup, tech, order, more_orders, panel, read_in, code
):
    [stopped] = more_orders(1)
    run = new_run(tech, panel)
    client, url = read_in(code, tech), column_url(run, order, "HW")
    form = client.get(url).context["form"]
    first, second_cell = form.names
    positive = ChoiceValue.objects.get(code="POS")
    typed = {"shown": form.initial["shown"], first: str(positive.pk), second_cell: positive.pk}
    stale = [own_words(code, bulk.STALE)]
    for claim in ("", "forged", [typed["shown"]] * 2):
        page = client.post(url, {**typed, "shown": claim})
        assert errors_of(page, None, code) == stale
    # The other order is cancelled and the choice retired while the page is open.
    cancel(sup, stopped)
    ChoiceValue.objects.filter(pk=positive.pk).update(is_active=False)
    page = client.post(url, typed)
    assert errors_of(page, None, code) == stale
    assert errors_of(page, first, code) == [own_words(code, bulk_views.CHOICE_RETIRED)]
    body = markup(page)
    assert f">Positive {in_words(code, '(retired)')}</option>" in html.unescape(body)
    kept = in_words(code, "Not saved here · <bdi>%(value)s</bdi>") % {"value": "Positive"}
    assert re.sub(r"\s+", " ", kept) in body
    assert own_words(code, "Cancelled", "order status") in shown(body)
    page = client.post(url, {**typed, second_cell: "999999"})
    assert own_words(code, bulk_views.CHOICE_UNAVAILABLE) in texts(markup(page))
    assert not Result.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_change_at_the_same_moment_is_refused_in_the_persons_language(
    sup, tech, order, panel, grams, read_in, code
):
    """What only another person's change between this one's checks and its write can cause."""
    run = new_run(tech, panel)
    client = read_in(code, tech)
    save = entry.save_results
    choice = ChoiceValue.objects.get(code="POS")

    def unit_corrected(**given):
        update_unit(
            actor=sup,
            unit_id=grams.pk,
            expected_revision=grams.revision,
            reason="Correct the synthetic unit label.",
            symbol="g/dL",
        )
        return save(**given)

    def choice_corrected(**given):
        ChoiceValue.objects.filter(pk=choice.pk).update(label="Reactive", revision=2)
        return save(**given)

    def choice_retired(**given):
        ChoiceValue.objects.filter(pk=choice.pk).update(is_active=False)
        return save(**given)

    number, picked = column_url(run, order, "ALB"), column_url(run, order, "HW")
    for url, typed, meanwhile, message in (
        (number, "31.5", unit_corrected, (services.UNIT_CHANGED, {"symbol": "g/dL"})),
        (
            picked,
            str(choice.pk),
            choice_corrected,
            (services.CHOICE_CHANGED, {"label": "Reactive"}),
        ),
        (picked, str(choice.pk), choice_retired, services.CHOICE_NOT_OFFERED),
    ):
        with patch.object(entry, "save_results", side_effect=meanwhile):
            refused(client, code, url, (typed,), message)
    with (
        patch.object(entry, "save_column", side_effect=OperationalError),
        patch("runs.views.is_conflict", return_value=True),
    ):
        form = client.get(number).context["form"]
        (name,) = form.names
        page = client.post(number, {"shown": form.initial["shown"], name: "31.5"})
    assert errors_of(page, None, code) == [own_words(code, bulk.STALE)]


def test_a_saved_line_keeps_its_reason_in_english(tech, second, order, panel, read_in):
    """The history keeps one wording, whoever's language the value was entered again in."""
    left = new_run(tech, panel)
    enter(tech, order, {"ALB": "31.5"})
    decide(second, left, Decision.REJECTED, reason="Control failed.")
    run = new_run(tech, panel)
    client, url = read_in("ar", tech), column_url(run, order, "ALB")
    form = client.get(url).context["form"]
    (name,) = form.names
    page = client.post(url, {"shown": form.initial["shown"], name: "31.4"}, follow=True)
    assert in_words("ar", "Saved %(count)d result.") != "Saved %(count)d result."
    assert "حُفظت 1 نتيجة." in main_part(page)[1]
    reason = (
        Result.objects.get(order=order, component=line_id(panel, "ALB")).revisions.last().reason
    )
    assert reason == entry.AGAIN.format(run=run.number, left=left.number)


def test_the_dialog_says_the_columns_language(tech, order, panel, read_in):
    run = new_run(tech, panel)
    body = read_in("ar", tech).get(column_url(run, order, "ALB"), headers=DIALOG).content.decode()
    assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_a_line_says_what_it_takes(tech):
    """A line without a unit or without decimal places, with a unit that is a sign."""

    def takes(code, **line):
        with translation.override(code):
            return html.unescape(re.sub(r"<[^>]+>", "", wording.line_help(SimpleNamespace(**line))))

    signs = "Include a minus sign, < or > when shown on the reading."
    assert takes("en", decimals=0, unit_symbol="") == f"whole number. {signs}"
    assert takes("en", decimals=None, unit_symbol="%") == f"%, whole number. {signs}"
    assert takes("en", decimals=3, unit_symbol="") == f"up to 3 decimal places. {signs}"
    for code in CHOSEN:
        assert "whole" not in takes(code, decimals=0, unit_symbol="%")
        assert "3" in takes(code, decimals=3, unit_symbol="")


def test_who_opens_the_column_in_any_language(tech, clinic, order, panel, make_user, read_in):
    run = new_run(tech, panel)
    url = column_url(run, order, "ALB")
    for user in (make_user("desk", "client_services"), make_user("portal", client=clinic)):
        assert read_in("fr", user).get(url).status_code in (403, 404)
