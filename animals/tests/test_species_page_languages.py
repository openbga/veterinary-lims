"""The Species list, a species' own page and the forms of a species and its breeds in the person's
language (core.language): titles, facts, groups, statuses, counts, help, notices, history and every
refusal a person can meet are translated, while names, codes, tests and reasons stay as entered."""

import datetime
import html
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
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
from animals.forms import BreedEditForm, SpeciesEditForm, SpeciesFilter, SpeciesForm
from animals.models import Breed, Species, TaxonomicGroup
from animals.services import (
    BREED_CHANGED,
    NO_CHANGE,
    SPECIES_CHANGED,
    SPECIES_RETIRED,
    add_breed,
    update_breed,
    update_species,
)
from animals.views import RETIRED_BREED, RETIRED_SPECIES
from animals.wording import TAXONOMIC_GROUP_NAMES
from catalog.interval_views import DEMO_NOTICE
from catalog.models import Test
from core.models import AuditEvent

from .test_species_tests import catalog_of, interval  # noqa: F401 (fixtures)

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
LIST = reverse("animals:species-list")
NEW = reverse("animals:species-create")
OF, STATUS, GROUP = "animal species", "species status", "taxonomic group"
REASON = "Agreed (note 2)."
REQUIRED = "This field is required."
# Written the same in these languages.
SAME = {
    ("Active", "fr"),
    ("Code", "fr"),
    ("Status", "id"),
    ("No", "es"),
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def counted(code, singular, plural, count, **given):
    with translation.override(code):
        return read(translation.ngettext(singular, plural, count) % given)


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def page_of(species):
    return reverse("animals:species-detail", args=[species.pk])


def edit(species):
    return reverse("animals:species-edit", args=[species.pk])


def breed_form(species, breed=None):
    if breed is None:
        return reverse("animals:breed-create", args=[species.pk])
    return reverse("animals:breed-edit", args=[species.pk, breed.pk])


def changes(record, **given):
    """What the form that changes `record`, a species or a breed, posts."""
    names = (
        ("common_name", "scientific_name", "group") if isinstance(record, Species) else ("name",)
    )
    data = {name: getattr(record, name) for name in names}
    if isinstance(record, Species) and record.neutered_sex_values:
        data["neutered_sex_values"] = "on"
    return {
        **data,
        "is_active": "on",
        "expected_revision": record.revision,
        "reason": REASON,
        **given,
    }


def errors_of(page, field, code):
    """The messages for `field`, or those above the form for None, which the page shows."""
    form = page.context["form"]
    with translation.override(code):  # the form is read again here, after the answer
        errors = [
            shown(str(error))
            for error in (form.errors[field] if field else form.non_field_errors())
        ]
    body = shown(main_part(page)[1])
    assert page.status_code == 200 and errors and all(error in body for error in errors), errors
    return errors


def in_the_language(page, code):
    tag, body = main_part(page)
    assert page.status_code == 200
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag + body
    return body


def entries_of(body, heading):
    """Each entry of the History panel, newest first: its title, its rows of field, was, now, and
    its markup."""
    history = body[body.index(f'id="{heading}"') :].split("</ol>")[0]
    found = []
    for entry in history.split('<li class="vr-history-item"')[1:]:
        found_title = re.search(r'<span class="vr-timeline-title">.*?</span>\s*(?=<)', entry, re.S)
        title = read(found_title[0])
        rows = entry.split("<tbody>")[1].split("</tbody>")[0] if "<tbody>" in entry else ""
        cells = [
            [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
            for row in rows.split("</tr>")[:-1]
        ]
        found.append((title, cells, entry))
    return found


@pytest.fixture
def changed(keeper, dog):
    """A dog renamed and moved to another group, with a breed added, given a code and retired."""
    breed = add_breed(actor=keeper, species_id=dog.pk, name="Beagle (small)")
    update_breed(
        actor=keeper,
        breed_id=breed.pk,
        expected_revision=1,
        reason=REASON,
        code="bgl",
        is_active=False,
    )
    return update_species(
        actor=keeper,
        species_id=dog.pk,
        expected_revision=1,
        reason=REASON,
        common_name="Hound",
        scientific_name="",
        group="other_mammal",
        neutered_sex_values=False,
        is_active=False,
    )


@pytest.fixture
def lab(catalog_of, interval, dog, chicken):  # noqa: F811
    """Tests for a dog: one with a line covered and ending soon and one for males only, two that
    take no interval, and one for chickens only."""
    today = datetime.date.today()
    profile = catalog_of("PROF", "Profile (A)", species=[dog], numeric=("A", "B", "C"))
    interval(profile, "A", dog, valid_to=today + datetime.timedelta(days=9), is_demo=True)
    interval(profile, "B", dog, sex="male")
    for number in (1, 2):
        catalog_of(f"TEXT{number}", f"Words {number}", species=[dog], text=True)
    catalog_of("HEN", "Hen test (B)", species=[chicken], numeric=("H",))
    return profile


def test_every_group_has_the_models_own_name_in_english():
    assert list(TAXONOMIC_GROUP_NAMES) == list(TaxonomicGroup)  # forms list them in this order
    assert all(str(TAXONOMIC_GROUP_NAMES[group]) == group.label for group in TaxonomicGroup)


@pytest.mark.parametrize("code", CHOSEN)
def test_every_word_of_the_forms_and_the_filter_has_a_translation(code):
    marked = []
    for form in (SpeciesForm, SpeciesEditForm, BreedEditForm):
        marked += [legend for legend, _fields in form.groups]
        for field in form().fields.values():
            marked += [field.label, field.help_text] if not field.widget.is_hidden else []
    for field in SpeciesFilter().fields.values():
        marked += [field.label, *(label for _value, label in getattr(field, "choices", ()))]
    marked += TAXONOMIC_GROUP_NAMES.values()
    seen = 0
    for word in filter(None, marked):
        with translation.override("en"):
            english = str(word)
        with translation.override(code):
            assert str(word) != english or (english, code) in SAME, f"{code}: {english!r}"
        seen += 1
    assert seen > 60


@pytest.mark.parametrize("code", EVERY)
def test_the_list_names_groups_statuses_and_sex_values(dog, chicken, beagle, keeper, read_in, code):
    Species.objects.filter(pk=chicken.pk).update(is_active=False, common_name="<b>Hen</b> (2)")
    body = in_the_language(read_in(code, keeper).get(LIST), code)
    rows = re.findall(r"<tr>.*?</tr>", body[body.index("<tbody>") :], re.S)
    offered = "castrated and spayed"
    cells = [
        [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)] for row in rows
    ]
    assert cells == [
        [
            "<b>Hen</b> (2)",
            "CHICKEN",
            "—",
            own_words(code, "Avian", GROUP),
            own_words(code, "Not offered", offered),
            "0",
            own_words(code, "Retired", STATUS),
        ],
        [
            "Dog",
            "DOG",
            "Canis lupus familiaris",
            own_words(code, "Canine", GROUP),
            own_words(code, "Offered", offered),
            "1",
            own_words(code, "Active", STATUS),
        ],
    ]
    assert "<bdi>&lt;b&gt;Hen&lt;/b&gt; (2)</bdi></a>" in rows[0]
    for text, context in (
        ("Species", "one animal"),
        ("Code", OF),
        ("Scientific name", None),
        ("Taxonomic group", None),
        ("Castrated and spayed", None),
        ("Active breeds", None),
        ("Status", None),
    ):
        assert f'data-vr-col-label="{own_words(code, text, context)}"' in body
    assert own_words(code, "species", "list noun") in shown(body[body.index("vr-pagination") :])
    placeholder = own_words(code, "Common name, code, scientific name or breed")
    assert f'placeholder="{placeholder}"' in body
    assert own_words(code, "New species") in texts(body)
    # Each choice of the filters, and the chips that repeat what was chosen.
    page = read_in(code, keeper).get(LIST, {"active": "no", "group": "avian"})
    chips = shown(main_part(page)[1].split('class="vr-chips"')[1])
    for text, context in (("Retired", STATUS), ("Avian", GROUP), ("Taxonomic group", None)):
        assert own_words(code, text, context) in chips
    assert [row.pk for row in page.context["page_obj"]] == [chicken.pk]


@pytest.mark.parametrize("code", EVERY)
def test_the_lists_empty_refused_and_unmatched_states(keeper, make_user, read_in, code):
    refused = "Correct the highlighted filter above. No species are hidden by an invalid filter."
    empty = (
        "Add the species your laboratory receives specimens from, then their breeds. setup_lab "
        "loads a starter list."
    )
    client = read_in(code, keeper)
    for query, wanted in (
        ({}, ("No species yet", empty, "New species")),
        ({"q": "nothing"}, ("No species match these filters",)),
        ({"group": "unicorn"}, (refused,)),
    ):
        body = in_the_language(client.get(LIST, query), code)
        assert {own_words(code, text) for text in wanted} <= texts(body)
    reader = read_in(code, make_user("reader", "technologist"))
    assert NEW not in main_part(reader.get(LIST))[1]


@pytest.mark.parametrize("code", EVERY)
def test_the_page_names_its_facts(dog, beagle, keeper, read_in, code):
    Species.objects.filter(pk=dog.pk).update(common_name="<b>Dog</b> {2} (3)")
    safe = "&lt;b&gt;Dog&lt;/b&gt; {2} (3)"
    page = read_in(code, keeper).get(page_of(dog))
    body = in_the_language(page, code)
    title = own_words(code, "Species")
    assert f"<title>{safe} · {title} · OpenBGA" in page.content.decode()
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    assert f'<h1 class="vr-page-title"><span class="vr-id-text">{safe}</span></h1>' in body
    assert "<b>Dog" not in body and f'<a href="{LIST}">{title}</a>' in body
    facts = body.split('class="vr-facts"')[1].split("</dl>")[0]
    found = {
        read(label): read(value)
        for label, value in re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", facts, re.S)
    }
    sexes = ("Male", "Female", "Castrated male", "Spayed female", "Unknown")
    comma = in_words(code, ", ")
    assert found == {
        own_words(code, "Common name"): "<b>Dog</b> {2} (3)",
        own_words(code, "Code", OF): "DOG",
        own_words(code, "Scientific name"): "Canis lupus familiaris",
        own_words(code, "Taxonomic group"): own_words(code, "Canine", GROUP),
        own_words(code, "Sex values offered"): comma.join(
            own_words(code, sex, "animal sex") for sex in sexes
        ),
    }
    for text, context in (
        ("Active", STATUS),
        ("Active", "breed status"),
        ("Edit species", None),
        ("Add breed", None),
        ("Breeds", None),
        ("Breed", None),
        ("History", None),
        ("No recorded changes", None),
        ("Changes to this species and its breeds are listed here with their reasons.", None),
    ):
        assert own_words(code, text, context) in texts(body), text
    breeds = counted(code, "%(number)s active breed", "%(number)s active breeds", 1, number=1)
    assert breeds in texts(body) and (code != "en" or breeds == "1 active breed")
    assert "<bdi>Beagle</bdi></a>" in body


@pytest.mark.parametrize("group", TaxonomicGroup.values)
def test_each_group_is_named(dog, keeper, read_in, group):
    Species.objects.filter(pk=dog.pk).update(group=group)
    for code in ("en", "ar", "zh-hans"):
        body = main_part(read_in(code, keeper).get(page_of(dog)))[1]
        assert own_words(code, TaxonomicGroup(group).label, GROUP) in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_a_retired_species_says_so(dog, keeper, read_in, code):
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    client = read_in(code, keeper)
    body = in_the_language(client.get(page_of(dog)), code)
    wanted = {
        own_words(code, "Retired", STATUS),
        own_words(code, RETIRED_SPECIES),
        own_words(code, "Reactivate the species to add breeds."),
        own_words(code, "No breeds"),
        own_words(
            code,
            "Breeds are optional. Add the ones your laboratory's submitters name, so an animal's "
            "breed is chosen from a list.",
        ),
    }
    assert wanted <= texts(body), wanted - texts(body)
    assert own_words(code, "Add breed") not in texts(body)
    body = in_the_language(client.get(edit(dog)), code)
    assert {own_words(code, "Retired", STATUS), own_words(code, RETIRED_SPECIES)} <= texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_tests_for_a_species_are_counted_in_words(lab, dog, keeper, read_in, code):
    body = in_the_language(read_in(code, keeper).get(page_of(dog)), code)
    panel = body[body.index('aria-labelledby="species-tests-heading"') :].split("</section>")[0]
    title = read(in_words(code, "Tests for <bdi>%(name)s</bdi>") % {"name": "Dog"})
    assert title in read(panel) and (code != "en" or title == "Tests for Dog")
    (row,) = re.findall(r"<tr>.*?</tr>", panel[panel.index("<tbody>") :], re.S)
    day = (datetime.date.today() + datetime.timedelta(days=9)).isoformat()
    when = '<time datetime="%(iso)s">%(day)s</time>'
    lines = [
        counted(
            code,
            "%(covered)s of %(total)s line",
            "%(covered)s of %(total)s lines",
            3,
            covered=1,
            total=3,
        ),
        counted(
            code,
            f"%(ending)s line ends on {when}",
            f"%(ending)s lines end, the first on {when}",
            1,
            ending=1,
            iso=day,
            day=day,
        ),
        counted(
            code,
            "%(partial)s line for some animals only",
            "%(partial)s lines for some animals only",
            1,
            partial=1,
        ),
        counted(
            code,
            "%(number)s test offered for <bdi>%(name)s</bdi> has no line that takes a reference "
            "interval.",
            "%(number)s tests offered for <bdi>%(name)s</bdi> have no line that takes a reference "
            "interval.",
            2,
            number=2,
            name="Dog",
        ),
        read(
            in_words(code, "Not offered for <bdi>%(name)s</bdi>: %(not_offered)s.")
            % {"name": "Dog", "not_offered": "Hen test (B)"}
        ),
    ]
    assert all(line in read(row) for line in lines[:3]), read(row)
    assert all(line in read(panel) for line in lines[3:]), read(panel)
    if code == "en":
        assert lines == [
            "1 of 3 lines",
            f"1 line ends on {day}",
            "1 line for some animals only",
            "2 tests offered for Dog have no line that takes a reference interval.",
            "Not offered for Dog: Hen test (B).",
        ]
    hen = Test.objects.get(code="HEN")
    link = reverse("catalog:test-detail", args=[hen.pk])
    assert f'<a href="{link}"><span class="vr-id-text">Hen test (B)</span></a>' in panel
    assert "<bdi>Profile (A)</bdi></a>" in row
    assert {
        own_words(code, "Demonstration values"),
        own_words(code, DEMO_NOTICE),
        own_words(code, "Numeric lines with an interval for every animal"),
        own_words(code, "Code", "laboratory test"),
        own_words(code, "Test"),
    } <= texts(panel)


@pytest.mark.parametrize(
    ("code", "covered", "ending"),
    [
        ("es", "1 de 3 líneas", "1 línea termina el {day}"),
        ("fr", "1 sur 3 lignes", "1 ligne prend fin le {day}"),
        ("hi", "3 पंक्तियों में से 1", "1 पंक्ति {day} को समाप्त होती है"),
        ("ur", "3 لائنوں میں سے 1", "1 لائن {day} کو ختم ہوتی ہے"),
        ("bn", "3টির মধ্যে 1টি লাইন", "1টি লাইন {day} তারিখে শেষ হচ্ছে"),
    ],
)
def test_a_count_of_lines_agrees_with_its_own_number(
    lab, dog, keeper, read_in, code, covered, ending
):
    """Written out here, not read from the catalogue: "lines" goes with the 3, not with the 1."""
    words = read(main_part(read_in(code, keeper).get(page_of(dog)))[1])
    day = datetime.date.today() + datetime.timedelta(days=9)
    assert covered in words and ending.format(day=day.isoformat()) in words


@pytest.mark.parametrize("code", EVERY)
def test_a_species_without_tests_and_one_with_many_not_offered(
    catalog_of,  # noqa: F811
    dog,
    chicken,
    keeper,
    read_in,
    code,
):
    client = read_in(code, keeper)
    body = in_the_language(client.get(page_of(dog)), code)
    assert {
        own_words(code, "No test offered for this species takes a reference interval"),
        own_words(
            code,
            "No active test offered for this species has a numeric line, the only kind of line a "
            "reference interval is kept for.",
        ),
    } <= texts(body)
    for number in range(11):
        catalog_of(f"HEN{number}", f"Hen {number}", species=[chicken], text=True)
    panel = in_the_language(client.get(page_of(dog)), code)
    panel = panel[panel.index('aria-labelledby="species-tests-heading"') :].split("</section>")[0]
    given = {"number": 11, "name": "Dog"}
    note = counted(
        code,
        "%(number)s test is not offered for <bdi>%(name)s</bdi>.",
        "%(number)s tests are not offered for <bdi>%(name)s</bdi>.",
        11,
        **given,
    )
    summary = counted(
        code,
        "%(number)s test not offered for <bdi>%(name)s</bdi>",
        "%(number)s tests not offered for <bdi>%(name)s</bdi>",
        11,
        **given,
    )
    assert note in read(panel)
    assert read(re.search(r"<summary>.*?</summary>", panel, re.S)[0]) == summary
    assert panel.split("<details")[1].count("<a ") == 11
    assert (note, summary) == (
        "11 tests are not offered for Dog.",
        "11 tests not offered for Dog",
    ) or code != "en"


@pytest.mark.parametrize("code", EVERY)
def test_the_history_says_what_changed(changed, keeper, read_in, code):
    client = read_in(code, keeper)
    body = in_the_language(client.get(page_of(changed)), code)
    species, retired, added = entries_of(body, "history-heading")
    yes, no = own_words(code, "Yes"), own_words(code, "No")
    blank = own_words(code, "blank", "history") if code != "en" else "blank"
    assert species[0] == own_words(code, "Species changed")
    assert species[1] == [
        [own_words(code, "Common name"), "Dog", "Hound"],
        [own_words(code, "Scientific name"), "Canis lupus familiaris", blank],
        [
            own_words(code, "Taxonomic group"),
            own_words(code, "Canine", GROUP),
            own_words(code, "Other mammal", GROUP),
        ],
        [own_words(code, "Uses castrated and spayed"), yes, no],
        [own_words(code, "Active", STATUS), yes, no],
    ]
    name = {"breed": "Beagle (small)"}
    assert retired[0] == own_words(code, "Breed changed: {breed}").format(**name)
    assert retired[1] == [
        [own_words(code, "Active", "breed status"), yes, no],
        [own_words(code, "Code", OF), blank, "BGL"],
    ]
    assert added[:2] == (own_words(code, "Breed added: {breed}").format(**name), [])
    assert '<span class="vr-id-text">Beagle (small)</span>' in added[2]
    assert f"<bdi>{REASON}</bdi>" in species[2] and f"<bdi>{REASON}</bdi>" in retired[2]
    # Under the forms: each record's own changes, without the values.
    breed = changed.breeds.get()
    for url, heading, titles in (
        (edit(changed), "species-history-heading", [species[0]]),
        (breed_form(changed, breed), "breed-history-heading", [retired[0], added[0]]),
    ):
        entries = entries_of(in_the_language(client.get(url), code), heading)
        assert [entry[0] for entry in entries] == titles
        assert not any(entry[1] for entry in entries)
        assert f"<bdi>{REASON}</bdi>" in entries[0][2]
    # What is stored stays in English and as codes.
    stored = AuditEvent.objects.get(action="species.updated")
    assert (stored.before["group"], stored.after["group"]) == ("canine", "other_mammal")


@pytest.mark.parametrize("code", EVERY)
def test_the_forms_name_their_fields(dog, beagle, keeper, read_in, code):
    client = read_in(code, keeper)
    Breed.objects.filter(pk=beagle.pk).update(code="BGL", is_active=False)
    everywhere = ("Status", "Change record", "Reason for change", "Save changes")
    kept = "Kept with the change in the record's history."
    for url, title, wanted in (
        (
            NEW,
            own_words(code, "New species"),
            (
                ("Create species", None),
                ("Sex values", None),
                ("Species", "one animal"),
                ("Code", OF),
                ("Canine", GROUP),
                (SpeciesForm.Meta.help_texts["code"], None),
            ),
        ),
        (
            edit(dog),
            in_words(code, "Edit {species}").format(species="Dog"),
            (
                ("Active", STATUS),
                (kept, None),
                *((text, None) for text in everywhere),
            ),
        ),
        (
            breed_form(dog),
            own_words(code, "Add breed"),
            (("Breed", None), ("Breed name", None), ("Code", OF)),
        ),
        (
            breed_form(dog, beagle),
            in_words(code, "Edit {breed}").format(breed="Beagle"),
            (
                ("Active", "breed status"),
                ("Retired", "breed status"),
                (RETIRED_BREED, None),
                ("Given once, a breed's code never changes.", None),
                *((text, None) for text in everywhere),
            ),
        ),
    ):
        page = client.get(url)
        body = in_the_language(page, code)
        assert f"<title>{title} · " in page.content.decode()
        assert read(re.search(r"<h1.*?</h1>", body, re.S)[0]) == title
        for text, context in wanted:
            with translation.override("en"):
                text = str(text)
            assert own_words(code, text, context) in texts(body), (url, text)
    about = in_words(
        code, 'Code <span class="vr-id">%(code)s</span>. A species\' code never changes.'
    )
    assert about % {"code": "DOG"} in main_part(client.get(edit(dog)))[1]
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    notice = in_words(
        code,
        "<bdi>%(name)s</bdi> is retired. Its breeds can be corrected, but not added or reactivated "
        "until the species is active again.",
    )
    body = main_part(client.get(breed_form(dog)))[1]
    assert notice % {"name": "Dog"} in body and own_words(code, "Species retired") in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_every_refusal_is_in_words(dog, chicken, beagle, keeper, read_in, code):
    client = read_in(code, keeper)
    new = {"common_name": "Cat", "code": "cat", "group": "feline"}
    pug = Breed.objects.create(species=dog, name="Pug", code="PUG")
    form_of = (
        "Use capital letters, digits, hyphens and underscores, starting with a letter or digit."
    )
    for url, given, field, wanted in (
        (NEW, {}, "common_name", REQUIRED),
        (NEW, {**new, "code": "a b"}, "code", form_of),
        (NEW, {**new, "code": "dog"}, "code", "Another species already uses this code."),
        (
            NEW,
            {**new, "common_name": "DOG"},
            None,
            "Another active species already has this common name.",
        ),
        (edit(dog), changes(dog), None, NO_CHANGE),
        (edit(dog), changes(dog, reason=" "), "reason", REQUIRED),
        (edit(dog), changes(dog, expected_revision=7, group="other"), None, SPECIES_CHANGED),
        (edit(dog), changes(dog, expected_revision=""), None, SPECIES_CHANGED),
        (
            breed_form(dog),
            {"name": "BEAGLE"},
            None,
            "This species already has a breed of this name.",
        ),
        (
            breed_form(dog),
            {"name": "Boxer", "code": "pug"},
            None,
            "Another breed of this species already uses this code.",
        ),
        (breed_form(dog, pug), changes(pug), None, NO_CHANGE),
        (breed_form(dog, pug), changes(pug, expected_revision=7, name="P"), None, BREED_CHANGED),
        (breed_form(dog, pug), changes(pug, expected_revision="x"), None, BREED_CHANGED),
    ):
        with translation.override(code):
            own = shown(str(translation.gettext(wanted)))
        assert (own == wanted) is (code == "en")
        assert own in errors_of(client.post(url, given), field, code), (url, given)
    Species.objects.filter(pk=dog.pk).update(is_active=False)
    own = own_words(code, SPECIES_RETIRED)
    assert errors_of(client.post(breed_form(dog), {"name": "Boxer"}), None, code) == [own]
    # Nothing was saved by any of them.
    assert Species.objects.count() == 2 and Breed.objects.count() == 2
    assert not AuditEvent.objects.filter(object_type__startswith="animals.").exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_save_is_confirmed_in_words(keeper, read_in, code):
    client = read_in(code, keeper)
    page = client.post(
        NEW, {"common_name": "Yak <2> (3)", "code": "yak", "group": "bovine"}, follow=True
    )
    yak = Species.objects.get()
    added = in_words(code, "{species} added.").replace(
        "{species}", '<span class="vr-id-text">Yak &lt;2&gt; (3)</span>'
    )
    assert added in main_part(page)[1] and yak.code == "YAK"
    page = client.post(edit(yak), changes(yak, group="other"), follow=True)
    assert own_words(code, "Changes recorded with their reason.") in texts(main_part(page)[1])
    page = client.post(breed_form(yak), {"name": "Highland"}, follow=True)
    assert own_words(code, "Breed saved.") in texts(main_part(page)[1])
    assert [event.action for event in AuditEvent.objects.order_by("occurred_at")][-3:] == [
        "species.created",
        "species.updated",
        "breed.created",
    ]


@pytest.mark.parametrize("code", CHOSEN)
def test_no_english_is_left_on_the_pages(lab, changed, chicken, keeper, read_in, code):
    breed = changed.breeds.get()
    records = {"Hound", "Dog", "Chicken", "DOG", "CHICKEN", "Canis lupus familiaris", "BGL"}
    records |= {"Beagle (small)", REASON, "Profile (A)", "PROF", "Hen test (B)"}
    records |= {keeper.get_full_name(), keeper.username}
    urls = (LIST, page_of(changed), NEW, edit(changed), breed_form(changed, breed))
    for url in urls:
        english, own = (main_part(read_in(each, keeper).get(url))[1] for each in ("en", code))
        left = left_in_english(english, own, records)
        same = {text for text, language in SAME if language == code} | {"Corrections", "blank", "*"}
        assert left <= same, f"{url}: {left - same}"


def test_the_language_changes_no_permission_and_adds_no_queries(
    lab, dog, beagle, clinic, keeper, make_user, read_in
):
    technologist = make_user("reader", "technologist")
    portal = make_user("clinic-portal", client=clinic)
    forms = (NEW, edit(dog), breed_form(dog), breed_form(dog, beagle))
    for user, pages, changing in ((keeper, 200, 200), (technologist, 200, 403), (portal, 403, 403)):
        for url, status in (
            *((url, pages) for url in (LIST, page_of(dog))),
            *((url, changing) for url in forms),
        ):
            counts = []
            for code in ("en", "ar"):
                client = read_in(code, user)
                client.get(url)
                with CaptureQueriesContext(connection) as queries:
                    page = client.get(url)
                counts.append(len(queries))
                assert page.status_code == status, (user, url)
                if url == page_of(dog):
                    assert (edit(dog) in page.content.decode()) is (user == keeper)
            assert counts[0] == counts[1], url
