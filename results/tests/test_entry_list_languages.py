"""Result entry and a section's list in the person's language (core.language): their counts,
columns, filters, due dates, progress, next steps and messages are translated, while sections,
animals, species, tests and identifiers stay as entered. Enter results, Mark complete and an
order's results page are still in English."""

import html
import re

import pytest
from django.template import Context, Template
from django.urls import reverse
from django.utils import translation

from accessions.orders import order_panel
from accessions.specimen_models import Specimen
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import place
from accessions.tests.order_fixtures import shown as revision_numbers
from accessions.wording import worded_age
from accounts.models import User
from catalog.models import Section
from catalog.panels import create_panel
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
from results.forms import EntryWorklistFilter
from results.review_selectors import returned_url
from results.tests.conftest import enter, review
from turnaround import services as turnaround

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

INDEX = reverse("results:worklists")
DONE = {code: ("not done", "Example reason") for code in ("ALB", "GLU", "RATIO", "HW", "NOTE")}
EVERY = ["en", *CHOSEN]


def section_list(section):
    return reverse("results:worklist", args=[section.pk])


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return own


def cells(page):
    body = main_part(page)[1]
    return body[body.index("<tbody>") : body.index("</tbody>")]


def row_of(page, order):
    """The list's row of `order`, with its markup."""
    link = f'href="{reverse("results:order", args=[order.pk])}"'
    [row] = [row for row in cells(page).split("</tr>") if link in row]
    return row


def links_to(address, markup):
    return re.findall(rf'<a [^>]*href="{re.escape(address)}".*?</a>', markup, flags=re.S)


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


@pytest.fixture
def work(sup, tech, order, panel, add):
    """Two orders due today: `ready`, with every line entered, and `started`, with one."""
    turnaround.save_weekdays(actor=sup, weekdays=range(7), expected_revision=0, reason="Every day")
    turnaround.save_target(actor=sup, test_code=panel.code, business_days=0, expected_revision=0)
    enter(tech, order, DONE)
    (started,) = place(tech, add(decision="accepted"), panel)
    enter(tech, started, {"ALB": "31.5"})
    return {"ready": order, "started": started}


@pytest.fixture
def send_back(complete_order_of, reviewer):
    """`order` completed by `actor` (the technologist by default) and returned to them."""

    def run(order, actor=None):
        review(
            reviewer, complete_order_of(order, actor), "returned", "Synthetic reason: check ALB."
        )
        return order

    return run


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    fields = EntryWorklistFilter.base_fields
    values = {
        name: [value for value, _name in fields[name].choices] for name in fields if name != "q"
    }
    assert values == {
        "priority": ["", "stat", "routine"],
        "deadline": ["", "overdue", "today", "unscheduled"],
        "progress": ["", "none", "some", "ready"],
    }
    marked = []
    for field in fields.values():
        marked += [field.label, *(label for _value, label in getattr(field, "choices", ()))]
    assert len(marked) == 15
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        if (code, english) != ("fr", "Routine"):  # the same word in French
            assert (own == english) is (english == "STAT"), f"{code}: {english!r}"


