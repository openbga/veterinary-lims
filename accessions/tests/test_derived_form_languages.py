"""The forms that record and correct a derived specimen in the person's language (core.language):
what they show, offer and refuse, and what they say when typing is given back after a sign-in.
Identifiers, animals, specimen types, tests and reasons stay as entered."""

import datetime
import re

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.html import escape

from accessions import derived, derived_views, orders, pool_rules, specimens
from accessions.days import laboratory_date, laboratory_today
from accessions.derived import add_derived_specimen, correct_derived_specimen
from accessions.derived_forms import TYPE_NOT_SHOWN, DerivedSpecimenForm
from accessions.models import Subject
from accessions.registry import Registry
from accessions.services import cancel_accession
from accessions.specimen_forms import SHOWN_STALE
from accessions.specimen_models import PERSON_NOTE, DerivedKind, Specimen
from accessions.specimen_wording import KIND_NAMES
from accessions.specimens import correct_specimen
from catalog.models import SpecimenType
from catalog.services import update_specimen_type
from core.forms import REASON_HELP
from core.language import LANGUAGE_KEY
from core.models import AuditEvent, UserPreference
from results.findings import KIND_IN_USE

from .language_fixtures import CHOSEN, in_words, left_in_english, main_part, shown, texts
from .order_fixtures import place
from .pool_fixtures import store
from .specimens.test_verify_recovery import RecordForm, recover

pytest_plugins = [
    "accessions.tests.order_fixtures",
    "accessions.tests.language_fixtures",
    "accessions.tests.pool_fixtures",
]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
KIND = "derived specimen"
REASON = "Checked the preparation log."


