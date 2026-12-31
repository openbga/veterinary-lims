"""An animal's own page in the person's language (core.language): its heading, facts, status,
notices, identifiers, History and what it confirms after a save are translated, while names,
numbers, identifiers, species, breeds, markings and reasons stay as entered (the forms:
test_animal_form_languages.py)."""

import datetime
import html
import re
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone, translation

from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from animals.models import Animal, AnimalIdentifier, Breed, Species
from animals.services import (
    DuplicateIdentifier,
    add_identifier,
    create_animal,
    update_animal,
    update_identifier,
)
from animals.vocabulary import AgeUnit, Sex
from animals.wording import (
    SCHEME_NAMES,
    SEX_COLUMN_NAMES,
    animal_history,
    worded_age,
    worded_estimate,
)
from clients.models import Client
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
STATUS = "animal status"
CHIP = "985 112 003 456 789"
REASON = "Read again (page 2)."
MARKINGS = "Black, {white} (left)\nOne torn ear"
INACTIVE = (
    "This animal is inactive. It stays on the records that name it and is not offered for new ones."
)
CONFIRMED = "Confirmed as a different animal from {animals}, which holds the same identifier."
BASIS = "Changes the interval basis"
RECORDED = "Changes recorded with their reason."
# Written the same in these languages.
SAME = {
    ("Animal", "es"),
    ("Animal", "fr"),
    ("Animal", "pt"),
    ("Corrections", "fr"),
    ("No", "es"),
    ("Status", "id"),
}


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def name_in(code, names, value):
    with translation.override(code):
        return str(names[value])


def read(markup):
    """What a reader gets of `markup`: the tags add no space of their own."""
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", markup))).strip()


def url_of(animal):
    return reverse("animal:detail", args=[animal.pk])


def facts_of(body):
    """The animal's facts, by label."""
    listed = body.split('class="vr-facts"')[1].split("</dl>")[0]
    rows = re.findall(r"<dt>(.*?)</dt><dd[^>]*>(.*?)</dd>", listed, re.S)
    return {read(label): read(value) for label, value in rows}


