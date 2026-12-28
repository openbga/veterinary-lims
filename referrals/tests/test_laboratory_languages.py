"""Referral laboratories and a laboratory's own page in the person's language (core.language): the
columns, filter, statuses, messages, history and what is confirmed after a save are translated,
while names, codes and reasons stay as entered. The form that adds or changes one is in English."""

import html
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
from referrals.forms import LaboratoryFilter
from referrals.models import Laboratory
from referrals.services import save_laboratory

from .conftest import NAME, assign
from .test_referrals import edit

pytest_plugins = ["accessions.tests.language_fixtures"]

URL = reverse("referrals:laboratory-list")
KEPT = "referral laboratory"  # the catalogues' context for a laboratory's name, code and status
SAME = {"Code": {"fr"}, "Status": {"id"}}  # written the same in these languages
REASON = "Contract ended (July)."


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def row_of(page, laboratory):
    body = main_part(page)[1]
    rows = body[body.index("<tbody>") : body.index("</tbody>")].split("</tr>")
    [row] = [row for row in rows if f"<bdi>{laboratory.name}</bdi>" in row]
    return row


def page_of(laboratory):
    return reverse("referrals:laboratory-detail", args=[laboratory.pk])


def notices_of(page):
    return read(main_part(page)[1].split('class="vr-messages"')[1].split('class="vr-facts"')[0])


@pytest.fixture
def retired(sup):
    """Renamed, given a deadline of no days and retired, with one reason."""
    first = save_laboratory(actor=sup, code="old", name="Example Old Laboratory", deadline_days=9)
    return edit(
        sup,
        first,
        name="Example Hill Laboratory",
        deadline_days=0,
        is_active=False,
        reason=REASON,
    )


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_is_worded_in_every_language(code):
    active = LaboratoryFilter.base_fields["active"]
    assert [value for value, _label in active.choices] == ["", "yes", "no"]
    for word in (active.label, *dict(active.choices).values()):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            assert (str(word) == english) is (code in SAME.get(english, ())), f"{code}: {english}"


@pytest.mark.django_db
def test_both_pages_are_in_the_persons_language_with_records_as_entered(
    outside, retired, sup, read_in
):
    """Every text of the English pages either changes or is a record. The rows are the same."""
    records = {NAME, outside.code, retired.name, retired.code, "Example Old Laboratory", REASON}
    records |= {sup.get_full_name(), sup.username, "No"}  # "No" is Spanish too
    for url, words, title in (
        (URL, {"New referral laboratory", "No deadline", "Retired"}, "Laboratorios de referencia"),
        (page_of(retired), {"Edit laboratory", "Laboratory send-outs"}, retired.name),
    ):
        english = read_in("en", sup).get(url)
        tag, body = main_part(english)
        assert "lang=" not in tag and 'lang="' not in body
        assert words <= texts(body)
        spanish = read_in("es", sup).get(url)
        tag, own = main_part(spanish)
        assert 'lang="es"' in tag and 'lang="en"' not in own
        assert f"<title>{title} · " in spanish.content.decode()
        left = left_in_english(body, own, records)
        assert not left, f"{url}: still in English {sorted(left)}"
        if url == URL:
            assert list(english.context["page_obj"]) == list(spanish.context["page_obj"])
            assert len(english.context["page_obj"]) == 2
        else:
            assert f'<a href="{URL}">Laboratorios de referencia</a>' in own


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_deadlines_and_statuses(outside, retired, tech, read_in, code):
    page = read_in(code, tech).get(URL)
    body = main_part(page)[1]
    for text, context in (
        ("Name", KEPT),
        ("Code", KEPT),
        ("Calendar days after shipment", None),
        ("Status", None),
    ):
        assert f'data-vr-col-label="{own_words(code, text, context)}"' in body, text
    assert f'placeholder="{own_words(code, "Name or code")}"' in body
    current, old = texts(row_of(page, outside)), texts(row_of(page, retired))
    active, ended = own_words(code, "Active", KEPT), own_words(code, "Retired", KEPT)
    assert active in current and ended not in current
    assert ended in old and active not in old
    none = own_words(code, "No deadline")
    assert none in current and none not in old
    assert "0" in old  # due on the day it ships, which is not the same as no deadline
    foot = body[body.index("vr-pagination") :]
    assert own_words(code, "laboratories", "list noun") in shown(foot) and 'lang="en"' not in foot