@pytest.mark.django_db
def test_both_pages_are_in_the_persons_language_with_records_as_entered(seeded, read_in):
    """Every text of the English pages either changes or is a record. The rows are the same."""
    reader = User.objects.get(username="demo_technologist")
    sections = list(Section.objects.filter(is_active=True))
    urls = [INDEX, *(section_list(section) for section in sections)]
    english = {url: read_in("en", reader).get(url, {"per_page": 100}) for url in urls}
    spanish = {url: read_in("es", reader).get(url, {"per_page": 100}) for url in urls}
    listed = 0
    for url in urls:
        records = {"STAT", *(section.name for section in Section.objects.all())}
        if url != INDEX:
            rows = list(english[url].context["page_obj"])
            assert rows == list(spanish[url].context["page_obj"])
            listed += len(rows)
            for order in rows:
                specimen, subject = order.specimen, order.specimen.subject
                records |= {
                    order.accession.number,
                    order.test_name,
                    order.test_code,
                    specimen.code,
                    specimen.specimen_type.name,
                    subject.label,
                    subject.number,
                    subject.species_name,
                    subject.breed_shown,
                    f"({order.days_waiting} d)",  # días
                }
        tag, body = main_part(english[url])
        assert "lang=" not in tag and 'lang="' not in body
        tag, own = main_part(spanish[url])
        assert 'lang="es"' in tag and 'lang="en"' not in own
        kept = left_in_english(body, own, records)
        assert not kept, f"{url}: still in English {sorted(kept)}"
    assert listed
    assert "<title>Entrada de resultados · " in spanish[INDEX].content.decode()
    named = f"<title>Entrada de resultados: {sections[0].name} · "
    assert named in spanish[urls[1]].content.decode()
    # An order sent out waits for its report, in every language.
    [referred] = {url for url in urls[1:] if "Awaiting report" in texts(main_part(english[url])[1])}
    for code in CHOSEN:
        body = main_part(read_in(code, reader).get(referred))[1]
        assert own_words(code, "Awaiting report") in texts(body), code


@pytest.mark.django_db
@pytest.mark.parametrize("code", EVERY)
def test_each_row_words_its_state_and_next_step(work, tech, clinpath, read_in, code):
    page = read_in(code, tech).get(section_list(clinpath))
    assert [row.pk for row in page.context["page_obj"]] == [
        work["ready"].pk,
        work["started"].pk,
    ]
    ready, started = (row_of(page, work[name]) for name in ("ready", "started"))
    of = own_words(code, "%(done)s of %(total)s", "progress")
    done = own_words(code, "Ready to complete")
    on = own_words(code, "%(test)s on %(specimen)s")
    for row, order, entered, step, address in (
        (ready, work["ready"], 5, "Mark complete", "results:complete"),
        (started, work["started"], 1, "Enter results", "results:enter"),
    ):
        assert of % {"done": entered, "total": 5} in texts(row)
        assert (done in texts(row)) is (entered == 5)
        assert own_words(code, "Due today", "due pill") in texts(row)
        waited = in_words(code, "(%(days)s d)", "since receipt") % {"days": 0}
        assert waited in texts(row)
        assert in_words(code, "Routine", "priority") in texts(row)
        subject = order.specimen.subject
        assert own_words(code, "Castrated male", "animal sex") in texts(row)
        with translation.override(code):
            assert worded_age(subject.age) in texts(row)
        [link] = links_to(reverse(address, args=[order.pk]), row)
        what = on % {"test": order.test_code, "specimen": order.specimen.code}
        assert read(link) == f"{own_words(code, step)}: {what}"


@pytest.mark.django_db
@pytest.mark.parametrize("code", EVERY)
def test_an_account_without_a_grant_is_told_so(order, make_user, clinpath, read_in, code):
    page = read_in(code, make_user("no-grant", "technologist")).get(section_list(clinpath))
    assert own_words(code, "Not authorized") in texts(row_of(page, order))
    assert own_words(code, "No due date") in texts(row_of(page, order))
    page = read_in(code, make_user("desk", "client_services")).get(section_list(clinpath))
    assert own_words(code, "Not authorized") not in texts(row_of(page, order))
    assert 'data-vr-col="actions"' not in main_part(page)[1]


