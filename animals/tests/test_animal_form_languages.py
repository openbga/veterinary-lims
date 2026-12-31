"""The forms that add or change an animal and its identifiers in the person's language
(core.language): their titles, sections, fields, help, choices, buttons, notices, the comparison of
animals, an identifier's history, what the page's script says and every refusal a person can meet
are translated, while names, identifiers, numbers and reasons stay as entered."""

import datetime
import json
import re
from html import escape, unescape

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
from animals import animal_views, services
from animals.forms import AGE_NOT_CHOSEN, BREED_HELP, NO_BREED
from animals.models import (
    BREED_TWICE,
    FORMAT_ERRORS,
    KEY_TOO_LONG,
    NO_LETTER_OR_DIGIT,
    Animal,
    AnimalIdentifier,
    Breed,
    Species,
)
from animals.services import NO_CHANGE, add_identifier, create_animal, update_identifier
from animals.vocabulary import SEX_NOT_OFFERED, AgeUnit
from animals.wording import PLURAL_COUNTS, SCHEME_NAMES, SEX_COLUMN_NAMES, worded_age
from clients.models import Client
from core.forms import (
    NULL_CHARACTERS,
    TOO_LONG,
    TOO_MANY_DIGITS,
    TOO_MANY_PLACES,
    TOO_MANY_WHOLE_DIGITS,
)
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
DIALOG = {"X-VR-Form": "1", "HX-Request": "true"}
NEW = reverse("animal:create")
CHECK = reverse("animal:identifier-check")
CHIP = "985112003456789"
CHIP_SPACED = "985 112 003 456 789"
REASON = "Read again (page 2)."
REQUIRED = "This field is required."
NOT_OFFERED = "Select a valid choice. That choice is not one of the available choices."
DIFFERENT = "This is a different animal: save anyway"
NAMESAKE = "Not the animal with the same name: save anyway"
ADVICE = "If this is a different animal, tick the box at the end of the form and save again."
HELD = "{scheme} {value} is held by {animals}."
IDENTIFIER_HELP = (
    "Exactly as written, apart from spaces before or after it. Compared by its letters and digits "
    "only. An AIN is 15 digits; a microchip number 9 to 15 digits."
)
SPAN = "{fewest} to {most}"
# Written the same in these languages.
SAME = {
    ("Animal", "es"),
    ("Animal", "fr"),
    ("Animal", "pt"),
    ("Error", "es"),
    ("Error:", "es"),
    ("Corrections", "fr"),
    ("Status", "id"),
}
DETAILS = (
    ("Animal", None),
    ("Animal name", None),
    ("The name the client uses. Leave blank for an animal known by its identifiers.", None),
    ("Species", "one animal"),
    ("Breed", None),
    (BREED_HELP, None),
    (NO_BREED, None),
    ("Breed as written", None),
    ("For a breed not on the species' list, or a cross, as the submitter wrote it.", None),
    ("Sex", None),
    ("Colour and markings", None),
    ("As the submitter describes them, for example Black and tan, white blaze.", None),
    ("Age", "form section"),
    ("How is the age known?", None),
    ("Only the fields of your choice are kept.", None),
    ("Date of birth known", None),
    ("Estimated age only", None),
    ("Not known", "animal age"),
    ("Date of birth", None),
    (
        "Give a date of birth, or an estimated age and the day it was given (today when left "
        "blank).",
        None,
    ),
    ("Estimated age", None),
    ("When the date of birth is not known.", None),
    ("Age unit", None),
    ("Unit", "animal age"),
    ("Days", "age unit"),
    ("Weeks", "age unit"),
    ("Months", "age unit"),
    ("Years", "age unit"),
    ("Age given on", None),
    ("The day the estimate was true, so the age can be worked out on later days.", None),
    ("Owner", None),
    ("Owner's name", None),
    ("For a practice's patient. Not shown in the change history.", None),
)
ADDING = (
    ("Client organization", None),
    ("The practice whose patient it is, or the producer or owner. It never changes.", None),
    ("Choose a species", None),
    ("Identifier", None),
    ("Identifier scheme", None),
    ("No identifier yet", None),
    (IDENTIFIER_HELP, None),
)
CHANGE = (
    ("Status", None),
    ("Change record", None),
    ("Reason for change", None),
    ("Kept with the change in the record's history.", None),
    ("Save changes", None),
)
CHANGING = (
    *CHANGE,
    ("Active", "animal status"),
    (
        "Clear to deactivate the animal. It stays on the records that name it and is no longer "
        "offered for new ones.",
        None,
    ),
)
COMPARED = (
    ("Detail", "compared animals"),
    ("This entry", None),
    ("Species", "one animal"),
    ("Breed", None),
    ("Sex", None),
    ("Age today", None),
    ("Owner's name", None),
    ("Colour and markings", None),
    ("Last accession", None),
)


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en" or (text, code) in SAME), f"{code}: {text!r}"
    return shown(own)


def name_in(code, names, value):
    with translation.override(code):
        return str(names[value])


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


