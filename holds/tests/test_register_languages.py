"""The hold register in the person's language (core.language): its intro, columns, filter, statuses,
scopes and messages are translated, while codes, numbers and external references stay as entered. A
run's Holds panel and the forms are still in English."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_date
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from holds import rules, services
from holds.forms import RegisterFilter
from holds.tests.examples import place
from runs.tests.conftest import new_run

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("holds:register")
REFERENCE = "NC-EXAMPLE-7 (2)"
STATES = {
    "active": "In force",
    "scheduled": "Scheduled",
    "expired": "Expired",
    "lifted": "Lifted",
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return own


def counted(code, one, many, number):
    with translation.override(code):
        return translation.ngettext(one, many, number) % {"number": number}


def cells(page):
    body = main_part(page)[1]
    return body[body.index("<tbody>") : body.index("</tbody>")]


@pytest.fixture
def every_state(sup, order):
    """One hold on the same test in each state, by its state."""
    now, day = rules.clock(), timedelta(days=1)
    tomorrow = laboratory_date(now) + day
    with patch("holds.rules.clock", return_value=now - day):
        ended = place(sup, test_id=order.test_id)
    holds = {
        "active": place(sup, test_id=order.test_id),
        "scheduled": place(sup, test_id=order.test_id, starts_on=tomorrow, ends_on=tomorrow),
        "expired": ended,
        "lifted": place(sup, test_id=order.test_id),
    }
    services.lift_hold(actor=sup, hold_id=holds["lifted"].pk, reason="The number matches.")
    return holds


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_is_worded_in_every_language(code):
    field = RegisterFilter.base_fields["state"]
    assert [value for value, _label in field.choices] == ["", *STATES]
    for word in (field.label, *(label for _value, label in field.choices)):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            # "Status" is one word in Indonesian too.
            assert (str(word) == english) is ((code, english) == ("id", "Status")), english


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_entered(
    sup, tech, order, second, panel, read_in
):
    """Every text of the English page either changes or is a record. The rows are the same."""
    run = new_run(tech, panel)
    holds = [
        place(sup, order, second, reference=REFERENCE),
        place(sup, test_id=order.test_id),
        place(sup, run_id=run.pk),
    ]
    english = read_in("en", sup).get(URL)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert {"Applies to", "In force", "New run hold", str(holds[0])} <= texts(body)
    assert f"Test {order.test.code}" in shown(body) and f"Run {run.number}" in shown(body)
    assert f"{order.accession.number} · 2 orders" in shown(body)
    spanish = read_in("es", sup).get(URL)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Retenciones · " in spanish.content.decode()
    records = {REFERENCE, order.accession.number, order.test.code, run.number}
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    for page in (english, spanish):
        assert list(page.context["page_obj"]) == holds[::-1]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_actions_and_scopes(sup, tech, order, second, panel, read_in, code):
    run = new_run(tech, panel)
    on_orders = place(sup, order, second, reference=REFERENCE)
    on_test = place(sup, test_id=order.test_id)
    on_run = place(sup, run_id=run.pk)
    page = read_in(code, sup).get(URL)
    body = main_part(page)[1]
    for text, context in (
        ("Hold", "column"),
        ("Status", None),
        ("Applies to", None),
        ("First day", None),
        ("Last day", None),
        ("External reference", None),
        ("Placed", "hold"),
    ):
        own = in_words(code, text, context)
        assert (own == text) is (code == "en" or (code, text) == ("id", "Status")), text
        assert f'data-vr-col-label="{own}"' in body, text
    words = shown(body)
    for text in ("New test hold", "New run hold", "New order hold", "Affected reports"):
        assert own_words(code, text) in words, text
    pausing = (
        "A hold pauses review and release for selected orders, for every order of a test or for "
        "the orders on a run."
    )
    assert own_words(code, pausing) in words
    rows = cells(page)
    for hold in (on_orders, on_test, on_run):
        name = own_words(code, "Hold %(number)s") % {"number": hold.pk}
        assert f'href="{reverse("holds:detail", args=[hold.pk])}">{name}</a>' in rows
    scope = '<span class="vr-id">%({})s</span>'
    for text, values in (
        (f"Test {scope.format('code')}", {"code": order.test.code}),
        (f"Run {scope.format('number')}", {"number": run.number}),
    ):
        own = in_words(code, text, "hold scope")
        # A run is "run" in Indonesian too.
        assert (own == text) is (code == "en" or (code, text[:4]) == ("id", "Run ")), text
        assert own % values in rows, text
    orders = counted(code, "%(number)s order", "%(number)s orders", 2)
    assert (orders == "2 orders") is (code == "en")
    assert f'<span class="vr-id">{order.accession.number}</span> · {orders}</span>' in rows
    assert f"<bdi>{REFERENCE}</bdi>" in rows


@pytest.mark.django_db
def test_each_status_is_worded_in_every_language(sup, every_state, read_in):
    """The list names the status as a hold's own page does (test_detail_languages)."""
    for code in ("en", *CHOSEN):
        for state, hold in every_state.items():
            page = read_in(code, sup).get(URL, {"state": state})
            assert list(page.context["page_obj"]) == [hold]
            pill = cells(page).split('<span class="vr-status', 1)[1].split("</svg>", 1)[1]
            word = own_words(code, STATES[state], "hold")
            assert pill.split("</span>", 1)[0].strip() == word, (code, state)
            chips = shown(main_part(page)[1].split('class="vr-chips"')[1].split("</table>")[0])
            assert f"{in_words(code, 'Status')}: {word}" in chips


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_orders_on_hold_are_counted_in_words(sup, order, second, read_in, code):
    one = "%(number)s order on hold. Each order counts once across overlapping holds."
    many = "%(number)s orders on hold. Each order counts once across overlapping holds."
    client = read_in(code, sup)
    # None, then one, then two orders: each language's own form of the sentence.
    for orders in ((), (order,), (order, second)):
        if orders:
            place(sup, orders[-1])
        page = client.get(URL, {"state": "active"})
        number = len(orders)
        assert page.context["orders_on_hold"] == number
        intro = counted(code, one, many, number)
        assert (intro == (one if number == 1 else many) % {"number": number}) is (code == "en")
        assert f'<p class="vr-page-intro">{intro}</p>' in main_part(page)[1]


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(sup, read_in, code):
    client = read_in(code, sup)
    refusal = "Choose a valid status or shorten the search."
    empty = "Place a hold on selected orders of one accession, on a whole test or on a run."
    for query, wanted in (
        ({}, ("No holds yet", empty, "New order hold")),
        ({"q": "nothing"}, ("No holds match these filters",)),
        ({"state": "lifted"}, ("No holds match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"state": "someday"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)
    searched = own_words(code, "Test, accession or external reference")
    assert f'placeholder="{searched}"' in body


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_footer_counts_holds_in_words(sup, order, read_in, code):
    place(sup, order)
    body = main_part(read_in(code, sup).get(URL))[1]
    foot = body[body.index("vr-pagination") :]
    assert own_words(code, "holds", "list noun") in shown(foot) and 'lang="en"' not in foot


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(sup, order, read_in):
    hold = place(sup, order, reference=REFERENCE)
    tag, body = main_part(read_in("ar", sup).get(URL))
    assert 'lang="ar"' in tag
    assert f'<span class="vr-id">{order.accession.number}</span> · 1 أمر فحص</span>' in body
    assert f"<td><bdi>{REFERENCE}</bdi></td>" in body
    day = hold.starts_on.isoformat()
    assert f'<time datetime="{day}"><span class="vr-nowrap">{day}</span></time>' in body


@pytest.mark.django_db
def test_markup_in_a_reference_is_shown_as_typed(sup, order, read_in):
    place(sup, order, reference="<b>NC-7</b>")
    body = main_part(read_in("ar", sup).get(URL))[1]
    assert "<td><bdi>&lt;b&gt;NC-7&lt;/b&gt;</bdi></td>" in body


@pytest.mark.django_db
def test_the_forms_stay_in_english(sup, read_in):
    tag, body = main_part(read_in("fr", sup).get(reverse("holds:place-run")))
    assert 'lang="en"' in tag and {"First day", "Create hold"} <= texts(body)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_panel_on_a_runs_page(sup, tech, order, panel, read_in, code):
    run = new_run(tech, panel)
    client, url = read_in(code, sup), reverse("runs:detail", args=[run.pk])

    def holds_panel(page):
        body = main_part(page)[1]
        return body.split('aria-labelledby="run-holds-heading"', 1)[1].split("</section>")[0]

    empty = texts(holds_panel(client.get(url)))
    for text in (
        "Holds",
        "Affected reports",
        "Put run on hold",
        "No holds on this run",
        "A run hold pauses review and release for the orders on the run.",
    ):
        own = in_words(code, text)
        assert own in empty and (own == text) is (code == "en"), text
    hold = place(sup, run_id=run.pk)
    listed = texts(holds_panel(client.get(url)))
    assert in_words(code, "Hold %(number)s") % {"number": hold.pk} in listed
    assert in_words(code, "In force", "hold") in listed
    columns = {in_words(code, text) for text in ("Status", "First day", "Last day")}
    assert {in_words(code, "Hold", "column"), *columns} <= listed


@pytest.mark.django_db
def test_only_supervisors_read_the_list_in_any_language(sup, tech, make_user, read_in):
    for user, status in ((tech, 403), (sup, 200), (make_user("admin", "admin"), 200)):
        assert read_in("fr", user).get(URL).status_code == status
