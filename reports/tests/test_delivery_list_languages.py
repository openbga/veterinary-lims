"""Report deliveries in the person's language (core.language): its columns, filter, kinds, messages
and each row's signalment tags are translated, while organizations, animals, species, breeds and
identifiers stay as the version was released. The pages it opens are still in English."""

from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import translation

from accessions.models import Accession
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from accessions.tests.order_fixtures import place
from accessions.wording import GROUP_KIND_NAMES, SEX_NAMES, worded_age, worded_copy
from animals.models import GroupKind
from animals.vocabulary import Age, Sex
from reports.delivery_forms import DeliveryFilter
from reports.display import KIND_NAMES
from reports.models import Kind, ReportVersion
from reports.tests.conftest import finish
from reports.tests.delivery_examples import grant, publish
from reports.tests.subject_examples import GROUP_NAME, POOL, group_specimen, pooled_order
from reports.tests.test_amendments import amend

pytest_plugins = ["accessions.tests.language_fixtures", "accessions.tests.pool_fixtures"]

URL = reverse("reports:deliveries")
MAIL = "17 Synthetic Street\nExample City, IL 62701"
# Written the same in these languages.
SAME = {"Final": {"es", "pt", "id"}, "Actions": {"fr"}, "versions": {"fr"}}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or code in SAME.get(text, ())), f"{code}: {text!r}"
    return own


def cells(page):
    body = main_part(page)[1]
    return body[body.index("<tbody>") : body.index("</tbody>")]


@pytest.fixture
def accession(receive, rex, rex2):
    """The clinic's accession of two dogs: Rex first, then Scout."""
    return receive(animals=[rex, rex2])


@pytest.fixture
def subject(accession):
    return accession.subjects.get(animal__name="Rex")


@pytest.fixture
def released(cs, accession, other, reviewed_order, releaser, farm):
    """Rex and Scout's first version, with an owner, a copy to mail and one in the portal."""
    Accession.objects.filter(pk=accession.pk).update(owner=farm)
    grant(cs, accession, other, "mail", destination=MAIL)
    grant(cs, accession, farm)
    return publish(releaser, accession)


def test_a_versions_kind_reads_in_english_as_its_label():
    assert set(KIND_NAMES) == {(kind, amended) for kind in Kind for amended in (False, True)}
    with translation.override("en"):
        for (kind, amended), name in KIND_NAMES.items():
            version = ReportVersion(kind=kind, amendment_id=1 if amended else None)
            assert str(name) == version.kind_label


@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_a_copys_english_tags_are_worded_as_the_live_ones(code):
    """The copy keeps the English label and age; each is read back to the same word a list drawn
    from the live record shows."""
    with translation.override(code):
        for sex in Sex:
            row = worded_copy({"sex": sex.label, "age": ""})
            assert (row["sex_name"], row["age_name"]) == (SEX_NAMES[sex], "")
        for kind in GroupKind:
            assert worded_copy({"kind": kind.label})["group_kind_name"] == GROUP_KIND_NAMES[kind]
        for days in (0, 1, 2, 13, 14, 60, 61, 90, 729, 731, 1461, 5000):
            for estimated in (False, True):
                age = Age(Decimal(days), estimated)
                row = worded_copy({"sex": "Male", "age": age.describe()})
                assert row["age_name"] == worded_age(age), (days, estimated)


def test_a_word_the_copy_alone_knows_stays_as_released():
    """Marked English on a translated page, escaped, and never an error."""
    for row, name in (
        ({"sex": "Gelding", "age": ""}, "sex_name"),
        ({"sex": "Male", "age": "Gelding"}, "age_name"),
        ({"kind": "Gelding"}, "group_kind_name"),
    ):
        with translation.override("en"):
            assert worded_copy(dict(row))[name] == "Gelding"
        with translation.override("ar"):
            assert worded_copy(dict(row))[name] == '<span lang="en">Gelding</span>'
    with translation.override("ar"):
        assert "<b>" not in worded_copy({"kind": "<b>"})["group_kind_name"]
    assert worded_copy({"number": POOL, "species": "Dog"}) == {"number": POOL, "species": "Dog"}


@pytest.mark.parametrize("code", CHOSEN)
def test_the_filter_and_kinds_are_worded_in_every_language(code):
    show = DeliveryFilter.base_fields["show"]
    marked = [show.label, *(label for _value, label in show.choices), *KIND_NAMES.values()]
    assert len(marked) == 7
    for word in marked:
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            own = str(word)
        assert (own == english) is (code in SAME.get(english, ())), f"{code}: {english!r}"


@pytest.mark.django_db
def test_the_list_is_in_the_persons_language_with_records_as_released(
    released, subject, cs, clinic, farm, read_in
):
    """Every text of the English page either changes or is a record. The rows are the same."""
    english = read_in("en", cs).get(URL)
    tag, body = main_part(english)
    assert "lang=" not in tag and 'lang="' not in body
    assert {"Released", "Delivery record", "and 1 more", "· Owner"} <= texts(body)
    spanish = read_in("es", cs).get(URL)
    tag, own = main_part(spanish)
    assert 'lang="es"' in tag and 'lang="en"' not in own
    assert "<title>Entregas de informes · " in spanish.content.decode()
    records = {released.code, clinic.name, farm.name, "Rex", subject.number, "Dog", "Beagle"}
    # "Final" is one word in both.
    kept = left_in_english(body, own, {*records, "Final"})
    assert not kept, f"still in English {sorted(kept)}"
    for page in (english, spanish):
        assert [row.pk for row in page.context["page_obj"]] == [released.pk]