def in_the_language(page, code, title):
    """The page's body: the page says that it is in the language `code` and has `title`."""
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en") and 'lang="en"' not in tag
    assert f"<title>{title} · " in page.content.decode()
    return body


def attribute(body, name):
    return json.loads(unescape(re.search(rf'{name}="([^"]*)"', body).group(1)))


def edit(animal):
    return reverse("animal:edit", args=[animal.pk])


def adding(animal):
    return reverse("animal:identifier-add", args=[animal.pk])


def changing(identifier):
    return reverse("animal:identifier-edit", args=[identifier.animal_id, identifier.pk])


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
        markings="Tricolour",
        owner_name="Quincy Placeholder",
        identifiers=[("microchip", CHIP_SPACED)],
    )


@pytest.fixture
def chip(rex):
    return rex.identifiers.get()


@pytest.fixture
def typed(practice, dog):
    return {
        "client": practice.pk,
        "species": dog.pk,
        "sex": "female",
        "name": "Juno (2)",
        "markings": "Black, {white}",
        "age_known": "unknown",
    }


def changes(animal, **given):
    return {
        "name": animal.name,
        "species": animal.species_id,
        "breed": animal.breed_id or "",
        "breed_text": animal.breed_text,
        "sex": animal.sex,
        "birth_date": animal.birth_date.isoformat() if animal.birth_date else "",
        "markings": animal.markings,
        "owner_name": animal.owner_name,
        "expected_revision": animal.revision,
        "is_active": "on",
        "reason": REASON,
        **given,
    }


def saved_anyway(save, **given):
    """What the service `save` records once the person confirmed the notice it raised."""
    with pytest.raises(services.DuplicateIdentifier) as notice:
        save(**given)
    return save(**given, confirm_duplicates=True, confirmation=notice.value.confirmation)


def confirmed(page, given):
    """`given` posted again with the box the `page` offers ticked."""
    form = page.context["form"]
    boxes = [n for n in ("confirm_duplicates", "confirm_namesakes") if n in form.fields]
    assert boxes
    offered = {f"{name}_offered": form[f"{name}_offered"].value() for name in boxes}
    return {**given, **offered, **dict.fromkeys(boxes, "on")}


# --- The four forms ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_an_animal(practice, dog, beagle, keeper, read_in, code):
    Client.objects.filter(pk=practice.pk).update(name="Clinic {animal} <2>")
    client = read_in(code, keeper)
    title, record = own_words(code, "New animal"), own_words(code, "Record animal")
    for url in (NEW, f"{NEW}?client={practice.pk}"):
        body = in_the_language(client.get(url), code, title)
        assert re.search(rf"<h1[^>]*>\s*{re.escape(title)}\s*</h1>", body)
        assert re.search(rf"<button[^>]*>\s*{re.escape(record)}\s*</button>", body)
        words = {own_words(code, *each) for each in (*DETAILS, *ADDING)}
        words |= {name_in(code, SEX_COLUMN_NAMES, sex) for sex in SEX_COLUMN_NAMES}
        words |= {name_in(code, SCHEME_NAMES, scheme) for scheme in SCHEME_NAMES}
        assert words <= texts(body), words - texts(body)
        assert {"Dog", "Beagle"} <= texts(body)  # records stay as entered
        assert own_words(code, "Reason for change") not in texts(body)
        organization = '<span class="vr-id-text">Clinic {animal} &lt;2&gt;</span>'
        assert (organization in body) is (url != NEW)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_changes_an_animal(rex, keeper, read_in, code):
    Animal.objects.filter(pk=rex.pk).update(name="<b>Rex</b> {0} (3)")
    rex.refresh_from_db()
    safe = escape(rex.label)
    text = own_words(code, "Edit {animal}")
    client = read_in(code, keeper)
    body = in_the_language(client.get(edit(rex)), code, text.replace("{animal}", safe))
    # The name stays as entered and is set apart, so that it keeps its order right to left.
    apart = f'<span class="vr-id-text">{safe}</span>'
    assert f'<h1 class="vr-page-title">{text.replace("{animal}", apart)}</h1>' in body
    record = reverse("animal:detail", args=[rex.pk])
    assert f'<a href="{record}">{apart}</a>' in body and "<b>Rex" not in body
    about = own_words(
        code, "{number} of {organization}. The number and the organization never change."
    )
    about = about.replace("{number}", rex.number).replace("{organization}", rex.client.name)
    assert re.sub(r"\s", "", about) in re.sub(r"\s", "", shown(body))
    words = {own_words(code, *each) for each in (*DETAILS, *CHANGING)}
    words |= {own_words(code, "Animals"), own_words(code, "Edit", "breadcrumb")}
    assert words <= texts(body), words - texts(body)
    assert not {own_words(code, "Identifier scheme"), own_words(code, "Record animal")} & texts(
        body
    )
    notice = own_words(code, animal_views.INACTIVE_ANIMAL)
    assert notice not in texts(body)
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    body = main_part(client.get(edit(rex)))[1]
    assert {notice, own_words(code, "Inactive", "animal status")} <= texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_adds_an_identifier(rex, keeper, read_in, code):
    Animal.objects.filter(pk=rex.pk).update(name="Rex {animal} <2>")
    client = read_in(code, keeper)
    title = own_words(code, "Add identifier")
    body = in_the_language(client.get(adding(rex)), code, title)
    assert len(re.findall(rf">\s*{re.escape(title)}\s*<", body)) >= 3  # trail, heading, button
    words = {own_words(code, *each) for each in (("Identifier", None), (IDENTIFIER_HELP, None))}
    words |= {own_words(code, "Choose a scheme"), own_words(code, "Scheme", "animal identifier")}
    words |= {name_in(code, SCHEME_NAMES, scheme) for scheme in SCHEME_NAMES}
    assert words <= texts(body), words - texts(body)
    usual = own_words(code, "Usual for {species}").replace(
        "{species}", "dog" if code == "en" else "Dog"
    )
    assert f'<optgroup label="{usual}">' in body
    assert f'<optgroup label="{own_words(code, "Other schemes")}">' in body
    number = f'<span class="vr-id">{rex.number}</span>'
    name = f'<span class="vr-id-text">{number} Rex {{animal}} &lt;2&gt;</span>'
    link = f'<a href="{reverse("animal:detail", args=[rex.pk])}">{name}</a>'
    assert own_words(code, "For {animal}.", "new identifier").replace("{animal}", link) in body
    inactive = own_words(code, "%(animal)s is inactive. Reactivate it before adding identifiers.")
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    rex.refresh_from_db()
    body = main_part(client.get(adding(rex)))[1]
    assert own_words(code, "Animal inactive") in texts(body)
    said = inactive.replace("%(animal)s", f'<span class="vr-id-text">{escape(rex.label)}</span>')
    assert said in body


