"""The Runs list in the person's language (core.language): its columns, filters, decisions and
messages are translated, while run numbers, tests, instruments and names stay as recorded. A run's
own page, New run and Control materials are still in English."""

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_today
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from runs.forms import AWAITING, UNDECIDED, RunFilter
from runs.models import Decision, Run

from .conftest import add_ctrl, add_material, decide, line_id, new_run, record

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("runs:list")
STANDS = "run decision"  # the catalogues' context for where a run stands
# Written the same in these languages.
SAME = {"Instrument": {"fr"}, "Operator": {"id"}, "Run": {"id"}}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def row_of(page, run):
    """The list's row of `run`, with its markup."""
    body = main_part(page)[1]
    rows = body[body.index("<tbody>") : body.index("</tbody>")].split("</tr>")
    [row] = [row for row in rows if f">{run.number}</a>" in row]
    return row


@pytest.fixture
def every_state(tech, second, order, panel, material):
    """A run of each kind the Decision column tells apart, by its words; `tech` operates them."""
    runs = {"Nothing recorded": new_run(tech, panel)}
    for words in ("Waiting for acceptance", "Accepted", "Rejected"):
        run = runs[words] = new_run(tech, panel, gather=False)
        control = add_material(tech, run, material)
        values = {"ALB": "31.2", "GLU": "5"}
        given = {(control.pk, line_id(panel, code)): value for code, value in values.items()}
        record(tech, run, given)
    decide(second, runs["Accepted"], Decision.ACCEPTED)
    decide(second, runs["Rejected"], Decision.REJECTED, "The control clotted.")
    return runs


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_is_worded_in_every_language(code):
    test, decision = RunFilter.base_fields["test"], RunFilter.base_fields["decision"]
    values = ["", AWAITING, UNDECIDED, *Decision.values]
    assert [value for value, _label in decision.choices] == values
    marked = [test.label, test.empty_label, decision.label]
    marked += [label for _value, label in decision.choices]
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            assert str(word) != english, f"{code}: {english!r}"