def rows_of(body, heading):
    """The cells of each row in the table under `heading`."""
    table = body[body.index(f'id="{heading}"') :].split("<tbody>")[1].split("</tbody>")[0]
    return [
        [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
        for row in table.split("</tr>")[:-1]
    ]


def entries_of(body):
    """Each entry of the History panel, newest first: its title and its rows of field, was, now."""
    history = body[body.index('id="history-heading"') :].split("</ol>")[0]
    found = []
    for entry in history.split('<li class="vr-history-item"')[1:]:
        title = read(entry.split('<span class="vr-timeline-title">')[1].split("</span>")[0:2][0])
        rows = entry.split("<tbody>")[1].split("</tbody>")[0] if "<tbody>" in entry else ""
        cells = [
            [read(cell) for cell in re.findall(r"<t[hd][ >].*?</t[hd]>", row, re.S)]
            for row in rows.split("</tr>")[:-1]
        ]
        found.append((title, cells, entry))
    return found


@pytest.fixture
def practice(db):
    return Client.objects.create(
        name="Example Animal Hospital",
        account_number="EXHOSP",
        organization_type="companion_practice",
    )


@pytest.fixture
def rex(keeper, practice, dog, beagle):
    return create_animal(
        actor=keeper,
        client_id=practice.pk,
        species=dog,
        breed=beagle,
        name="Rex",
        sex="male_castrated",
        birth_date=datetime.date(2020, 1, 1),
        markings=MARKINGS,
        owner_name="Quincy Placeholder",
        identifiers=[("microchip", CHIP)],
    )


@pytest.fixture
def chip(rex):
    return rex.identifiers.get()


@pytest.fixture
def change(keeper):
    def save(animal, **given):
        animal.refresh_from_db()
        return update_animal(
            actor=keeper,
            animal_id=animal.pk,
            expected_revision=animal.revision,
            reason=REASON,
            **given,
        )

    return save


@pytest.fixture
def changed(rex, chip, change, keeper):
    """Every detail changed, a tattoo added and taken off again, and then deactivated."""
    cat = Species.objects.create(code="CAT", common_name="Cat", group="feline")
    change(
        rex,
        name="Juno (2)",
        species=cat,
        breed=None,
        breed_text="Manx cross",
        sex="female",
        birth_date=None,
        estimated_age_value=Decimal("2.50"),
        estimated_age_unit="months",
        estimated_age_given_on=datetime.date(2026, 3, 1),
        markings="Tabby",
        owner_name="Robin Placeholder",
    )
    tattoo = add_identifier(actor=keeper, animal_id=rex.pk, scheme="tattoo", value="AB 12")
    for revision, active in ((1, False), (2, True), (3, False)):
        update_identifier(
            actor=keeper,
            identifier_id=tattoo.pk,
            expected_revision=revision,
            reason=REASON,
            is_active=active,
        )
    return change(rex, is_active=False)


@pytest.mark.parametrize("code", EVERY)
def test_the_page_names_its_facts(rex, chip, keeper, read_in, code):
    Animal.objects.filter(pk=rex.pk).update(name="<b>Rex</b> {2} (3)")
    safe = "&lt;b&gt;Rex&lt;/b&gt; {2} (3)"
    page = read_in(code, keeper).get(url_of(rex))
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag + body
    animals = own_words(code, "Animals")
    assert f"<title>{safe} · {animals} · OpenBGA" in page.content.decode()
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = f'<span class="vr-id-text">{safe}</span>'
    assert f'<h1 class="vr-page-title">{apart}</h1>' in body and "<b>Rex" not in body
    assert f'<a href="{reverse("animal:list")}">{animals}</a>' in body
    with translation.override(code):
        age = worded_age(rex.age_at(timezone.localdate()))
    empty = own_words(code, "Not recorded")
    assert facts_of(body) == {
        own_words(code, "Number"): rex.number,
        own_words(code, "Name", "animal"): "<b>Rex</b> {2} (3)",
        own_words(code, "Client organization"): "Example Animal Hospital",
        own_words(code, "Owner's name"): "Quincy Placeholder",
        own_words(code, "Species", "one animal"): "Dog",
        own_words(code, "Breed"): "Beagle",
        own_words(code, "Sex"): name_in(code, SEX_COLUMN_NAMES, "male_castrated"),
        own_words(code, "Age today"): age,
        own_words(code, "Date of birth"): "2020-01-01",
        own_words(code, "Estimated age"): empty,
        own_words(code, "Colour and markings"): "Black, {white} (left)One torn ear",
    }
    words = {
        own_words(code, "Animal"),
        own_words(code, "Active", STATUS),
        own_words(code, "Edit animal"),
        own_words(code, "Identifiers"),
        own_words(code, "Add identifier"),
        own_words(code, "Identifier"),
        own_words(code, "Scheme", "animal identifier"),
        own_words(code, "Added", "column"),
        own_words(code, "Status"),
        own_words(code, "History"),
    }
    assert words <= texts(body), words - texts(body)
    scheme = name_in(code, SCHEME_NAMES, "microchip")
    day = timezone.localdate(chip.created_at).isoformat()
    active = own_words(code, "Active", "identifier status")
    assert rows_of(body, "identifiers-heading") == [[f"{CHIP} ({scheme})", scheme, day, active]]


@pytest.mark.parametrize("code", EVERY)
def test_what_is_not_recorded_or_retired_is_said_in_words(rex, chip, beagle, keeper, read_in, code):
    client = read_in(code, keeper)

    def page():
        body = main_part(client.get(url_of(rex)))[1]
        return body, texts(body), facts_of(body)

    breed = own_words(code, "Breed")
    Breed.objects.filter(pk=beagle.pk).update(is_active=False)
    retired = own_words(code, "(retired)", "animal breed")
    assert page()[2][breed] == f"Beagle {retired}"
    Animal.objects.filter(pk=rex.pk).update(breed=None, breed_text="Hound {cross}")
    written = own_words(code, "(as written)", "animal breed")
    assert page()[2][breed] == f"Hound {{cross}} {written}"

    AnimalIdentifier.objects.filter(pk=chip.pk).update(is_active=False)
    assert rows_of(page()[0], "identifiers-heading")[0][3] == own_words(
        code, "Inactive", "identifier status"
    )
    stays, reactivate = own_words(code, INACTIVE), "Reactivate the animal to add identifiers."
    assert not {stays, own_words(code, reactivate)} & page()[1]
    Animal.objects.filter(pk=rex.pk).update(
        name="", owner_name="", breed_text="", markings="", birth_date=None, is_active=False
    )
    _body, words, facts = page()
    assert {stays, own_words(code, reactivate), own_words(code, "Inactive", STATUS)} <= words
    assert not {own_words(code, "Active", STATUS), own_words(code, "Add identifier")} & words
    empty = own_words(code, "Not recorded")
    assert [label for label, value in facts.items() if value == empty] == [
        own_words(code, *each)
        for each in (
            ("Name", "animal"),
            ("Owner's name",),
            ("Breed",),
            ("Age today",),
            ("Date of birth",),
            ("Estimated age",),
            ("Colour and markings",),
        )
    ]


@pytest.mark.parametrize("code", EVERY)
def test_an_animal_without_identifiers_says_what_to_add(practice, dog, keeper, read_in, code):
    bare = create_animal(actor=keeper, client_id=practice.pk, species=dog)
    words = texts(main_part(read_in(code, keeper).get(url_of(bare)))[1])
    assert {
        own_words(code, "No identifiers"),
        own_words(
            code,
            "Add the animal's microchip, official identification number, ear tag, tattoo, brand "
            "or registration number, each exactly as written.",
        ),
        own_words(code, "No accessions yet"),
        own_words(code, "Submissions that name this animal will appear here."),
        own_words(code, "No external identifiers"),
    } <= words


@pytest.mark.parametrize("value", Sex.values)
def test_each_sex_is_named(rex, keeper, read_in, value):
    Animal.objects.filter(pk=rex.pk).update(sex=value)
    for code in EVERY:
        facts = facts_of(main_part(read_in(code, keeper).get(url_of(rex)))[1])
        name = facts[own_words(code, "Sex")]
        assert name == name_in(code, SEX_COLUMN_NAMES, value)
        assert code != "en" or name == Sex(value).label


@pytest.mark.parametrize("unit", AgeUnit.values)
@pytest.mark.parametrize("code", EVERY)
def test_an_estimated_age_is_worded_as_it_was_given(code, unit):
    """A whole number takes its own plural form and a fraction stays exact, with the day after or
    before it as the language puts it."""
    for given, wanted in (("1.00", "1"), ("3.00", "3"), ("10.00", "10"), ("1.50", "1.5")):
        animal = Animal(
            estimated_age_value=Decimal(given),
            estimated_age_unit=unit,
            estimated_age_given_on=datetime.date(2026, 3, 1),
        )
        with translation.override(code):
            text = str(worded_estimate(animal))
        day = '<time datetime="2026-03-01">2026-03-01</time>'
        assert text.count(day) == 1 and "%(num)d" not in text
        # Arabic says one day, week, month or year in a word.
        number = [] if (code, wanted) == ("ar", "1") else [wanted]
        assert re.findall(r"[\d.]+", read(text).replace("2026-03-01", "")) == number
        if code == "en":
            word = unit[:-1] if wanted == "1" else unit
            assert read(text) == f"{wanted} {word} on 2026-03-01"
    assert worded_estimate(Animal()) == ""


@pytest.mark.parametrize(
    ("code", "given", "wanted"),
    [
        ("fr", "0.50", "0.5 an le"),
        ("fr", "1.50", "1.5 an le"),
        ("fr", "2.50", "2.5 ans le"),
        ("es", "0.50", "0.5 años el"),
        ("es", "1.50", "1.5 años el"),
        ("pt", "1.50", "1.5 anos em"),
    ],
)
def test_a_fraction_takes_the_plural_form_of_its_language(code, given, wanted):
    """As the form reads it back in the browser (Intl.PluralRules): French counts up to 2 as one."""
    animal = Animal(
        estimated_age_value=Decimal(given),
        estimated_age_unit="years",
        estimated_age_given_on=datetime.date(2026, 3, 1),
    )
    with translation.override(code):
        assert read(worded_estimate(animal)) == f"{wanted} 2026-03-01"


def test_a_fraction_below_one_is_singular_in_hindi():
    given = {"0.50": "0.5 महीना", "1.50": "1.5 महीने"}
    for value, wanted in given.items():
        animal = Animal(
            estimated_age_value=Decimal(value),
            estimated_age_unit="months",
            estimated_age_given_on=datetime.date(2026, 3, 1),
        )
        with translation.override("hi"):
            assert read(worded_estimate(animal)) == f"2026-03-01 को {wanted}"


@pytest.mark.parametrize("code", EVERY)
def test_the_history_says_what_changed(changed, chip, keeper, read_in, code):
    body = main_part(read_in(code, keeper).get(url_of(changed)))[1]
    entries = entries_of(body)
    tattoo = f"{name_in(code, SCHEME_NAMES, 'tattoo')} AB 12"
    microchip = f"{name_in(code, SCHEME_NAMES, 'microchip')} {CHIP}"

    def titled(text, identifier):
        return own_words(code, text).replace("{identifier}", identifier)

    updated = own_words(code, "Animal changed")
    assert [title for title, _rows, _entry in entries] == [
        updated,
        titled("Identifier deactivated: {identifier}", tattoo),
        titled("Identifier reactivated: {identifier}", tattoo),
        titled("Identifier deactivated: {identifier}", tattoo),
        titled("Identifier added: {identifier}", tattoo),
        updated,
        titled("Identifier added: {identifier}", microchip),
        own_words(code, "Animal recorded"),
    ]
    # An identifier is a record: it is set apart from the words around it.
    assert f'<span class="vr-id-text">{CHIP}</span>' in entries[6][2]
    assert entries[0][1] == [
        [own_words(code, "Active", STATUS), own_words(code, "Yes"), own_words(code, "No")]
    ]
    male, female = (name_in(code, SEX_COLUMN_NAMES, sex) for sex in ("male_castrated", "female"))
    assert entries[5][1] == [
        [own_words(code, "Animal name"), "Rex", "Juno (2)"],
        [own_words(code, "Species", "one animal"), "Dog", "Cat"],
        [own_words(code, "Breed"), "Beagle", "—"],
        [own_words(code, "Breed as written"), "—", "Manx cross"],
        [own_words(code, "Sex"), male, female],
        [own_words(code, "Date of birth"), "2020-01-01", "—"],
        [own_words(code, "Estimated age"), "—", "2.50"],
        [own_words(code, "Age unit"), "—", own_words(code, "Months", "age unit")],
        [own_words(code, "Age given on"), "—", "2026-03-01"],
        [own_words(code, "Colour and markings"), read(MARKINGS), "Tabby"],
        [
            own_words(code, "Owner's name"),
            own_words(code, "Not shown"),
            own_words(code, "Changed", "owner's name"),
        ],
    ]
    # The earlier owner's name is a person's and is nowhere on the page.
    assert "Quincy" not in body and body.count("Robin Placeholder") == 1
    marked = [own_words(code, BASIS) in texts(entry) for _title, _rows, entry in entries]
    assert marked == [False] * 5 + [True, False, False]
    assert f"<bdi>{REASON}</bdi>" in entries[5][2]


@pytest.mark.parametrize("code", EVERY)
def test_a_confirmed_identifier_names_the_animals_that_hold_it(
    rex, chip, practice, dog, keeper, read_in, code
):
    given = {
        "actor": keeper,
        "client_id": practice.pk,
        "species": dog,
        "identifiers": [("microchip", CHIP)],
    }
    for _each in range(2):
        with pytest.raises(DuplicateIdentifier) as asked:
            create_animal(**given)
        last = create_animal(
            **given, confirm_duplicates=True, confirmation=asked.value.confirmation
        )
    others = Animal.objects.exclude(pk=last.pk).order_by("number")
    with translation.override(code):
        comma = translation.gettext(", ")
    named = comma.join(f'<span class="vr-id-text">{each.number}</span>' for each in others)
    assert len(others) == 2
    body = main_part(read_in(code, keeper).get(url_of(last)))[1]
    line = own_words(code, CONFIRMED).replace("{animals}", named)
    assert f'<p class="vr-timeline-meta">{line}</p>' in body


@pytest.mark.parametrize("code", EVERY)
def test_the_page_confirms_a_save_in_words(practice, dog, keeper, read_in, code):
    client = read_in(code, keeper)

    def said(url, data):
        page = client.post(url, data, follow=True)
        assert page.redirect_chain[-1][0] == url_of(Animal.objects.get())
        return read(main_part(page)[1].split('class="vr-messages"')[1].split("</div>")[0])

    new = {"client": practice.pk, "species": dog.pk, "sex": "male", "name": "Juno {0} (2)"}
    text = said(reverse("animal:create"), {**new, "age_known": "unknown"})
    juno = Animal.objects.get()
    wanted = own_words(code, "{animal} recorded as {number}.")
    assert wanted.replace("{number}", juno.number).replace("{animal}", juno.name) in text

    adding = reverse("animal:identifier-add", args=[juno.pk])
    assert own_words(code, "Identifier added.") in said(
        adding, {"scheme": "tattoo", "value": "AB 12"}
    )
    tattoo = juno.identifiers.get()
    changing = reverse("animal:identifier-edit", args=[juno.pk, tattoo.pk])
    given = {"reason": REASON, "expected_revision": 1}
    assert own_words(code, RECORDED) in said(changing, given)
    details = {"name": "Juno", "species": dog.pk, "sex": "female", "age_known": "unknown"}
    assert own_words(code, RECORDED) in said(
        reverse("animal:edit", args=[juno.pk]), {**details, "is_active": "on", **given}
    )


def test_the_history_is_the_audit_trails_in_english(changed, chip):
    """In English the entries read as they did, and the audit trail keeps its own words."""
    with translation.override("en"):
        first, _chip, second, *_rest = animal_history(changed, changed.identifiers.all())
    assert (str(first["title"]), first["changes"]) == ("Animal recorded", [])
    assert ("Sex", "Castrated male", "Female") in [
        tuple(map(str, change)) for change in second["changes"]
    ]
    event = AuditEvent.objects.filter(action="animal.updated").earliest("occurred_at")
    assert (event.before["sex"], event.after["sex"]) == ("male_castrated", "female")
    assert event.after["owner_name_changed"] is True and "Quincy" not in str(event.before)


@pytest.mark.parametrize("code", CHOSEN)
def test_no_english_is_left_on_the_page(changed, keeper, read_in, code):
    records = {"Example Animal Hospital", "Rex", "Juno (2)", "Dog", "Cat", "Beagle", "Manx cross"}
    records |= {"Tabby", "One torn ear", "Black, {white} (left)", "AB 12", CHIP, REASON}
    records |= {"Black, {white} (left) One torn ear", "Robin Placeholder"}
    # A scheme may have the same name in both languages.
    schemes = {name_in(code, SCHEME_NAMES, scheme) for scheme in ("microchip", "tattoo")}
    records |= schemes | {f"({name})" for name in schemes}
    records |= {changed.number, keeper.get_full_name(), keeper.username}
    pages = [read_in(each, keeper).get(url_of(changed)) for each in ("en", code)]
    english, own = (main_part(page)[1] for page in pages)
    assert {INACTIVE, "Animal changed", BASIS, "Not shown"} <= texts(english)
    left = left_in_english(english, own, records)
    assert left <= {text for text, same in SAME if same == code}


def test_the_language_changes_no_permission_and_adds_no_queries(
    changed, practice, keeper, make_user, read_in
):
    link = f'href="{reverse("animal:edit", args=[changed.pk])}"'
    for user, status, offered in (
        (keeper, 200, True),
        (make_user("reader", "billing"), 200, False),
        (make_user("hospital-portal", client=practice), 403, False),
        (make_user("nobody"), 403, False),
    ):
        counts = []
        for code in ("en", "ar"):
            client = read_in(code, user)
            client.get(url_of(changed))
            with CaptureQueriesContext(connection) as queries:
                page = client.get(url_of(changed))
            counts.append(len(queries))
            assert page.status_code == status
            assert (link in page.content.decode()) is offered
        assert counts[0] == counts[1]