@pytest.mark.parametrize("code", EVERY)
def test_the_form_that_changes_an_identifier_and_its_history(rex, chip, keeper, read_in, code):
    client = read_in(code, keeper)
    scheme = name_in(code, SCHEME_NAMES, "microchip")
    text = own_words(code, "Edit {identifier}")
    title = text.replace("{identifier}", f"{scheme} {CHIP_SPACED}")
    body = in_the_language(client.get(changing(chip)), code, title)
    apart = f'{scheme} <span class="vr-id-text">{CHIP_SPACED}</span>'
    assert f'<h1 class="vr-page-title">{text.replace("{identifier}", apart)}</h1>' in body
    words = {own_words(code, *each) for each in CHANGE}
    words |= {
        own_words(code, "Active", "identifier status"),
        own_words(
            code,
            "Clear to deactivate an identifier written wrongly or no longer carried. Add the "
            "right one on the animal's page.",
        ),
        own_words(code, "Animal identifier added", "history"),
        own_words(code, "History"),
    }
    assert words <= texts(body), words - texts(body)
    never = own_words(
        code,
        "{scheme} {value} of {animal}. An identifier's value never changes: deactivate one "
        "written wrongly and add the right one.",
    )
    never = never.replace("{scheme}", scheme).replace("{value}", CHIP_SPACED)
    never = never.replace("{animal}", f"{rex.number} Rex")
    assert re.sub(r"\s", "", never) in re.sub(r"\s", "", shown(body))
    update_identifier(
        actor=keeper, identifier_id=chip.pk, expected_revision=1, is_active=False, reason=REASON
    )
    body = main_part(client.get(changing(chip)))[1]
    assert {
        own_words(code, animal_views.INACTIVE_IDENTIFIER),
        own_words(code, "Inactive", "identifier status"),
        own_words(code, "Animal identifier updated", "history"),
    } <= texts(body)
    assert REASON in shown(body)


# --- Animals that may be the same one ---------------------------------------------------------


def held_words(code, value, *animals):
    """The notice's sentence in the language `code`: the `animals` that hold the microchip."""
    links = (
        f'<a href="{reverse("animal:detail", args=[a.pk])}">'
        f'<span class="vr-id-text">{escape(str(a))}</span></a>'
        for a in animals
    )
    text = own_words(code, HELD).replace("{scheme}", name_in(code, SCHEME_NAMES, "microchip"))
    text = text.replace("{value}", f'<span class="vr-id">{escape(value)}</span>')
    with translation.override(code):
        return text.replace("{animals}", translation.gettext(", ").join(links))


def table_shows(body, code, animal):
    """The comparison names each detail, and says the sex and age in words."""
    words = {own_words(code, *each) for each in COMPARED}
    assert words <= texts(body), words - texts(body)
    with translation.override(code):
        age = worded_age(animal.age_at(timezone.localdate()))
    assert {name_in(code, SEX_COLUMN_NAMES, animal.sex), age, "Beagle", "Tricolour"} <= texts(body)
    assert (age == str(animal.age_at(timezone.localdate()).describe())) is (code == "en")