@pytest.mark.django_db
@pytest.mark.parametrize("code", ["en", *CHOSEN])
def test_the_columns_kinds_and_tags(released, sup, accession, subject, releaser, cs, read_in, code):
    client = read_in(code, cs)
    body = main_part(client.get(URL))[1]
    for text in (
        "Report",
        "Mail and fax not recorded",
        "Kind",
        "Released",
        "Additional recipients",
        "Actions",
    ):
        if (code, text) != ("fr", "Actions"):
            assert (in_words(code, text) == text) is (code == "en"), text
        assert f'data-vr-col-label="{in_words(code, text)}"' in body, text
    noun = own_words(code, "versions", "list noun")
    assert noun in shown(body[body.index("vr-pagination") :])
    row = shown(cells(client.get(URL)))
    with translation.override(code):
        kind = str(KIND_NAMES[released.kind, False])
        sex, age = str(SEX_NAMES[subject.sex]), worded_age(subject.age)
        more = translation.gettext("and %(more)s more") % {"more": 1}
    for text in (kind, sex, age, more, "Rex", "Beagle", released.code):
        assert text in row, text
    record = own_words(
        code, 'Delivery record<span class="visually-hidden"> for %(code)s</span>'
    ) % {"code": released.code}
    assert record in cells(client.get(URL))


@pytest.mark.django_db
def test_an_amended_version_says_so_and_keeps_the_released_names(
    released, sup, accession, subject, releaser, cs, read_in
):
    amend(sup, accession, animals={subject.pk: {"amended_name": "Bruno"}})
    later = publish(releaser, accession)
    assert later.kind_label == "Amended (final)"
    first, second = cells(read_in("fr", cs).get(URL, {"sort": "code"})).split("</tr>")[:2]
    assert "<td>Modifié (définitif)</td>" in second and "<bdi>Bruno</bdi>" in second
    assert "Modifié" not in first and "<bdi>Rex</bdi>" in first


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_empty_refused_and_unmatched_states(cs, read_in, code):
    client = read_in(code, cs)
    refusal = "Correct the highlighted filter. No versions are shown until it is valid."
    empty = (
        "Add recipients to an accession before release. "
        "Each report version for those recipients appears here."
    )
    for query, wanted in (
        ({}, ("No deliveries yet", empty)),
        ({"q": "nothing"}, ("No deliveries match these filters",)),
        ({"show": "pending"}, ("No deliveries match these filters",)),
        ({"q": "x" * 201}, (refusal,)),
        ({"show": "someday"}, (refusal,)),
    ):
        body = main_part(client.get(URL, query))[1]
        for text in wanted:
            assert own_words(code, text) in shown(body), (query, text)
    searched = own_words(code, "Report or accession number, submitter or animal")
    assert f'placeholder="{searched}"' in body


@pytest.mark.django_db
@pytest.mark.parametrize("code", CHOSEN)
def test_the_chip_names_the_filter_and_it_still_narrows(released, cs, read_in, code):
    client = read_in(code, cs)
    page = client.get(URL, {"show": "pending"})
    chips = shown(main_part(page)[1].split('class="vr-chips"')[1].split("</table>")[0])
    assert f"{own_words(code, 'Show')}: {own_words(code, 'Mail and fax not recorded')}" in chips
    (row,) = page.context["page_obj"]
    assert (row.pk, row.pending, row.copies) == (released.pk, 1, 2)


@pytest.mark.django_db
def test_right_to_left_sets_each_record_apart(released, subject, cs, clinic, farm, read_in):
    tag, body = main_part(read_in("ar", cs).get(URL))
    assert 'lang="ar"' in tag
    assert f"<bdi>{clinic.name}</bdi> · المالك: <bdi>{farm.name}</bdi> · </span>" in body
    assert f'<bdi>Rex</bdi> <span class="vr-id vr-muted">{subject.number}</span>' in body
    assert '<li class="vr-signalment-species" dir="auto">Dog</li><li dir="auto">Beagle</li>' in body


@pytest.mark.django_db
def test_a_group_and_a_pool_in_arabic(
    cs,
    sup,
    tech,
    releaser,
    other,
    receive,
    add,
    farm,
    site,
    dog,
    titre,
    sources,
    read_in,
):
    herd = group_specimen(cs, receive, add, farm, site, dog)
    pooled = pooled_order(cs, sup, sources, titre)
    for order in (place(tech, herd, titre)[0], pooled):
        finish(order, tech, releaser)
        grant(cs, order.accession, other, "mail", destination=MAIL)
        publish(releaser, order.accession)
    client = read_in("ar", cs)
    group = cells(client.get(URL, {"q": GROUP_NAME}))
    assert f'<span class="vr-id">{herd.subject.number}</span> <bdi>{GROUP_NAME}</bdi>' in group
    assert 'dir="auto">Dog</li><li>حظيرة</li></ul>' in group
    pool = cells(client.get(URL, {"q": POOL}))
    assert f'عينة مجمَّعة <span class="vr-id vr-id-wrap">{POOL}</span>' in pool
    assert 'dir="auto">Dog</li></ul>' in pool


@pytest.mark.django_db
def test_readers_and_the_pages_it_opens_are_unchanged(
    released, accession, subject, cs, make_user, read_in
):
    """Only the list is translated: a version's page and the recipients say they are in English."""
    assert read_in("fr", make_user("bench", "technologist")).get(URL).status_code == 403
    client = read_in("fr", cs)
    for url, words in (
        (
            reverse("reports:version", args=[released.pk]),
            {released.kind_label},
        ),
        (reverse("reports:recipients", args=[accession.pk]), {released.kind_label, "Mail"}),
    ):
        tag, body = main_part(client.get(url))
        assert 'lang="en"' in tag and words <= texts(body), url