@pytest.mark.django_db
@pytest.mark.parametrize("code", EVERY)
def test_the_counts_above_the_list_are_worded(work, tech, clinpath, read_in, code):
    client = read_in(code, tech)
    page = client.get(section_list(clinpath))
    body = main_part(page)[1]
    name = own_words(code, "Open orders by deadline and progress")
    chips = body.split(f'<nav class="vr-count-chips" aria-label="{name}">')[1].split("</nav>")[0]
    noun = own_words(code, "orders", "list noun")
    for query, text, context, count in (
        ("deadline=overdue", "Overdue", None, 0),
        ("deadline=today", "Due today", None, 2),
        ("progress=ready", "Ready to complete", "entry progress", 1),
    ):
        [chip] = links_to(f"{section_list(clinpath)}?{query}", chips)
        assert own_words(code, text, context) in texts(chip)
        assert read(chip).endswith(f"{count} {noun}")
        # The chip and the filter it sets say the same.
        followed = client.get(f"{section_list(clinpath)}?{query}")
        assert followed.context["page_obj"].paginator.count == count
        chosen = re.search(
            rf'<option value="{query.split("=")[1]}" selected[^>]*>([^<]+)<', main_part(followed)[1]
        )
        assert html.unescape(chosen[1]) == own_words(code, text, context)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(tech, clinpath, read_in, code):
    client = read_in(code, tech)
    invalid = "Correct the highlighted filter above. No orders are hidden by an invalid filter."
    placed = (
        "Orders of this section's tests appear here when they are placed, and leave when they are "
        "complete or cancelled."
    )
    for query, wanted in (
        ({}, ("Nothing to enter", placed)),
        ({"q": "nothing"}, ("No open orders match these filters",)),
        ({"progress": "half"}, (invalid,)),
        ({"deadline": "someday"}, (invalid,)),
    ):
        body = shown(main_part(client.get(section_list(clinpath), query))[1])
        for text in wanted:
            assert own_words(code, text) in body, (query, text)


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_result_entry_before_the_first_section(make_user, read_in, code):
    assert not Section.objects.exists()
    page = read_in(code, make_user("no-sections", "billing")).get(INDEX)
    tag, body = main_part(page)
    assert f'lang="{code}"' in tag
    for text in (
        "No sections yet",
        "A supervisor adds the laboratory's sections in the catalog; each section gets a list "
        "here.",
    ):
        assert own_words(code, text) in shown(body)


@pytest.mark.django_db
@pytest.mark.parametrize("code", EVERY)
def test_the_line_about_returned_orders(
    order, send_back, tech, panel, add, make_user, make_result_user, read_in, code
):
    """None returned, one and then two, for the entrant and for someone who entered nothing; then
    a third, returned to another entrant, which tells the two counts apart."""

    def line(user):
        body = main_part(read_in(code, user).get(INDEX))[1]
        said = body.split('<p class="mb-3">')[1].split("</p>")[0]
        links = re.findall(r'<a href="([^"]+)">(.*?)</a>', said)
        return read(said), [(html.unescape(url), read(text)) for url, text in links]

    other = make_user("other", "technologist")
    said, links = line(tech)
    assert links == [(returned_url(), own_words(code, "Returned results"))]
    assert (said == "No results are returned to an entrant: Returned results.") is (code == "en")
    for count in (1, 2):
        send_back(order if count == 1 else place(tech, add(decision="accepted"), panel)[0])
        said, links = line(tech)
        assert [url for url, _text in links] == [returned_url(), returned_url(mine=True)]
        assert all(str(count) in text for _url, text in links), links
        brief, links = line(other)
        assert [url for url, _text in links] == [returned_url()]
        assert str(count) in links[0][1]
        s = "s" if count == 2 else ""
        assert (
            brief == f"Returned results: {count} order{s} a reviewer returned to the entrant."
        ) is (code == "en")
        assert (
            said == f"Returned results: {count} order{s} a reviewer returned to the entrant, "
            f"{count} returned to you."
        ) is (code == "en")
    entrant = make_result_user("another-entrant", "technologist")
    send_back(place(tech, add(decision="accepted"), panel)[0], entrant)
    for user, own in ((tech, 2), (entrant, 1)):
        links = line(user)[1]
        assert [re.findall(r"\d+", text) for _url, text in links] == [["3"], [str(own)]], links