@pytest.mark.parametrize("code", EVERY)
def test_an_identifier_already_held_names_the_animals_and_asks(rex, typed, keeper, read_in, code):
    client = read_in(code, keeper)
    given = {**typed, "identifier_scheme": "microchip", "identifier_value": CHIP}
    page = client.post(NEW, given)
    body = main_part(page)[1]
    assert held_words(code, CHIP, rex) in body
    label = own_words(code, "This animal beside those holding the identifier")
    assert f'aria-label="{escape(label)}"' in body
    words = {own_words(code, each) for each in ("Check identifier", ADVICE, DIFFERENT)}
    words |= {
        own_words(code, "Another active animal of this organization holds this identifier."),
        own_words(code, "Confirm", "form section"),
    }
    assert words <= texts(body), words - texts(body)
    table_shows(body, code, rex)
    use = own_words(code, "Use %(animal)s", "existing animal")
    assert use.replace("%(animal)s", str(rex)) in shown(body)
    assert 'value="Juno (2)"' in body and "Black, {white}" in body  # what was typed is there
    assert client.post(NEW, confirmed(page, given)).status_code == 302
    juno = Animal.objects.exclude(pk=rex.pk).get()
    # Two animals hold it: each is linked. On the identifier's own form they are opened, not used.
    third = create_animal(actor=keeper, client_id=rex.client_id, species=rex.species, name="Vega")
    given = {"scheme": "microchip", "value": CHIP}
    page = client.post(adding(third), given)
    body = main_part(page)[1]
    assert held_words(code, CHIP, rex, juno) in body
    opened = own_words(code, "Open %(animal)s", "existing animal")
    assert opened.replace("%(animal)s", str(rex)) in shown(body)
    assert client.post(adding(third), confirmed(page, given)).status_code == 302
    assert third.identifiers.get().value == CHIP


@pytest.mark.parametrize("code", EVERY)
def test_an_animal_or_identifier_made_active_again_is_asked_about(rex, chip, keeper, read_in, code):
    client = read_in(code, keeper)
    twin = create_animal(actor=keeper, client_id=rex.client_id, species=rex.species, name="Twin")
    own = saved_anyway(
        add_identifier, actor=keeper, animal_id=twin.pk, scheme="microchip", value=CHIP
    )
    Animal.objects.filter(pk=twin.pk).update(is_active=False)
    twin.refresh_from_db()
    page = client.post(edit(twin), changes(twin, age_known="unknown"))
    body = main_part(page)[1]
    assert held_words(code, CHIP, rex) in body
    text = "Another active animal of this organization holds one of this animal's identifiers."
    assert {own_words(code, text), own_words(code, DIFFERENT)} <= texts(body)
    Animal.objects.filter(pk=twin.pk).update(is_active=True)
    AnimalIdentifier.objects.filter(pk=own.pk).update(is_active=False)
    given = {"is_active": "on", "expected_revision": own.revision, "reason": REASON}
    body = main_part(client.post(changing(own), given))[1]
    assert held_words(code, CHIP, rex) in body and own_words(code, DIFFERENT) in texts(body)


@pytest.mark.parametrize("code", EVERY)
def test_an_animal_of_the_same_name_is_asked_about(rex, chip, typed, keeper, read_in, code):
    AnimalIdentifier.objects.filter(pk=chip.pk).update(is_active=False)
    client = read_in(code, keeper)
    given = {**typed, "name": "REX", "owner_name": "Quincy Placeholder"}
    one = (
        "An active animal of this organization has the same name, species and owner, and no "
        "identifier tells them apart."
    )
    many = (
        "%(count)s active animals of this organization have the same name, species and owner, and "
        "no identifier tells them apart."
    )

    def said(count):
        if count == 1:
            return own_words(code, one)
        with translation.override(code):
            text = translation.ngettext(one.replace("An", "%(count)s"), many, count)
        assert (text == many) is (code == "en")
        return text % {"count": count}

    page = client.post(NEW, given)
    body = main_part(page)[1]
    words = {own_words(code, each) for each in ("Check animal", ADVICE, NAMESAKE)}
    words |= {said(1), own_words(code, "Confirm", "form section")}
    assert words <= texts(body), words - texts(body)
    label = own_words(code, "This animal beside those with the same name")
    assert f'aria-label="{escape(label)}"' in body
    table_shows(body, code, rex)
    assert client.post(NEW, confirmed(page, given)).status_code == 302
    assert said(2) in texts(main_part(client.post(NEW, given))[1])
    # More of them than the page sets side by side.
    for _number in range(4):
        create_animal(
            actor=keeper,
            client_id=rex.client_id,
            species=rex.species,
            name="Rex",
            owner_name="Quincy Placeholder",
        )
    page = client.post(NEW, given)
    count, first = page.context["namesake_count"], len(page.context["namesakes"])
    assert count == 6 and first < 6
    shows = "; the first %(shown)s are shown."
    single = one.replace("An active", "%(count)s active").replace("apart.", "apart" + shows)
    with translation.override(code):
        text = translation.ngettext(single, many.replace("apart.", "apart" + shows), count)
    assert text % {"count": count, "shown": first} in texts(main_part(page)[1])
    assert "%(" not in shown(main_part(page)[1])


