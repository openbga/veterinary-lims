"""Turnaround and Monthly turnaround in the person's language (core.language): their columns,
filters, due dates and messages are translated, while sections, tests and identifiers stay as the
laboratory entered them. The settings pages and the other lists with a due date are still in
English."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.days import laboratory_today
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
from catalog.models import Section
from core.due import due_state
from turnaround import services
from turnaround.forms import DEADLINE_CHOICES, DEADLINE_NAMES, MonthFilter, WorkFilter

from .scheduling.conftest import *  # noqa: F403
from .scheduling.conftest import __all__ as _lane  # noqa: F401

pytest_plugins = ["accessions.tests.language_fixtures"]

LIST = reverse("turnaround:worklist")
MONTHLY = reverse("turnaround:monthly")
T = "turnaround"


def cells(body):
    return body[body.index("<tbody>") : body.index("</tbody>")]


def test_the_translated_deadlines_are_the_shared_ones():
    """Enter results, still in English, offers the same choices in the same words."""
    with translation.override("en"):
        assert [(value, str(name)) for value, name in DEADLINE_NAMES] == DEADLINE_CHOICES


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_is_worded_in_every_language(code):
    marked = []
    for form in (WorkFilter, MonthFilter):
        for name, field in form.base_fields.items():
            marked += [field.label, field.help_text, getattr(field, "empty_label", "")]
            if name != "section":  # its choices are the laboratory's records
                marked += [label for _value, label in getattr(field, "choices", ())]
    marked = [word for word in marked if word]
    assert len(marked) == 10
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert own != english or (code, english) == ("fr", "Section"), f"{code}: {english!r}"


@pytest.mark.parametrize("code", CHOSEN)
@pytest.mark.parametrize(("days", "kind"), [(-3, "overdue"), (0, "soon"), (4, "soon")])
def test_a_due_dates_pill_keeps_its_number_in_every_language(code, days, kind):
    today = laboratory_today()
    due = today + timedelta(days=days)
    with translation.override("en"):
        english = due_state(due, today=today)
    with translation.override(code):
        own = due_state(due, today=today)
    assert english == (kind, {-3: "Overdue 3 d", 0: "Due today", 4: "Due in 4 d"}[days])
    assert own[0] == kind and own[1] != english[1]
    assert not days or str(abs(days)) in own[1]


@pytest.mark.django_db
def test_both_pages_are_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English pages either changes or is a record. The rows are the same."""
    reader = make_user("due-words", "supervisor")
    received = OrderedTest.objects.earliest("accession__received_at").accession.received_at
    asked = [
        (LIST, {"per_page": 100}),
        (MONTHLY, {}),
        (MONTHLY, {"month": f"{received:%Y-%m}"}),
    ]
    english = [read_in("en", reader).get(url, query) for url, query in asked]
    spanish = [read_in("es", reader).get(url, query) for url, query in asked]
    # The same word in Spanish, a format, the required mark and the Section filter's choices.
    records = {"STAT", "Total", "YYYY-MM", "*", *Section.objects.values_list("name", flat=True)}
    for order in OrderedTest.objects.select_related("accession", "specimen"):
        records |= {
            order.accession.number,
            order.specimen.code,
            order.test_name,
            order.test_code,
        }
    for (url, query), before, after in zip(asked, english, spanish, strict=True):
        tag, body = main_part(before)
        assert "lang=" not in tag and 'lang="' not in body
        tag, own = main_part(after)
        assert 'lang="es"' in tag and 'lang="en"' not in own
        kept = left_in_english(body, own, records)
        assert not kept, f"{url} {query}: still in English {sorted(kept)}"
    rows = [[order.pk for order in page.context["page_obj"]] for page in (english[0], spanish[0])]
    assert rows[0] and rows[0] == rows[1]
    counts = [[dict(row) for row in page.context["rows"]] for page in (english[2], spanish[2])]
    assert counts[0] and counts[0] == counts[1]
    assert "<title>Tiempo de respuesta · " in spanish[0].content.decode()
    assert "<title>Tiempo de respuesta mensual · " in spanish[1].content.decode()


