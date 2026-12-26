"""Pathology cases in the person's language (core.language): its columns, filters, statuses, due
dates, signalment tags and messages are translated, while people, organizations, animals, species,
breeds, tests and identifiers stay as entered. A case's own page and its forms, and the tags on
pages that are not translated, are still in English."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone, translation

from accessions.models import Accession
from accessions.order_models import OPEN_STATUSES, OrderedTest, OrderStatus
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import place
from accessions.wording import GROUP_KIND_NAMES, OPEN_CASE_NAMES, SEX_NAMES, worded_age
from animals.models import GroupKind
from animals.vocabulary import Age, Sex
from core.models import UserPreference
from reports.tests import test_necropsy_cases as cases
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
from results.pathology_assignments import assign_case, assignment_claim, set_preliminary_deadline
from results.pathology_forms import PathologyFilter
from results.tests import test_narrative

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

body_type = cases.body_type
body = cases.body
body_order = cases.body_order
case = cases.case
approved = cases.approved
pathology = test_narrative.pathology
waiting = test_narrative.waiting

LIST = reverse("results:pathology-cases")


def cells(page):
    _tag, body = main_part(page)
    return body[body.index("<tbody>") : body.index("</tbody>")]


def assign(sup, order, pathologist):
    order = OrderedTest.objects.get(pk=order.pk)
    return assign_case(
        actor=sup,
        order_id=order.pk,
        shown=assignment_claim(sup, order, None),
        pathologist_id=pathologist.pk,
    )


def test_every_name_covers_its_choices_in_the_same_english_words():
    assert set(OPEN_CASE_NAMES) == {*OPEN_STATUSES, OrderStatus.COMPLETE}
    assert set(SEX_NAMES) == set(Sex) and set(GROUP_KIND_NAMES) == set(GroupKind)
    with translation.override("en"):
        for names in (OPEN_CASE_NAMES, GROUP_KIND_NAMES):
            assert all(str(name) == value.label for value, name in names.items())
        assert {str(name) for name in SEX_NAMES.values()} == {
            "Sex unknown",
            *(sex.label for sex in Sex if sex != Sex.UNKNOWN),
        }


@pytest.mark.parametrize("estimated", [False, True])
def test_an_age_reads_in_english_as_the_accession_words_it(estimated):
    with translation.override("en"):
        for days in (0, 1, 2, 13, 14, 60, 61, 90, 729, 730, 731, 1461, 5000):
            age = Age(Decimal(days), estimated)
            assert worded_age(age) == age.describe(), days


@pytest.mark.parametrize("code", CHOSEN)
def test_an_age_keeps_its_number_and_estimate_in_every_language(code):
    with translation.override(code):
        for days, count in ((5, 5), (21, 3), (150, 4), (3000, 8)):
            exact, about = (
                worded_age(Age(Decimal(days), estimated)) for estimated in (False, True)
            )
            assert str(count) in exact and exact in about and about != exact
            assert exact != Age(Decimal(days), False).describe()


def test_arabic_words_an_age_of_one_or_two_without_a_number():
    with translation.override("ar"):
        ages = [worded_age(Age(Decimal(days), False)) for days in (1, 2, 14, 61, 731)]
    assert ages == ["يوم واحد", "يومان", "أسبوعان", "شهران", "سنتان"]


@pytest.mark.parametrize("code", CHOSEN)
def test_every_filter_and_tag_is_worded_in_every_language(code):
    marked = [*OPEN_CASE_NAMES.values(), *SEX_NAMES.values(), *GROUP_KIND_NAMES.values()]
    for field in PathologyFilter.base_fields.values():
        marked += [field.label, *(label for _value, label in getattr(field, "choices", ()))]
    assert len(marked) == 14 + 18
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        # The same word in French, or in French and Indonesian.
        same = english == "STAT" or (code, english) in {
            ("fr", "Routine"),
            ("fr", "Lot"),
            ("id", "Lot"),
        }
        assert (own == english) is same, f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_page_is_in_the_persons_language_with_records_as_entered(make_user, seeded, read_in):
    """Every text of the English page either changes or is a record. The rows are the same."""
    reader = make_user("case-words", "supervisor", "pathologist")
    english = read_in("en", reader).get(LIST, {"per_page": 100})
    spanish = read_in("es", reader).get(LIST, {"per_page": 100})
    rows = [[order.pk for order in page.context["page_obj"]] for page in (english, spanish)]
    assert rows[0] and rows[0] == rows[1]
    records = {"STAT"}
    for order in english.context["page_obj"]:
        accession, subject = order.accession, order.specimen.subject
        records |= {
            accession.number,
            accession.submitter.name,
            accession.owner_shown,
            order.specimen.code,
            f"· {order.test_name} · {order.specimen.code}",
            order.test_name,
            order.pathologist_name,
            subject.label,
            subject.number,
            subject.species_name,
            subject.breed_shown,
        }
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    kept = left_in_english(body, own, records)
    assert not kept, f"still in English {sorted(kept)}"
    assert "<title>Casos de patología · " in spanish.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_unmatched_and_refused_states(make_user, read_in, code):
    client = read_in(code, make_user("case-states", "supervisor"))
    for query, wanted in (
        (
            {},
            (
                "No open pathology cases",
                "Open narrative and necropsy orders appear here.",
                "Preliminary report deadline",
            ),
        ),
        (
            {"q": "nothing", "queue": "unassigned"},
            ("No cases match these filters", "Cases nobody has taken"),
        ),
        (
            {"queue": "someday"},
            ("Correct the highlighted filters to see matching cases.",),
        ),
    ):
        body = shown(main_part(client.get(LIST, query))[1])
        for text in wanted:
            assert in_words(code, text) != text and in_words(code, text) in body, (query, text)


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", "es", "ar", "zh-hans"])
def test_each_status_assignee_and_tag_is_worded(
    approved, waiting, sup, tech, reviewer, make_user, read_in, client, monkeypatch, code
):
    """A complete order nobody has taken, and a necropsy case whose findings are signed, assigned to
    a person who is no longer a pathologist; then the same case with its summary signed."""
    former = make_user("former-reader", "pathologist")
    assign(sup, approved.order, former)
    former.groups.set([Group.objects.get(name="technologist")])
    Accession.objects.filter(pk=waiting.accession_id).update(owner_name="Example Owner")
    page = read_in(code, reviewer).get(LIST)
    assert {order.pk for order in page.context["page_obj"]} == {waiting.pk, approved.order_id}
    drawn = shown(cells(page))
    subject = waiting.specimen.subject
    with translation.override(code):
        age, sex = worded_age(subject.age), str(SEX_NAMES[subject.sex])
    for text in (
        in_words(code, "Complete", "order status"),
        in_words(code, "Gross findings signed", "case status"),
        in_words(code, "Unassigned", "pathologist"),
        in_words(code, "(no longer eligible)", "pathologist"),
        in_words(code, "No due date"),
        sex,
        age,
        "Example Owner",
        "former-reader",
        "Beagle",
    ):
        assert text in drawn, text
    assert ("Owner Example Owner" in drawn) is ("Gross findings signed" in drawn) is (code == "en")

    cases.draft(tech, approved)
    cases.sign(client, approved, reviewer)
    set_preliminary_deadline(actor=sup, expected_number=0, hours=1)
    later = approved.first_recorded_at + timedelta(hours=2)
    monkeypatch.setattr(timezone, "now", lambda: later)
    page = read_in(code, reviewer).get(LIST, {"queue": "preliminary"})
    assert [order.pk for order in page.context["page_obj"]] == [approved.order_id]
    assert in_words(code, "Summary signed", "case status") in shown(cells(page))


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(
    pathology, pathologist, tech, sup, cs, receive, add, farm, site, dog, sources, read_in
):
    """An animal with an owner, a group and a pool."""
    Accession.objects.filter(pk=pathology.accession_id).update(owner=farm)
    herd = group_specimen(cs, receive, add, farm, site, dog)
    place(tech, herd, pathology.test)
    pooled_order(cs, sup, sources, pathology.test)
    client = read_in("ar", pathologist)
    tag = main_part(client.get(LIST))[0]
    assert 'lang="ar"' in tag

    animal = cells(client.get(LIST, {"q": pathology.accession.number}))
    subject = pathology.specimen.subject
    assert f"<bdi>{pathology.accession.submitter.name}</bdi> · المالك: <bdi>{farm.name}" in animal
    assert f"<bdi>{subject.label}</bdi> <span" in animal
    assert f"<bdi>{pathology.test_name}</bdi>" in animal
    assert '<li class="vr-signalment-species" dir="auto">Dog</li><li dir="auto">Beagle' in animal

    group = cells(client.get(LIST, {"q": GROUP_NAME}))
    assert f"<bdi>{herd.subject.number} {GROUP_NAME}</bdi>" in group
    assert 'dir="auto">Dog</li><li>حظيرة</li></ul>' in group

    pool = cells(client.get(LIST, {"q": POOL}))
    assert f'عينة مجمَّعة <span class="vr-id-text">{POOL}</span>' in pool
    assert 'dir="auto">Dog</li></ul>' in pool


@pytest.mark.django_db
def test_the_demonstration_mark_follows_the_identifier(seeded, make_user, read_in):
    """Outside the identifier's own span, which never wraps: on a phone the mark can take the next
    line instead of running off the card."""
    reader = make_user("case-demo", "pathologist")
    for code, mark in (("en", "demonstration"), ("fr", "démonstration"), ("ar", "تجريبية")):
        page = read_in(code, reader).get(LIST)
        specimen = page.context["page_obj"][0].specimen
        assert specimen.is_demonstration
        assert f'<span class="vr-id vr-id-wrap">{specimen.code}</span> ({mark})</span>' in cells(
            page
        )


@pytest.mark.django_db
def test_the_pages_a_case_opens_are_still_in_english(approved, pathology, sup, read_in):
    client = read_in("fr", sup)
    assert UserPreference.objects.filter(user=sup, value="fr").exists()
    subject = pathology.specimen.subject
    for url, words in (
        (reverse("results:case", args=[approved.order_id]), {"Gross findings signed"}),
        (reverse("results:case-assign", args=[pathology.pk]), {"Pathology cases"}),
        (reverse("results:preliminary-deadline"), {"Preliminary report deadline"}),
        # The tags of a list that is not translated.
        (
            reverse("results:worklist", args=[pathology.test.section_id]),
            {subject.get_sex_display(), subject.age_text},
        ),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and words <= texts(body), url