@pytest.mark.parametrize("code", EVERY)
def test_the_identifier_check_as_typed(rex, keeper, read_in, code):
    client = read_in(code, keeper)
    asked = {"scheme": "microchip", "value": f" {CHIP} ", "client": rex.client_id}
    one = "%(scheme)s %(value)s is held by %(count)s active animal"
    many = f"{one}s"
    more = "; the first %(shown)s are shown."

    def said(count, first=None):
        end = "." if first is None else more
        with translation.override(code):
            text = translation.ngettext(one + end, many + end, count)
        assert (text in (one + end, many + end)) is (code == "en")
        scheme = name_in(code, SCHEME_NAMES, "microchip")
        return shown(
            text % {"scheme": scheme, "value": CHIP, "count": count, "shown": first}
        ).replace(" ", "")

    def fragment():
        page = client.get(CHECK, asked)
        assert page.status_code == 200
        return page.content.decode()

    body = fragment()
    assert said(1) in shown(body).replace(" ", "")
    assert f'<span class="vr-id">{CHIP}</span>' in body
    words = {
        own_words(code, "Already held in this organization."),
        own_words(code, "Saving asks you to confirm it is a different animal."),
    }
    assert words <= texts(body) or all(each in shown(body) for each in words)
    label = own_words(code, "Animals holding this identifier")
    assert f'aria-label="{escape(label)}"' in body
    table = {own_words(code, *each) for each in COMPARED if each[0] != "This entry"}
    assert table <= texts(body)
    # A value is shown as typed, never as markup: only a digit scheme's value is looked up here.
    add_identifier(actor=keeper, animal_id=rex.pk, scheme="tattoo", value="AB12")
    page = client.get(CHECK, {**asked, "scheme": "tattoo", "value": "<b>AB</b>-12"})
    assert "<b>AB" not in page.content.decode()
    for number in range(4):
        saved_anyway(
            create_animal,
            actor=keeper,
            client_id=rex.client_id,
            species=rex.species,
            name=f"Pup {number}",
            identifiers=[("microchip", CHIP)],
        )
    page = client.get(CHECK, asked)
    first = len(page.context["compared"])
    assert page.context["count"] == 5 and first < 5
    assert said(5, first) in shown(page.content.decode()).replace(" ", "")


# --- What the page's script says ---------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_the_script_is_given_the_languages_words(practice, dog, keeper, read_in, code):
    body = main_part(read_in(code, keeper).get(NEW))[1]
    words = attribute(body, "data-age-words")
    assert words["born"] == own_words(code, "{age} old today.")
    assert words["future"] == own_words(code, services.IN_FUTURE)
    assert words["estimated"] == own_words(code, "About {age}, as given on {date}.")
    assert words["unknown"] == own_words(code, "No age is recorded.")
    assert set(words["units"]) == set(AgeUnit.values)
    # Each unit reads as the server words the same age, in the plural form of its count.
    with translation.override(code):
        for category, count in PLURAL_COUNTS.items():
            forms = words["units"]["years"]
            text = forms.get(category, forms["other"]).replace("{count}", str(count))
            assert text == (
                translation.npgettext("animal age", "%(num)d year", "%(num)d years", count)
                % {"num": count}
            )
    assert (len(words["units"]["years"]) > 3) is (code == "ar")
    typed = attribute(body, "data-identifier-words")
    assert typed["counted"] == own_words(code, "{count} of {span} digits.")
    assert typed["read"] == own_words(code, "{count} digits, read as {number}.")
    formats = attribute(body, "data-identifier-formats")
    span = own_words(code, SPAN).replace("{fewest}", "9").replace("{most}", "15")
    assert (formats["ain"]["span"], formats["microchip"]["span"]) == ("15", span)
    for scheme, message in FORMAT_ERRORS.items():
        assert formats[scheme]["message"] == own_words(code, message)
    usual = attribute(body, "data-usual-schemes")[str(dog.pk)]
    assert usual["others"] == own_words(code, "Other schemes")
    assert usual["label"] == own_words(code, "Usual for {species}").replace(
        "{species}", "dog" if code == "en" else "Dog"
    )


# --- Nothing is left in English ----------------------------------------------------------------