@pytest.mark.django_db
def test_a_retired_section_with_open_orders_says_so(order, tech, clinpath, read_in):
    Section.objects.filter(pk=clinpath.pk).update(is_active=False)
    _tag, body = main_part(read_in("fr", tech).get(INDEX))
    assert f"<bdi>{clinpath.name}</bdi></a> <span" in body
    assert "(retirée)" in body and "(retired)" not in body


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(
    order, tech, cs, sup, receive, add, farm, site, dog, sources, panel, clinpath, read_in
):
    """An animal, a group and a pool."""
    herd = group_specimen(cs, receive, add, farm, site, dog)
    place(tech, herd, panel)
    pooled_order(cs, sup, sources, panel)
    client = read_in("ar", tech)
    url = section_list(clinpath)
    page = client.get(url, {"q": order.accession.number})
    tag, body = main_part(page)
    assert 'lang="ar"' in tag
    section = f'<span class="vr-id-text">{clinpath.name}</span>'
    assert f"إدخال النتائج: {section}</h1>" in body
    assert f'aria-current="page">{section}</li>' in body
    assert f'<a href="{INDEX}">إدخال النتائج</a>' in body
    row = row_of(page, order)
    subject = order.specimen.subject
    number = f'<span class="vr-id vr-muted">{subject.number}</span>'
    assert f"<bdi>{html.escape(subject.label)}</bdi> {number}" in row
    assert '<li class="vr-signalment-species" dir="auto">Dog</li>' in row
    assert f"<bdi>{order.test_name}</bdi>" in row
    assert f'<bdi class="vr-muted">{order.specimen.specimen_type.name}</bdi>' in row

    group = cells(client.get(url, {"q": GROUP_NAME}))
    assert f"<bdi>{herd.subject.number} {GROUP_NAME}</bdi>" in group
    assert 'dir="auto">Dog</li><li>حظيرة</li></ul>' in group

    pool = cells(client.get(url, {"q": POOL}))
    assert f'عينة مجمَّعة <span class="vr-id-text">{POOL}</span>' in pool
    assert 'dir="auto">Dog</li></ul>' in pool


@pytest.mark.django_db
def test_a_demonstration_specimen_and_a_panel_are_named(sup, tech, add, panel, clinpath, read_in):
    """The mark is outside the identifier's own span, which never wraps: on a phone it can take
    the next line instead of running off the card."""
    specimen = add(decision="accepted", is_demonstration=True)
    made = create_panel(actor=sup, code="SCREEN", name="Screening panel", tests=[panel])
    order_panel(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        panel=made,
        panel_revision_shown=made.current_revision.number,
        revisions_shown=revision_numbers(panel),
    )
    for code, mark in (("en", "demonstration"), ("fr", "démonstration"), ("ar", "تجريبية")):
        row = cells(read_in(code, tech).get(section_list(clinpath)))
        assert f'<span class="vr-id vr-id-wrap">{specimen.code}</span> ({mark}) <bdi' in row
        assert f'{in_words(code, "Panel")} <span class="vr-id">SCREEN</span>' in row


@pytest.mark.django_db
def test_the_pages_a_row_opens_are_still_in_english(work, tech, read_in):
    client = read_in("fr", tech)
    for name, order, word in (
        ("results:order", work["ready"], "Mark complete"),
        ("results:enter", work["started"], "Save results"),
        ("results:complete", work["ready"], "Mark complete"),
    ):
        tag, body = main_part(client.get(reverse(name, args=[order.pk])))
        assert 'lang="en"' in tag and word in texts(body), name


def test_the_progress_figures_are_english_unless_the_page_is_translated():
    with translation.override("fr"):
        drawn = [
            Template("{% load ui %}{% progress done=1 total=3 " + given + "%}").render(Context())
            for given in ("", "translated=True ")
        ]
    assert ">1 of 3</span>" in drawn[0] and ">1 sur 3</span>" in drawn[1]