def words(code, text, context=None, **values):
    """`text` in the language `code`, which must have words of its own for it, as shown."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return plain(own % values if values else own)


def plain(text):
    """Without markup, or the marks that set a record apart where markup cannot."""
    return re.sub("[\u2066\u2069]", "", shown(text)).strip()


def url_of(page, specimen):
    return reverse(f"accessions:derived-{page}", args=[specimen.pk])


def body_in(page, code):
    """The <main> of `page`, which says it is in `code` and holds no part marked English."""
    assert page.status_code == 200
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) if code != "en" else ("lang=" not in tag)
    assert 'lang="en"' not in body
    return body


def derive(actor, parent, kind_of, **changes):
    parent.refresh_from_db()
    values = {
        "actor": actor,
        "parent_id": parent.pk,
        "expected_revision": parent.revision,
        "specimen_type": kind_of,
        "type_shown": kind_of.name,
        "kind": DerivedKind.ALIQUOT,
        "made_on": laboratory_today(),
    }
    return add_derived_specimen(**(values | changes))


def typed(client, url, **given):
    page = client.get(url)
    assert page.status_code == 200
    return RecordForm(page.content.decode()).values | given


def refusals(client, url, data, *apart):
    """What the form says when `data` is refused: of the whole form, and of each field. Right to
    left, each record in `apart` is set apart: the sentence around it runs the other way."""
    page = client.post(url, data)
    assert page.status_code == 200, page.headers.get("Location")
    with translation.override(page.headers["Content-Language"]):
        errors = page.context["form"].errors
        said = {name: [plain(str(text)) for text in found] for name, found in errors.items()}
    body = main_part(page)[1]
    if page.headers["Content-Language"] in ("ar", "ur"):
        assert all(f"\u2066{record}\u2069" in body for record in apart)
    body = plain(body)
    assert said and all(text in body for found in said.values() for text in found)
    return said


@pytest.fixture
def child(cs, specimen, edta):
    return derive(cs, specimen, edta)


@pytest.fixture
def older(receive, rex, add, monkeypatch):
    """A specimen whose accession came in three days ago."""
    received = timezone.now() - datetime.timedelta(days=3)
    with monkeypatch.context() as patched:
        patched.setattr(timezone, "now", lambda: received)
        accession = receive(animals=[rex], collected_on=laboratory_date(received))
        subject = Subject.objects.get(accession=accession)
        return add(
            accession_id=accession.pk,
            subject=subject.pk,
            decision="accepted",
            is_demonstration=True,
        )


# --- What the forms show ------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
@pytest.mark.parametrize("name", ["add", "correct"])
def test_each_form_is_in_the_persons_language(
    specimen, child, sup, edta, serum, read_in, name, code
):
    record = specimen if name == "add" else child
    english = body_in(read_in("en", sup).get(url_of(name, record)), "en")
    page = read_in(code, sup).get(url_of(name, record))
    body = body_in(page, code)
    said = plain(body)
    title, submit = (
        ("Add derived specimen", "Record derived specimen")
        if name == "add"
        else ("Correct derived specimen", "Save corrections")
    )
    title = words(code, title)
    assert plain(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)) == title
    assert f"<title>{title} · OpenBGA Veterinary LIMS</title>" in page.content.decode()
    assert words(code, submit) in texts(body)
    wanted = [
        words(code, "Accessions"),
        words(code, "Preparation") if code != "fr" else "Préparation",
        words(code, "Kind", KIND),
        words(code, "Choose what was made"),
        *(words(code, kind.label, KIND) for kind in DerivedKind),
        words(code, "Specimen type"),
        words(code, "Choose the specimen type"),
        words(code, "Choose the type of the material made. Tests are offered for this type."),
        words(code, "Date made"),
    ]
    if name == "correct":
        wanted += [
            words(code, "Change record"),
            words(code, "Reason for correction"),
            plain(
                in_words(code, "{first} {second}", "two sentences").format(
                    first=words(code, REASON_HELP), second=words(code, PERSON_NOTE)
                )
            ),
        ]
    for text in wanted:
        assert text in said, text
    for record_shown in (specimen.code, specimen.subject.label, edta.name, serum.name):
        assert record_shown in said
    if code != "en":
        records = {
            *SpecimenType.objects.values_list("name", flat=True),
            specimen.accession.number,
            specimen.code,
            child.code,
            specimen.subject.label,
            "*",
        }
        assert left_in_english(english, body, records) == set()


def test_in_english_the_forms_read_as_before(specimen, child, sup, read_in):
    client = read_in("en", sup)
    label = specimen.subject.label
    add = plain(body_in(client.get(url_of("add", specimen)), "en"))
    assert f"Parent specimen {specimen.code} · {label} ." in add
    correct = plain(body_in(client.get(url_of("correct", child)), "en"))
    assert f"Derived specimen {child.code} . Parent specimen {specimen.code} · {label} ." in correct
    choices = DerivedSpecimenForm(pk=1, correcting=False).fields["kind"].choices
    assert [(value, str(label)) for value, label in choices][1:] == DerivedKind.choices
    assert list(KIND_NAMES) == list(DerivedKind)


@pytest.mark.parametrize("code", EVERY)
def test_a_demonstration_specimen_and_a_retired_type(add, edta, cs, sup, read_in, code):
    specimen = add(decision="accepted", is_demonstration=True)
    child = derive(cs, specimen, edta)
    update_specimen_type(
        actor=sup,
        specimen_type_id=edta.pk,
        expected_revision=edta.revision,
        reason="Retired the local description.",
        is_active=False,
    )
    body = body_in(read_in(code, sup).get(url_of("correct", child)), code)
    said, mark = plain(body), words(code, "(demonstration)")
    for row in (specimen, child):
        assert f"{row.code} {mark}" in said
    assert f"{edta.name} {words(code, '(retired)', 'specimen type')}" in said


def test_records_are_set_apart_right_to_left(specimen, child, edta, sup, read_in):
    body = body_in(read_in("ar", sup).get(url_of("correct", child)), "ar")
    for row in (specimen, child):
        assert f'<span class="vr-id-text">{row.code}</span>' in body
    assert f'<span class="vr-id-text">{escape(specimen.subject.label)}</span>' in body
    assert f"\u2066{edta.name}\u2069" in body
    left = body_in(read_in("es", sup).get(url_of("correct", child)), "es")
    assert "\u2066" not in left


@pytest.mark.parametrize("code", EVERY)
def test_markup_and_percent_signs_in_a_type_are_shown_as_written(
    specimen, edta, serum, sup, read_in, code
):
    name = "<b>Swab</b> 5% %s %(x)s {0}"
    client = read_in(code, sup)
    url = url_of("add", specimen)
    data = typed(client, url, kind="aliquot", specimen_type=edta.pk, made_on=laboratory_today())
    update_specimen_type(
        actor=sup,
        specimen_type_id=edta.pk,
        expected_revision=edta.revision,
        reason="Use the revised name.",
        name=name,
    )
    page = client.post(url, data)
    body = body_in(page, code)
    assert "<b>Swab" not in body and escape(name) in body
    assert words(
        code, specimens.TYPE_RENAMED, name=name.replace("<b>", "").replace("</b>", "")
    ) in (plain(body.replace("&lt;b&gt;", "").replace("&lt;/b&gt;", "")))


@pytest.mark.parametrize("code", EVERY)
@pytest.mark.parametrize("name", ["add", "correct"])
def test_a_record_changed_meanwhile_shows_its_current_details(
    cs, sup, specimen, child, edta, serum, read_in, name, code
):
    client = read_in(code, sup)
    record = specimen if name == "add" else child
    url = url_of(name, record)
    data = typed(client, url, kind="block", specimen_type=edta.pk, made_on=laboratory_today())
    data["reason"] = REASON
    correct_derived_specimen(
        actor=sup,
        specimen_id=child.pk,
        expected_revision=child.revision,
        parent_revision=specimen.revision,
        specimen_type=serum.pk,
        type_shown=serum.name,
        kind=DerivedKind.SLIDE,
        made_on=child.made_on,
        reason=REASON,
    )
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Recounted the tubes.",
        containers=3,
    )
    page = client.post(url, data)
    body = body_in(page, code)
    said = plain(body)
    assert said.count(words(code, specimens.SPECIMEN_CHANGED)) == 1
    details = plain(body[: body.index("<form")].split("</h2>")[-1])
    heading = words(code, "Current specimen details")
    assert heading in said
    assert 'id="current-specimen-details-heading"' in body  # the same name in every script
    current = [
        (words(code, "Specimen identifier"), specimen.code),
        (words(code, "Receipt decision"), words(code, "Accepted", "specimen decision")),
        (words(code, "Containers"), "3"),
        (words(code, "Specimen type"), specimen.specimen_type.name),
    ]
    if name == "correct":
        current += [
            (words(code, "Specimen identifier"), child.code),
            (words(code, "Kind", KIND), words(code, "Slide", KIND)),
            (words(code, "Date made"), child.made_on.isoformat()),
            (words(code, "Specimen type"), serum.name),
        ]
    for label, value in current:
        assert f"{label} {value}" in details
    assert RecordForm(page.content.decode()).values["kind"] == "block"


# --- What they refuse ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_entry_says_why(
    specimen, child, edta, serum, sup, cs, read_in, monkeypatch, code
):
    client = read_in(code, sup)
    url = url_of("add", specimen)
    today = laboratory_today()
    good = typed(client, url, kind="aliquot", specimen_type=edta.pk, made_on=today)

    def said(*apart, **given):
        return refusals(client, url, good | given, *apart)

    tomorrow = today + datetime.timedelta(days=1)
    assert said(made_on=tomorrow) == {"made_on": [words(code, specimens.COLLECTED_IN_FUTURE)]}
    yesterday = today - datetime.timedelta(days=1)
    before = words(code, derived.BEFORE_RECEIPT, day=today)
    assert said(made_on=yesterday) == {"made_on": [before]}
    nested = url_of("add", child)
    early = typed(client, nested, kind="slide", specimen_type=edta.pk, made_on=yesterday)
    assert refusals(client, nested, early) == {
        "made_on": [words(code, derived.BEFORE_PARENT, day=today)]
    }
    late = SpecimenType.objects.create(
        code="LATE", name="Late type", container="Tube", coolant=edta.coolant
    )
    assert said(specimen_type=late.pk) == {"specimen_type": [words(code, TYPE_NOT_SHOWN)]}
    # Each field left empty or unreadable: Django's own words, in every language offered.
    empty = said(kind="", specimen_type="", made_on="")
    assert set(empty) == {"kind", "specimen_type", "made_on"}
    unreadable = said(kind="other", specimen_type="Ⅷ", made_on="soon")
    assert set(unreadable) == {"kind", "specimen_type", "made_on"}
    if code != "en":
        english = {
            "This field is required.",
            "Enter a valid date.",
            "Select a valid choice. other is not one of the available choices.",
            "Select a valid choice. That choice is not one of the available choices.",
        }
        found = {
            text for given in (empty, unreadable) for texts in given.values() for text in texts
        }
        assert not found & english

    def deadlocked(**kwargs):
        error = OperationalError("deadlock detected")
        error.__cause__ = type("Deadlock", (Exception,), {"sqlstate": "40P01"})()
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(derived_views, "add_derived_specimen", deadlocked)
        assert said() == {"__all__": [words(code, specimens.CONFLICT)]}
    with monkeypatch.context() as patched:
        patched.setattr(derived, "format_derived_code", lambda *args: "9" * 500)
        assert said() == {"__all__": [words(code, derived.CODE_TOO_LONG)]}
    with monkeypatch.context() as patched:
        patched.setattr(Specimen, "is_testable", property(lambda self: False))
        assert said() == {"__all__": [words(code, derived.PARENT_INELIGIBLE)]}
    renamed = update_specimen_type(
        actor=sup,
        specimen_type_id=edta.pk,
        expected_revision=edta.revision,
        reason="Use the revised name.",
        name="EDTA blood (2 mL)",
    )
    name = words(code, specimens.TYPE_RENAMED, name="EDTA blood (2 mL)")
    assert said("EDTA blood (2 mL)") == {"specimen_type": [name]}
    update_specimen_type(
        actor=sup,
        specimen_type_id=edta.pk,
        expected_revision=renamed.revision,
        reason="Retired the local description.",
        is_active=False,
    )
    assert said() == {"specimen_type": [words(code, specimens.TYPE_NOT_OFFERED)]}
    accession = specimen.accession
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Received twice",
    )
    assert said()["__all__"] == [words(code, specimens.CANCELLED)]
    assert specimen.children.count() == 1


@pytest.mark.parametrize("code", EVERY)
def test_a_form_that_cannot_show_it_is_current_says_so_once(
    specimen, child, edta, sup, read_in, code
):
    client = read_in(code, sup)
    stale = words(code, SHOWN_STALE)
    for name, record in (("add", specimen), ("correct", child)):
        url = url_of(name, record)
        good = typed(
            client, url, kind="block", specimen_type=edta.pk, made_on=laboratory_today()
        ) | {"reason": REASON}
        for given in (
            {"shown": "altered"},
            {"shown": ""},
            {"expected_revision": ""},
            {"expected_revision": "x"},
            {"shown": "", "expected_revision": "x"},
        ):
            assert refusals(client, url, good | given) == {"__all__": [stale]}, given


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_correction_says_why(
    specimen, child, edta, serum, chem, cs, sup, read_in, monkeypatch, code
):
    client = read_in(code, sup)
    url = url_of("correct", child)
    good = typed(client, url, reason=REASON)

    def said(*apart, **given):
        return refusals(client, url, good | given, *apart)

    assert said() == {"__all__": [words(code, specimens.NO_CHANGE)]}
    assert set(said(reason=" ")) == set(said(reason="\0")) == {"reason"}
    place(cs, child, chem)
    ordered = words(code, orders.SPECIMEN_HAS_ORDERS, names=chem.code)
    assert said(chem.code, specimen_type=serum.pk) == {"__all__": [ordered]}

    def reviewed(*args, **kwargs):
        raise ValidationError(orders.SPECIMEN_HAS_REVIEWED, params={"names": "CHEM, CBC"})

    with monkeypatch.context() as patched:
        patched.setattr(derived, "refuse_change_with_orders", reviewed)
        assert said("CHEM, CBC", specimen_type=serum.pk) == {
            "__all__": [words(code, orders.SPECIMEN_HAS_REVIEWED, names="CHEM, CBC")]
        }

    def in_use(*args):
        raise ValidationError({"kind": KIND_IN_USE})

    checks = Registry()
    checks.register(in_use, in_use, app="accessions")
    with monkeypatch.context() as patched:
        patched.setattr(derived, "_kind_checks", checks)
        assert said(kind="slide") == {"kind": [words(code, KIND_IN_USE)]}
    child.refresh_from_db()
    assert child.revision == 1


@pytest.mark.parametrize("code", EVERY)
def test_a_pool_member_keeps_its_kind(sources, cs, sup, serum, read_in, code):
    members = [derive(cs, source, serum) for source in sources]
    store(cs, members)
    client = read_in(code, sup)
    url = url_of("correct", members[0])
    assert refusals(client, url, typed(client, url, kind="slide", reason=REASON)) == {
        "__all__": [words(code, pool_rules.MEMBER_FIXED)]
    }


@pytest.mark.parametrize("code", EVERY)
def test_a_date_after_what_was_made_from_it_names_the_specimen(older, edta, cs, sup, read_in, code):
    first = laboratory_date(older.accession.received_at)
    block = derive(cs, older, edta, made_on=first, kind=DerivedKind.BLOCK)
    slide = derive(cs, block, edta, made_on=first, kind=DerivedKind.SLIDE)
    client = read_in(code, sup)
    url = url_of("correct", block)
    data = typed(client, url, made_on=laboratory_today(), reason=REASON)
    named = f"{slide.code} {words(code, '(demonstration)')}"
    assert refusals(client, url, data, slide.code, first) == {
        "made_on": [words(code, derived.AFTER_CHILD, specimen=named, day=first)]
    }


# --- Typing given back after a sign-in ----------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
@pytest.mark.parametrize("change", ["type", "parent"])
def test_typing_given_back_says_why_the_type_is_chosen_again(
    client, cs, sup, specimen, child, edta, monkeypatch, change, code
):
    if code != "en":
        UserPreference.objects.create(user=cs, key=LANGUAGE_KEY, value=code)
    url = url_of("correct", child)
    edits = {"kind": "block", "specimen_type": str(edta.pk), "reason": REASON}

    def intervene():
        if change == "type":
            update_specimen_type(
                actor=sup,
                specimen_type_id=edta.pk,
                expected_revision=edta.revision,
                reason="Use the revised name.",
                name="Prepared specimen",
            )
        else:
            correct_specimen(
                actor=sup,
                specimen_id=specimen.pk,
                expected_revision=specimen.revision,
                reason="Recounted the tubes.",
                containers=2,
            )

    pages = []
    get = client.get
    monkeypatch.setattr(client, "get", lambda *args: pages.append(get(*args)) or pages[-1])
    recovered = recover(client, cs, url, edits, intervene)
    assert recovered["specimen_type"] == "" and recovered["kind"] == "block"
    why = (
        "Check the wording and choose the specimen type again after sign-in."
        if change == "type"
        else "The parent changed. Check the parent and choose the specimen type again."
    )
    help_text = "Choose the type of the material made. Tests are offered for this type."
    both = in_words(code, "{first} {second}", "two sentences")
    both = plain(both.format(first=words(code, help_text), second=words(code, why)))
    assert both in plain(body_in(pages[-1], code))


# --- What stays as recorded ---------------------------------------------------------------------


def test_the_history_stores_the_same_values_in_any_language(specimen, edta, sup, read_in):
    client = read_in("ar", sup)
    url = url_of("add", specimen)
    data = typed(client, url, kind="slide", specimen_type=edta.pk, made_on=laboratory_today())
    assert client.post(url, data).status_code == 302
    event = AuditEvent.objects.get(action="specimen.derived")
    assert event.after["kind"] == "slide"
    assert event.after["specimen_type_name"] == edta.name
    assert event.after["made_on"] == laboratory_today().isoformat()