def test_no_english_is_left_on_any_of_the_forms(rex, chip, typed, keeper, read_in):
    update_identifier(
        actor=keeper, identifier_id=chip.pk, expected_revision=1, is_active=False, reason=REASON
    )
    update_identifier(
        actor=keeper, identifier_id=chip.pk, expected_revision=2, is_active=True, reason=REASON
    )
    idle = create_animal(actor=keeper, client_id=rex.client_id, species=rex.species, name="Idle")
    Animal.objects.filter(pk=idle.pk).update(is_active=False)
    records = {"Example Animal Hospital", "Dog", "Beagle", "Rex", "Idle", "Tricolour", REASON, "*"}
    records |= {"Quincy Placeholder", "Juno (2)", "Black, {white}", rex.number, idle.number}
    records |= {
        str(rex),
        str(idle),
        CHIP,
        CHIP_SPACED,
        "keeper",
        "Example Animal Hospital (EXHOSP)",
    }
    held = {**typed, "identifier_scheme": "microchip", "identifier_value": CHIP}

    def pages(code):
        client = read_in(code, keeper)
        yield main_part(client.get(NEW))[1]
        yield main_part(client.get(f"{NEW}?client={rex.client_id}"))[1]
        yield main_part(client.post(NEW, held))[1]
        yield main_part(client.post(NEW, {**typed, "name": "Idle", "species": ""}))[1]
        yield main_part(client.get(edit(rex)))[1]
        yield main_part(client.get(edit(idle)))[1]
        yield main_part(client.get(adding(rex)))[1]
        yield main_part(client.get(adding(idle)))[1]
        yield main_part(client.post(adding(rex), {"scheme": "microchip", "value": "12"}))[1]
        yield main_part(client.get(changing(chip)))[1]
        asked = {"scheme": "microchip", "value": CHIP, "client": rex.client_id}
        yield client.get(CHECK, asked).content.decode()

    english = list(pages("en"))
    assert "Check identifier" in texts(english[2])
    for code in CHOSEN:
        same = {text for text, language in SAME if language == code}
        same |= {
            str(name)
            for names in (SCHEME_NAMES, SEX_COLUMN_NAMES)
            for value, name in names.items()
            if name_in(code, names, value) == name_in("en", names, value)
        }
        for number, body in enumerate(pages(code)):
            left = left_in_english(english[number], body, records)
            assert left <= same, (code, number, left - same)