def test_a_decision_reads_in_english_as_its_label():
    named = dict(RunFilter.base_fields["decision"].choices)
    with translation.override("en"):
        assert {value: str(named[value]) for value in Decision} == dict(Decision.choices)


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_recorded(every_state, tech, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    english = read_in("en", tech).get(URL)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert {"Set-up day", "Control materials", "New run", *every_state} <= texts(body)
    spanish = read_in("es", tech).get(URL)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Series analíticas · " in spanish.content.decode()
    run = every_state["Accepted"]
    records = {row.number for row in every_state.values()}
    records |= {run.test.code, run.test.name, run.instrument}
    records.add(tech.get_full_name() or tech.username)
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    assert len(english.context["page_obj"]) == 4
    assert list(english.context["page_obj"]) == list(spanish.context["page_obj"])


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_actions_and_decisions(every_state, tech, read_in, code):
    page = read_in(code, tech).get(URL)
    body = main_part(page)[1]
    for text, context in (
        ("Run", "laboratory run"),
        ("Test", None),
        ("Set-up day", None),
        ("Instrument", None),
        ("Operator", "laboratory run"),
        ("Orders", None),
        ("Controls", "laboratory run"),
        ("Decision", None),
    ):
        assert f'data-vr-col-label="{own_words(code, text, context)}"' in body, text
    for text in ("Runs", "Control materials", "New run"):
        assert own_words(code, text) in texts(body), text
    searched = own_words(code, "Run, test, instrument or operator")
    assert f'placeholder="{searched}"' in body
    for words, run in every_state.items():
        others = {own_words(code, other, STANDS) for other in every_state if other != words}
        found = texts(row_of(page, run))
        assert own_words(code, words, STANDS) in found and not others & found, words


@pytest.mark.django_db
def test_each_decision_filters_the_list_in_every_language(every_state, second, read_in):
    waiting, nothing = every_state["Waiting for acceptance"], every_state["Nothing recorded"]
    wanted = (
        (AWAITING, "Waiting for your acceptance", None, {waiting}),
        (UNDECIDED, "Not decided", STANDS, {waiting, nothing}),
        (Decision.ACCEPTED, "Accepted", STANDS, {every_state["Accepted"]}),
        (Decision.REJECTED, "Rejected", STANDS, {every_state["Rejected"]}),
    )
    for code in ("en", *CHOSEN):
        client = read_in(code, second)
        for value, text, context, runs in wanted:
            page = client.get(URL, {"decision": value})
            assert set(page.context["page_obj"]) == runs, (code, value)
            chips = shown(main_part(page)[1].split('class="vr-chips"')[1].split("</table>")[0])
            words = own_words(code, text, context)
            assert f"{own_words(code, 'Decision')}: {words}" in chips, (code, value)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(tech, read_in, code):
    client = read_in(code, tech)
    gathers = (
        "A run gathers the open orders of one test for a set-up day. Choose New run to set one up."
    )
    # The sentence names the button as the button is worded.
    assert own_words(code, "New run") in own_words(code, gathers)
    refusal = "Correct the highlighted filter above. No runs are shown until it is valid."
    for query, wanted in (
        ({}, ("No runs yet", gathers)),
        ({"q": "nothing"}, ("No runs match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"decision": "someday"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        assert 'lang="en"' not in body
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_footer_counts_runs_in_words(tech, order, panel, read_in, code):
    new_run(tech, panel)
    body = main_part(read_in(code, tech).get(URL))[1]
    foot = body[body.index("vr-pagination") :]
    assert in_words(code, "runs", "list noun") in shown(foot) and 'lang="en"' not in foot
    # Indonesian says "run" for one and for many.
    assert (in_words(code, "runs", "list noun") == "run") is (code == "id")


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(tech, order, panel, read_in):
    run = new_run(tech, panel, instrument="<b>Reader</b> 7 (B)")
    add_ctrl(tech, run)
    page = read_in("ar", tech).get(URL)
    assert 'lang="ar"' in main_part(page)[0]
    row = row_of(page, run)
    code = f'<span class="vr-id vr-muted">{panel.code}</span>'
    assert f"<td><div><bdi>{panel.name}</bdi> {code}</div></td>" in row
    assert "<td><bdi>&lt;b&gt;Reader&lt;/b&gt; 7 (B)</bdi></td>" in row
    assert f"<td><bdi>{tech.get_full_name() or tech.username}</bdi></td>" in row
    day = laboratory_today().isoformat()
    assert f'<time datetime="{day}"><span class="vr-nowrap">{day}</span></time>' in row
    assert row.count('<td class="text-end">1</td>') == 2  # one order, one control


@pytest.mark.django_db
def test_the_pages_it_opens_stay_in_english(every_state, tech, read_in):
    client = read_in("fr", tech)
    for words, run in every_state.items():
        tag, body = main_part(client.get(reverse("runs:detail", args=[run.pk])))
        assert 'lang="en"' in tag and words in texts(body), words
        assert in_words("fr", words, STANDS) not in texts(body), words
    for name, wanted in (
        ("runs:create", {"Set-up day", "Set up run"}),
        ("runs:materials", {"Material", "Ranges"}),
    ):
        tag, body = main_part(client.get(reverse(name)))
        assert 'lang="en"' in tag and wanted <= texts(body), name


@pytest.mark.django_db
def test_who_reads_the_list_and_who_starts_a_run_in_any_language(
    tech, order, panel, clinic, make_user, read_in
):
    new_run(tech, panel)
    desk, portal = make_user("desk", "client_services"), make_user("portal", client=clinic)
    for user, starts in ((tech, True), (desk, False)):
        page = read_in("fr", user).get(URL)
        assert page.status_code == 200 and len(page.context["page_obj"]) == Run.objects.count()
        assert (in_words("fr", "New run") in texts(main_part(page)[1])) is starts
    assert read_in("fr", portal).get(URL).status_code in (403, 404)