@pytest.mark.django_db
def test_each_status_filters_the_list_in_every_language(outside, retired, tech, read_in):
    for code in ("en", *CHOSEN):
        client = read_in(code, tech)
        for value, text, row in (("yes", "Active", outside), ("no", "Retired", retired)):
            page = client.get(URL, {"active": value})
            assert list(page.context["page_obj"]) == [row], (code, value)
            chips = shown(main_part(page)[1].split('class="vr-chips"')[1].split("</table>")[0])
            assert f"{own_words(code, 'Status')}: {own_words(code, text, KEPT)}" in chips


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(sup, tech, read_in, code):
    adds = (
        "A supervisor can add the laboratories that perform tests for you. "
        "Active laboratories appear when you refer an order."
    )
    refusal = "Correct the highlighted filter above. No laboratories are shown until it is valid."
    client = read_in(code, tech)
    for query, wanted in (
        ({}, ("No referral laboratories yet", adds)),
        ({"q": "nothing"}, ("No laboratories match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"active": "someday"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        assert 'lang="en"' not in body
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)
    # Only someone who may add one is offered it, above the list and in the empty register.
    new = own_words(code, "New referral laboratory")
    assert new not in shown(main_part(client.get(URL))[1])
    assert shown(main_part(read_in(code, sup).get(URL))[1]).count(new) == 2


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_laboratorys_page_and_its_history(outside, retired, sup, read_in, code):
    client = read_in(code, sup)
    body = main_part(client.get(page_of(retired)))[1]
    unavailable = (
        "This laboratory is unavailable for new referrals. "
        "Its existing referrals and deadlines remain in use."
    )
    for text in (unavailable, "Laboratory send-outs", "Edit laboratory", "Referral laboratory"):
        assert own_words(code, text) in shown(body), text
    assert f'{own_words(code, "Code", KEPT)} <span class="vr-id">OLD</span>' in body
    facts = body.split('class="vr-facts"')[1].split("</dl>")[0]
    assert f"<dt>{own_words(code, 'Calendar days after shipment')}</dt><dd>0</dd>" in facts
    history = body[body.index('id="history-heading"') :]
    assert own_words(code, "Laboratory added") in texts(history)
    assert own_words(code, "Laboratory changed") in texts(history)
    rows = [
        [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in history.split("<tbody>")[1].split("</tbody>")[0].split("</tr>")[:-1]
    ]
    assert rows == [
        [own_words(code, "Name", KEPT), "Example Old Laboratory", retired.name],
        [own_words(code, "Calendar days after shipment"), "9", "0"],
        [own_words(code, "Active", KEPT), in_words(code, "Yes"), in_words(code, "No")],
    ]
    who = own_words(code, "by <bdi>%(name)s</bdi>", "history")
    who = who % {"name": sup.get_full_name() or sup.username}
    assert history.count(f'<span class="vr-timeline-actor">{who}</span>') == 2
    assert f"<bdi>{REASON}</bdi>" in history
    current = main_part(client.get(page_of(outside)))[1]
    assert f"<dd>{own_words(code, 'No deadline')}</dd>" in current
    assert own_words(code, unavailable) not in shown(current)


@pytest.mark.django_db
def test_a_register_entry_without_events_says_so(tech, read_in):
    row = Laboratory.objects.create(code="BARE", name="Example Bare Laboratory")
    for code in CHOSEN:
        body = shown(main_part(read_in(code, tech).get(page_of(row)))[1])
        for text in (
            "No recorded changes",
            "Changes to this laboratory appear here with their reasons.",
        ):
            assert own_words(code, text) in body, (code, text)


@pytest.mark.django_db
def test_a_cleared_deadline_reads_in_the_readers_language(sup, retired, read_in):
    edit(sup, retired, deadline_days=None, is_active=False, reason="No agreed time.")
    body = main_part(read_in("fr", sup).get(page_of(retired)))[1]
    assert '<del class="vr-prior">0</del></td><td>Aucun délai</td>' in body


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(sup, read_in):
    name = "<b>Example</b> North (2)"
    row = save_laboratory(actor=sup, code="n-2", name=name, deadline_days=3)
    safe = "&lt;b&gt;Example&lt;/b&gt; North (2)"
    client = read_in("ar", sup)
    tag, body = main_part(client.get(URL))
    assert 'lang="ar"' in tag and f"<bdi>{safe}</bdi></a></th>" in body
    assert '<td class="vr-id">N-2</td>' in body
    body = main_part(client.get(page_of(row)))[1]
    apart = f'<span class="vr-id-text">{safe}</span>'
    assert f'<h1 class="vr-page-title">{apart}</h1>' in body
    assert f'aria-current="page">{apart}</li>' in body
    assert f"<dd><bdi>{safe}</bdi></dd>" in body
    assert "<b>Example" not in body


@pytest.mark.django_db
def test_a_saved_laboratory_is_confirmed_in_the_persons_language(sup, read_in):
    for number, code in enumerate(("en", *CHOSEN)):
        client = read_in(code, sup)
        name = f"Example <{number}>"
        given = {"code": f"EX{number}", "name": name, "deadline_days": 2}
        page = client.post(reverse("referrals:laboratory-create"), given, follow=True)
        made = Laboratory.objects.get(code=f"EX{number}")
        assert page.redirect_chain == [(page_of(made), 302)]
        added = own_words(code, "{laboratory} added.").format(laboratory=name)
        assert added in notices_of(page), code
        assert f"<bdi>Example &lt;{number}&gt;</bdi>" in main_part(page)[1].split("vr-facts")[0]
        given = {"expected_revision": made.revision, "name": name, "is_active": "on"}
        change = reverse("referrals:laboratory-edit", args=[made.pk])
        page = client.post(change, {**given, "reason": "No agreed time."}, follow=True)
        assert own_words(code, "Changes recorded with their reason.") in notices_of(page), code


@pytest.mark.django_db
def test_the_form_stays_in_english_and_says_so(sup, outside, read_in):
    client = read_in("fr", sup)
    for url, wanted in (
        (reverse("referrals:laboratory-create"), {"New referral laboratory", "Create laboratory"}),
        (reverse("referrals:laboratory-edit", args=[outside.pk]), {"Active", "Save changes"}),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and wanted <= texts(body), url


@pytest.mark.django_db
def test_an_orders_referral_and_its_history_stay_in_english(cs, second, outside, read_in):
    assign(cs, second, outside)
    page = read_in("fr", cs).get(reverse("referrals:detail", args=[second.pk]))
    tag, body = main_part(page)
    history = body[body.index('id="history-heading"') :]
    who = f"by {cs.get_full_name() or cs.username}"
    assert 'lang="en"' in tag and "Order referred · revision 1" in texts(history)
    assert f'<span class="vr-timeline-actor">{who}</span>' in history


@pytest.mark.django_db
def test_who_reads_and_who_changes_the_register_in_any_language(
    outside, sup, cs, tech, clinic, make_user, read_in
):
    change = reverse("referrals:laboratory-edit", args=[outside.pk])
    for user, keeps in ((sup, True), (cs, False), (tech, False)):
        client = read_in("fr", user)
        listed, page = client.get(URL), client.get(page_of(outside))
        assert listed.status_code == page.status_code == 200
        assert (reverse("referrals:laboratory-create") in main_part(listed)[1]) is keeps
        assert (change in main_part(page)[1]) is keeps
        assert client.get(change).status_code == (200 if keeps else 403)
    client = read_in("fr", make_user("viewer", client=clinic))
    assert client.get(URL).status_code == client.get(page_of(outside)).status_code == 403