# --- Refusals ----------------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_what_a_new_animal_is_refused_for(typed, dog, beagle, chicken, keeper, read_in, code):
    client = read_in(code, keeper)
    retired = Species.objects.create(
        code="DUCK", common_name="Duck", group="avian", is_active=False
    )
    layer = Breed.objects.create(species=chicken, name="Leghorn")
    farm = Client.objects.create(
        name="Example Farm", account_number="EXFARM", organization_type="producer"
    )
    tomorrow = (timezone.localdate() + datetime.timedelta(days=2)).isoformat()
    age, unit, day = "estimated_age_value", "estimated_age_unit", "estimated_age_given_on"
    estimate = {"age_known": "estimate", age: "2", unit: "years", day: "2026-01-02"}
    birth = {"age_known": "birth"}

    def limit(forms, most):
        with translation.override(code):
            text = str(forms % {"max": most})
        with translation.override("en"):
            assert (text == str(forms % {"max": most})) is (code == "en")
        return shown(text)

    cases = [
        ({"client": ""}, "client", REQUIRED),
        ({"species": ""}, "species", REQUIRED),
        ({"species": retired.pk}, "species", NOT_OFFERED),
        ({"breed": beagle.pk, "breed_text": "Cross"}, "breed_text", BREED_TWICE),
        ({"breed": layer.pk}, "breed", services.BREED_NOT_OFFERED),
        ({**birth, "birth_date": tomorrow}, "birth_date", services.IN_FUTURE),
        ({**birth, "birth_date": "soon"}, "birth_date", "Enter a valid date."),
        ({**estimate, day: tomorrow}, day, services.IN_FUTURE),
        ({**estimate, unit: ""}, unit, "Choose the unit of the estimated age."),
        ({**estimate, age: ""}, age, "Give the estimated age, or clear its unit."),
        (
            {**estimate, age: "", unit: ""},
            day,
            "Give the estimated age this day is for.",
        ),
        ({**estimate, "birth_date": "2020-01-02"}, "birth_date", AGE_NOT_CHOSEN["estimate"]),
        ({"birth_date": "2020-01-02"}, "birth_date", AGE_NOT_CHOSEN["unknown"]),
        (
            {"identifier_scheme": "tattoo"},
            "identifier_value",
            "Write the identifier, or clear its scheme.",
        ),
        ({"identifier_value": "AB12"}, "identifier_scheme", "Choose the identifier's scheme."),
        ({"name": "Ju\0no"}, "name", NULL_CHARACTERS),
        ({"client": farm.pk, "owner_name": "Quincy"}, "owner_name", services.OWNER_NOT_PRACTICE),
        (
            {"identifier_scheme": "tattoo", "identifier_value": "--"},
            "identifier_value",
            NO_LETTER_OR_DIGIT,
        ),
        *(
            ({"identifier_scheme": scheme, "identifier_value": "12"}, "identifier_value", message)
            for scheme, message in FORMAT_ERRORS.items()
        ),
    ]
    for given, field, message in cases:
        page = client.post(NEW, {**typed, **given})
        assert errors_of(page, field, code) == [own_words(code, message)], given
        assert "Black, {white}" in main_part(page)[1]  # what was typed is still there
    for value, forms, most in (
        ("1234567", TOO_MANY_DIGITS, 6),
        ("1.234", TOO_MANY_PLACES, 2),
        ("12345", TOO_MANY_WHOLE_DIGITS, 4),
    ):
        page = client.post(NEW, {**typed, **estimate, age: value})
        assert limit(forms, most) in errors_of(page, age, code)
    page = client.post(NEW, {**typed, **estimate, **birth})
    assert own_words(code, AGE_NOT_CHOSEN["birth"]) in errors_of(page, age, code)
    page = client.post(NEW, {**typed, **estimate, age: "old"})
    assert own_words(code, "Enter a number.") in errors_of(page, age, code)
    page = client.post(NEW, {**typed, "identifier_scheme": "tattoo", "identifier_value": "A" * 61})
    with translation.override(code):
        wanted = shown(str(TOO_LONG % {"limit_value": 60, "show_value": 61}))
    assert wanted in errors_of(page, "identifier_value", code)
    # A sex the species does not offer names those it does, and the species as entered.
    page = client.post(NEW, {**typed, "species": chicken.pk, "sex": "female_spayed"})
    names = [name_in(code, SEX_COLUMN_NAMES, sex) for sex in ("male", "female", "unknown")]
    if code == "en":
        wanted = "Choose a sex offered for chicken: male, female, unknown."
    else:
        wanted = own_words(code, SEX_NOT_OFFERED).replace("%(species)s", "Chicken")
        wanted = wanted.replace("%(sexes)s", in_words(code, ", ").join(names))
    assert errors_of(page, "sex", code) == [shown(wanted)]
    assert not Animal.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_negative_estimate_is_refused(typed, keeper, read_in, code):
    page = read_in(code, keeper).post(
        NEW,
        {
            **typed,
            "age_known": "estimate",
            "estimated_age_value": "-1",
            "estimated_age_unit": "years",
        },
    )
    message = "An estimated age needs its number, its unit and the day it was given."
    assert own_words(code, message) in shown(main_part(page)[1])
    assert not Animal.objects.exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_a_change_of_an_animal_is_refused_for(rex, keeper, read_in, code):
    client, url = read_in(code, keeper), edit(rex)
    assert errors_of(client.post(url, changes(rex)), None, code) == [own_words(code, NO_CHANGE)]
    page = client.post(url, changes(rex, name="Max", reason=" "))
    assert errors_of(page, "reason", code) == [own_words(code, REQUIRED)]
    Animal.objects.filter(pk=rex.pk).update(revision=5)
    changed = [own_words(code, services.ANIMAL_CHANGED)]
    page = client.post(url, changes(rex, name="Max"))
    assert errors_of(page, None, code) == changed and REASON in main_part(page)[1]
    # The form's own check fails too, or the hidden revision is gone: said once, above the form.
    assert errors_of(client.post(url, changes(rex, species="")), None, code) == changed
    for revision in ("", "five"):
        page = client.post(url, changes(rex, name="Max", expected_revision=revision))
        assert errors_of(page, None, code) == changed
    rex.refresh_from_db()
    assert (rex.name, rex.revision) == ("Rex", 5)
    assert not AuditEvent.objects.filter(action="animal.updated").exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_an_identifier_is_refused_for(rex, chip, keeper, read_in, code):
    client = read_in(code, keeper)
    twice = "This animal already has this identifier."
    for given, field, message in (
        ({"scheme": "", "value": "AB12"}, "scheme", REQUIRED),
        ({"scheme": "tattoo", "value": " "}, "value", REQUIRED),
        ({"scheme": "microchip", "value": "12"}, "value", FORMAT_ERRORS["microchip"]),
        ({"scheme": "tattoo", "value": "--"}, "value", NO_LETTER_OR_DIGIT),
        # Longer than the comparison once its letters are spelled out.
        ({"scheme": "tattoo", "value": "\ufdfa" * 60}, "value", KEY_TOO_LONG),
        ({"scheme": "microchip", "value": CHIP}, None, twice),
    ):
        page = client.post(adding(rex), given)
        shown_errors = shown(main_part(page)[1])
        assert page.status_code == 200 and own_words(code, message) in shown_errors, given
        if field:
            assert errors_of(page, field, code) == [own_words(code, message)]
    given = {"is_active": "on", "expected_revision": chip.revision, "reason": REASON}
    url = changing(chip)
    assert errors_of(client.post(url, given), None, code) == [own_words(code, NO_CHANGE)]
    page = client.post(url, {**given, "is_active": "", "reason": " "})
    assert errors_of(page, "reason", code) == [own_words(code, REQUIRED)]
    changed = [own_words(code, services.IDENTIFIER_CHANGED)]
    for revision in ("7", "", "seven"):
        page = client.post(url, {**given, "is_active": "", "expected_revision": revision})
        assert errors_of(page, None, code) == changed
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    AnimalIdentifier.objects.filter(pk=chip.pk).update(is_active=False)
    inactive = own_words(code, services.ANIMAL_INACTIVE)
    for page in (
        client.post(adding(rex), {"scheme": "tattoo", "value": "AB12"}),
        client.post(url, given),
    ):
        assert page.status_code == 200 and inactive in shown(main_part(page)[1])
    assert rex.identifiers.count() == 1