@pytest.fixture
def due(sup, specimen, chem, cbc, titre):
    """An overdue STAT order, one due today and one without a target, on one specimen."""
    accession = specimen.accession
    type(accession).objects.filter(pk=accession.pk).update(
        received_at=accession.received_at - timedelta(days=3)
    )
    services.save_weekdays(actor=sup, weekdays=range(7), expected_revision=0, reason="Every day")
    for test, days in ((chem, 1), (cbc, 3)):
        services.save_target(
            actor=sup, test_code=test.code, business_days=days, expected_revision=0
        )
    (late,) = place(sup, specimen, chem, priority="stat")
    place(sup, specimen, cbc, outside_reason="Asked by the clinic.")
    place(sup, specimen, titre)
    return late


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_each_due_date_target_and_priority_is_worded(make_user, read_in, due, code):
    client = read_in(code, make_user("due-marks", "technologist"))
    page = client.get(LIST)
    late, today, unscheduled = (
        next(row for row in page.context["page_obj"] if row.test_code == test_code)
        for test_code in (due.test_code, "CBC", "TITRE")
    )
    _tag, body = main_part(page)
    drawn = shown(cells(body))
    assert (page.context["today"] - late.due_day).days == 2
    assert today.due_day == page.context["today"] and unscheduled.due_day is None
    for text in (
        in_words(code, "Overdue %(days)d d", "due pill") % {"days": 2},
        in_words(code, "Due today", "due pill"),
        in_words(code, "No due date"),
        in_words(code, "No target", T),
        in_words(code, "Routine", "priority"),
        "STAT",
    ):
        assert text in drawn, text
    with translation.override(code):
        for days in (1, 3):
            counted = translation.ngettext("%(days)s business day", "%(days)s business days", days)
            assert counted % {"days": days} in drawn
    assert ("Overdue 2 d" in drawn) is ("business days" in drawn) is (code == "en")


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(make_user, read_in, code):
    client = read_in(code, make_user("due-states", "technologist"))
    for url, query, wanted in (
        (
            LIST,
            {},
            ("No open orders", "Orders appear after a test has been ordered on a specimen."),
        ),
        (LIST, {"q": "nothing", "deadline": "today"}, ("No open orders match these filters",)),
        (
            MONTHLY,
            {"month": "2020-01"},
            ("No orders for this month", "Choose another receipt month to see its counts."),
        ),
        (LIST, {"deadline": "someday"}, ("All open orders",)),
        (MONTHLY, {"month": "2026-13"}, ("Enter a valid date.",)),
    ):
        page = client.get(url, query)
        body = shown(main_part(page)[1])
        for text in wanted:
            assert in_words(code, text) != text and in_words(code, text) in body, (query, text)


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(make_user, read_in, due):
    client = read_in("ar", make_user("due-rtl", "technologist"))
    page = client.get(LIST)
    tag, body = main_part(page)
    today = f"{page.context['today']:%Y-%m-%d}"
    assert 'lang="ar"' in tag
    assert f'<span class="vr-id-text">{today}</span>' in body
    assert f'<time datetime="{today}">{today}</time>' in body
    assert f"<bdi>{due.test_name}</bdi>" in body and f"<bdi>{due.test.section.name}</bdi>" in body
    _tag, body = main_part(client.get(MONTHLY, {"month": f"{due.accession.received_at:%Y-%m}"}))
    assert f'<span class="vr-id-text">{due.test_code}</span>' in body


@pytest.mark.django_db
def test_the_demonstration_mark_follows_the_identifier(make_user, sup, read_in, add, chem):
    """Outside the identifier's own span, which never wraps: on a phone the mark can take the next
    line instead of running off the card."""
    specimen = add(decision="accepted", is_demonstration=True)
    place(sup, specimen, chem)
    reader = make_user("due-demo", "technologist")
    for code, mark in (("en", "demonstration"), ("fr", "démonstration"), ("ar", "تجريبية")):
        _tag, body = main_part(read_in(code, reader).get(LIST))
        assert f'<span class="vr-id vr-id-wrap">{specimen.code}</span> ({mark})</div>' in body


@pytest.mark.django_db
def test_pages_still_in_english_keep_their_due_dates_and_deadlines_in_english(
    make_user, read_in, due
):
    client = read_in("fr", make_user("due-english", "supervisor"))
    entry = client.get(reverse("results:worklist", args=[due.test.section_id]))
    tag, body = main_part(entry)
    assert 'lang="en"' in tag
    words = texts(body)
    assert {"Overdue 2 d", "Due today", "All open orders", "No target"} <= words
    assert not {"Retard : 2 j", "À rendre aujourd’hui", "Aucun délai fixé"} & words
    tag, body = main_part(client.get(reverse("turnaround:settings")))
    assert 'lang="en"' in tag and "No target" in texts(body)