@pytest.mark.parametrize("code", EVERY)
def test_what_changed_while_the_form_was_checked_is_refused(
    typed, practice, dog, keeper, read_in, monkeypatch, code
):
    """What the form offered is gone when the service reads it again."""
    client, create = read_in(code, keeper), services.create_animal
    for model, record, field, message in (
        (Species, dog, "species", services.SPECIES_NOT_OFFERED),
        (Client, practice, None, services.CLIENT_INACTIVE),
    ):

        def after(model=model, record=record, **given):
            model.objects.filter(pk=record.pk).update(is_active=False)
            return create(**given)

        monkeypatch.setattr(animal_views, "create_animal", after)
        page = client.post(NEW, typed)
        model.objects.filter(pk=record.pk).update(is_active=True)
        assert own_words(code, message) in shown(main_part(page)[1])
        if field:
            assert errors_of(page, field, code) == [own_words(code, message)]
    assert not Animal.objects.exists()


# --- What stays the same -----------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_what_is_kept_is_the_same_in_every_language(typed, keeper, read_in, code):
    client = read_in(code, keeper)
    page = client.post(
        NEW,
        {
            **typed,
            "age_known": "estimate",
            "estimated_age_value": "2.5",
            "estimated_age_unit": "months",
            "estimated_age_given_on": "2026-12-01",
            "identifier_scheme": "microchip",
            "identifier_value": CHIP_SPACED,
        },
        follow=True,
    )
    animal = Animal.objects.get()
    # The animal's own page is still in English, and so is what it confirms.
    tag, body = main_part(page)
    assert ('lang="en"' in tag) is (code != "en")
    assert animal.number in shown(body) and "Female" in texts(body)
    page = client.post(
        edit(animal),
        changes(
            animal,
            sex="male",
            age_known="unknown",
        ),
        follow=True,
    )
    assert "Changes recorded with their reason." in shown(main_part(page)[1])
    created = AuditEvent.objects.get(action="animal.created")
    updated = AuditEvent.objects.get(action="animal.updated")
    added = AuditEvent.objects.get(action="animal_identifier.added")
    assert (created.after["sex"], created.after["estimated_age_unit"]) == ("female", "months")
    assert created.after["estimated_age_value"] == "2.50"
    assert (updated.after["sex"], updated.reason) == ("male", REASON)
    assert (added.after["scheme"], added.after["value"]) == ("microchip", CHIP_SPACED)


def test_the_animals_own_page_and_the_list_stay_in_english(rex, keeper, read_in):
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    client = read_in("ar", keeper)
    for url in (reverse("animal:detail", args=[rex.pk]), reverse("animal:list")):
        assert 'lang="en"' in main_part(client.get(url))[0]
    body = main_part(client.get(reverse("animal:detail", args=[rex.pk])))[1]
    assert {animal_views.INACTIVE_ANIMAL, "Castrated male"} <= texts(body)


def test_the_dialog_says_the_forms_language(rex, chip, keeper, read_in):
    client = read_in("ar", keeper)
    for url in (NEW, edit(rex), adding(rex), changing(chip)):
        body = client.get(url, headers=DIALOG).content.decode()
        assert "<html" not in body and re.search(r'<section lang="ar"[^>]* data-vr-form-page', body)


def test_the_words_add_no_queries(rex, chip, typed, keeper, read_in):
    held = {**typed, "identifier_scheme": "microchip", "identifier_value": CHIP}
    check = f"{CHECK}?scheme=microchip&value={CHIP}&client={rex.client_id}"

    def asked(code, url, data):
        client = read_in(code, keeper)
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            page = client.get(url) if data is None else client.post(url, data)
        assert page.status_code == 200
        return len(queries)

    for url, data in (
        (NEW, None),
        (NEW, held),
        (edit(rex), None),
        (adding(rex), None),
        (changing(chip), None),
        (check, None),
    ):
        assert asked("ar", url, data) == asked("en", url, data), url


def test_a_label_reads_in_the_language_active_when_the_form_is_drawn(rex, keeper, read_in):
    """The labels are declared once for the process: one person's language never stays in them."""
    for code in ("ar", "en", "fr"):
        body = main_part(read_in(code, keeper).get(edit(rex)))[1]
        wanted = (("Animal name", None), ("Weeks", "age unit"), ("Active", "animal status"))
        assert {own_words(code, *each) for each in wanted} <= texts(body)


def test_the_language_changes_no_permission(rex, chip, typed, practice, make_user, read_in):
    for user in (make_user("reader", "billing"), make_user("clinic-portal", client=practice)):
        client = read_in("fr", user)
        for url in (NEW, edit(rex), adding(rex), changing(chip)):
            assert client.get(url).status_code == client.post(url, typed).status_code == 403
        asked = {"scheme": "microchip", "value": CHIP, "client": practice.pk}
        assert client.get(CHECK, asked).status_code == 403
    assert Animal.objects.count() == 1
