"""The page of an identifier of another system, and the forms that add, correct and end one, in the
person's language (core.language) whatever kind of record it is on: identifiers, numbers, the names
of systems and their schemes, names of people and reasons stay as entered, and so does what the
history stores."""

import re

import pytest
from django.db import OperationalError
from django.urls import reverse
from django.utils import translation
from django.utils.html import escape

from accessions.services import cancel_accession
from accessions.specimen_models import PERSON_NOTE
from accessions.specimens import add_specimen
from accessions.tests.language_fixtures import (
    CHOSEN,
    in_words,
    left_in_english,
    main_part,
    shown,
    texts,
)
from animals.models import Animal
from core.forms import REASON_HELP
from core.models import AuditEvent
from external_ids import identifiers, services, views
from external_ids.forms import NOT_OFFERED, SHOWN_STALE
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.services import correct_identifier, end_identifier, update_system

pytest_plugins = ["accessions.tests.language_fixtures"]
pytestmark = pytest.mark.django_db

EVERY = ["en", *CHOSEN]
KINDS = ["accession", "animal", "specimen"]
CONTEXT = "external identifier"
REASON = "Read again (2)."
NAMES = {"accession": "Accession {number}", "animal": "Animal {number}"}
NAMES["specimen"] = "Specimen {number}"


def own_words(code, text, context=None):
    """`text` in the language `code`, which must have words of its own for it."""
    own = in_words(code, text, context)
    assert (own == text) is (code == "en"), f"{code}: {text!r}"
    return own


def plain(text):
    """What a reader gets: no markup, no isolates, one space between words."""
    text = re.sub(r"[\u2066-\u2069]", "", re.sub(r"</?(?:span|bdi|a|time|b)\b[^>]*>", "", text))
    return shown(text).strip()


def body_of(page):
    assert page.status_code == 200
    return main_part(page)[1]


def named(code, kind, record):
    """The record as a page in the language `code` names it."""
    number = record.code if kind == "specimen" else record.number
    text = in_words(code, NAMES[kind], CONTEXT).format(number=number)
    demo = kind == "specimen" and record.is_demonstration
    return f"{text} {in_words(code, '(demonstration)')}" if demo else text


def url_of(name, *args):
    return reverse(f"external_ids:{name}", args=args)


def token(client, url):
    return re.search(r'name="shown" value="([^"]+)"', client.get(url).content.decode()).group(1)


def refusal(client, url, data):
    """What the form says of a save it refuses; nothing is saved."""
    before = list(ExternalIdentifier.objects.order_by("pk").values_list("value", "revision"))
    page = client.post(url, data)
    assert before == list(
        ExternalIdentifier.objects.order_by("pk").values_list("value", "revision")
    )
    return plain(body_of(page))


@pytest.fixture
def record(request):
    return request.getfixturevalue


@pytest.fixture
def corrected(add, visits, cs):
    """An identifier with parentheses and braces, corrected once, on the given record."""

    def run(target):
        row = add(target, visits, "V {0} (7)")
        return correct_identifier(
            actor=cs, identifier_id=row.pk, expected_revision=1, value="V {1} (8)", reason=REASON
        )

    return run


@pytest.fixture
def demo_specimen(accession, serum, cs):
    return add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
        is_demonstration=True,
    )


# --- The page -----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("code", EVERY)
def test_an_identifiers_page_is_in_the_persons_language(
    record, corrected, visits, rex, cs, read_in, kind, code
):
    fixtures = {"accession": "accession", "animal": "rex", "specimen": "demo_specimen"}
    target = record(fixtures[kind])
    row = corrected(target)
    type(cs).objects.filter(pk=cs.pk).update(first_name="Ada", last_name="Quill (B)")
    url = url_of("detail", row.pk)
    english = body_of(read_in("en", cs).get(url))
    page = read_in(code, cs).get(url)
    tag, body = main_part(page)
    assert (f'lang="{code}"' in tag) is (code != "en")
    name = named(code, kind, target)
    said = plain(body)
    on = own_words(code, "{scheme} on {record}").format(scheme=visits.scheme, record=name)
    assert plain(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)) == on
    title = plain(re.search(r"<title>(.*?)</title>", page.content.decode(), re.S).group(1))
    assert title.startswith(f"{on} · {own_words(code, 'External identifiers')}")
    assert row.value not in title
    for text, context in (
        ("Current", CONTEXT),
        ("End external identifier", None),
        ("Correct external identifier", None),
        ("Identifier", None),
        ("System", CONTEXT),
        ("Scheme", CONTEXT),
        ("On", CONTEXT),
        ("Added", CONTEXT),
        ("History", None),
        ("Identifier added", None),
        ("Identifier corrected", None),
    ):
        assert plain(own_words(code, text, context)) in said, text
    detail = in_words(code, "{identifier} on {record}.", CONTEXT)
    assert plain(detail.format(identifier="V {0} (7)", record=name)) in said
    assert re.search(
        re.escape(in_words(code, "{time} by {person}", CONTEXT))
        .replace(r"\{time\}", r"\d{4}-\d\d-\d\d \d\d:\d\d")
        .replace(r"\{person\}", re.escape("Ada Quill (B)")),
        said,
    )
    assert {"V {0} (7)", "V {1} (8)", REASON, visits.name, visits.scheme} <= {
        plain(text) for text in texts(body)
    }
    if code != "en":
        kept = {"V {0} (7)", "V {1} (8)", REASON, visits.name, visits.scheme, str(visits), "Rex"}
        kept |= {"Ada Quill (B)", getattr(target, "number", ""), getattr(target, "code", "")}
        # Words another language spells as English does.
        kept |= {"Animal"} if code in ("es", "fr", "pt") else set()
        kept |= {"Corrections"} if code == "fr" else set()
        accession = getattr(target, "accession", None)
        kept |= {accession.number} if accession else set()
        assert left_in_english(english, body, kept) == set()


@pytest.mark.parametrize("code", EVERY)
def test_an_ended_and_a_closed_identifier_say_so(rex, corrected, visits, sup, cs, read_in, code):
    row = corrected(rex)
    ExternalSystem.objects.filter(pk=visits.pk).update(is_active=False)
    client = read_in(code, cs)
    url = url_of("detail", row.pk)
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    said = plain(body_of(client.get(url)))
    for text, context in (
        ("Record closed", None),
        (services.ANIMAL_INACTIVE, None),
        ("(retired)", "external system"),
        ("End external identifier", None),
    ):
        assert plain(own_words(code, text, context)) in said, text
    assert in_words(code, "Correct external identifier") not in said
    # The correct form of a closed record goes back to the page, which says why.
    page = client.get(url_of("correct", row.pk), follow=True)
    assert page.redirect_chain[-1][0] == url
    assert body_of(page).count(own_words(code, services.ANIMAL_INACTIVE)) == 2  # message, notice
    end_identifier(
        actor=cs, identifier_id=row.pk, expected_revision=row.revision, reason="No longer (3)."
    )
    said = plain(body_of(client.get(url)))
    for text, context in (
        ("Ended", CONTEXT),
        ("Ended", "external identifier, when"),
        ("Reason for ending", None),
        ("Identifier ended", None),
        (views.ENDED_NOTICE, None),
    ):
        assert plain(own_words(code, text, context)) in said, text
    assert "No longer (3)." in said
    for name in ("correct", "end"):
        page = client.get(url_of(name, row.pk), follow=True)
        assert page.redirect_chain[-1][0] == url
        assert own_words(code, services.ENDED) in shown(body_of(page))


# --- The forms ----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("code", EVERY)
def test_the_forms_are_in_the_persons_language(record, corrected, visits, cs, read_in, kind, code):
    target = record({"accession": "accession", "animal": "rex", "specimen": "specimen"}[kind])
    row = corrected(target)
    demo = ExternalIdentifier.objects.create(
        system=visits, kind=kind, value="D-1", key="d-1", created_by=cs, demonstration=True,
        **{kind: target},
    )  # fmt: skip
    name = named(code, kind, target)
    never = own_words(
        code,
        "{identifier}, {system}, on {record}. Its system and record never change: to move it, end "
        "it and add it to the right record.",
    )
    on = own_words(
        code,
        "On {record}. Type the identifier exactly as the other system writes it; it is never "
        "fetched from that system.",
    )
    add_title = own_words(code, "Add external identifier to {record}").format(record=name)
    reason_kept = in_words(code, "{first} {second}", "two sentences").format(
        first=own_words(code, REASON_HELP), second=own_words(code, PERSON_NOTE)
    )
    mark = f"D-1 {in_words(code, 'Demonstration value')}"
    correct, end = "Correct external identifier", "End external identifier"
    for url, title, submit, wanted in (
        (
            url_of("add", kind, target.pk),
            add_title,
            "Add external identifier",
            [
                on.format(record=name),
                in_words(code, "System", CONTEXT),
                own_words(code, "Choose the system"),
                own_words(code, "Identifier of another system"),
                own_words(
                    code,
                    "Exactly as the other system writes it, with its letters, digits and "
                    "punctuation.",
                ),
                own_words(
                    code,
                    "The system that gives this number, with which of its numbers it is. When "
                    "typing is given back after a session ends, the number comes back but the "
                    "system does not: choose it again from the list as it reads now.",
                ),
            ],
        ),
        (
            url_of("correct", row.pk),
            own_words(code, correct),
            correct,
            [
                never.format(identifier=row.value, system=visits, record=name),
                own_words(code, "Reason for correction"),
                reason_kept,
            ],
        ),
        (
            url_of("end", demo.pk),
            own_words(code, end),
            end,
            [
                never.format(identifier=mark, system=visits, record=name),
                own_words(code, "Reason for ending"),
                own_words(
                    code,
                    "For example, written on the wrong record, or no longer used by the other "
                    "system.",
                ),
                own_words(code, "Change record"),
                reason_kept,
            ],
        ),
    ):
        english = body_of(read_in("en", cs).get(url))
        page = read_in(code, cs).get(url)
        tag, body = main_part(page)
        assert (f'lang="{code}"' in tag) is (code != "en")
        said = plain(body)
        assert plain(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)) == plain(title)
        assert own_words(code, submit) in texts(body)
        for text in wanted:
            assert plain(text) in said, text
        if code != "en":
            kept = {"*", "V {1} (8)", "D-1", str(visits), "Rex", "Visit number", "Animal"}
            kept |= {getattr(target, "number", ""), getattr(target, "code", "")}
            accession = getattr(target, "accession", None)
            kept |= {accession.number} if accession else set()
            assert left_in_english(english, body, kept) == set()


@pytest.mark.parametrize("code", EVERY)
def test_markup_and_percent_signs_in_a_record_are_shown_as_written(
    accession, receive, rex, visits, add, cs, read_in, code
):
    name, value = "<b>North</b> 5% %s %(x)s", "<i>7</i> %s %(label)s {0}"
    ExternalSystem.objects.filter(pk=visits.pk).update(name=name)
    visits.refresh_from_db()
    row = add(receive(animals=[rex]), visits, value)
    row = correct_identifier(
        actor=cs, identifier_id=row.pk, expected_revision=1, value=f"{value}!", reason=value
    )
    client = read_in(code, cs)
    add_url = url_of("add", "accession", accession.pk)
    pages = [client.get(url_of(view, row.pk)) for view in ("detail", "correct", "end")]
    pages.append(
        client.post(
            add_url, {"value": row.value, "system": visits.pk, "shown": token(client, add_url)}
        )
    )
    for page in pages:
        body = body_of(page)
        assert "<b>North" not in body and "<i>7" not in body
        assert escape(name) in body and escape(row.value) in body
    said = in_words(code, services.HELD_BY).split("%(label)s")[0].rsplit("%(record)s")[-1]
    assert plain(said) in plain(body)


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_identifier_says_why(
    accession, receive, rex, visits, add, sup, cs, read_in, monkeypatch, code
):
    other = receive(animals=[rex])
    ExternalSystem.objects.filter(pk=visits.pk).update(name="Clinic (north)")
    visits.refresh_from_db()
    held = add(other, visits, "V-7")
    client = read_in(code, cs)
    url = url_of("add", "accession", accession.pk)
    fresh = token(client, url)

    def said(value="V-1", system=visits.pk, claim=fresh):
        return refusal(client, url, {"value": value, "system": system, "shown": claim})

    def words(text, **values):
        text = plain(own_words(code, text))
        return text % values if values else text

    assert words(identifiers.REQUIRED) in said("   ")
    assert words(identifiers.INVISIBLE) in said("V\u200b1")
    assert words(identifiers.TOO_LONG, **identifiers.LIMITS) in said("A" * 201)
    assert words(identifiers.KEY_TOO_LONG, **identifiers.LIMITS) in said("ﷺ" * 41)
    assert words(SHOWN_STALE) in said(claim="forged")
    named_other = named(code, "accession", other)
    assert words(services.HELD_BY, record=named_other, label=visits) in said("v - 7")
    add(accession, visits, "V-8")
    assert words(services.ALREADY_HERE) in said("V-8")
    late = ExternalSystem.objects.create(code="LATE", name="Late", scheme="Visit")
    assert words(NOT_OFFERED) in said(system=late.pk)

    def deadlocked(**kwargs):
        error = OperationalError("deadlock detected")
        error.__cause__ = type("Deadlock", (Exception,), {"sqlstate": "40P01"})()
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(views, "add_identifier", deadlocked)
        assert words(services.CONFLICT) in said()
    # Another write took the value without waiting for the system's lock.
    with monkeypatch.context() as patched:
        patched.setattr(services, "_check_holders", lambda *args, **kwargs: None)
        assert words(
            "Another record of this kind already carries this identifier of this system."
        ) in said("V-7")
    renamed = update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="New", name="Clinic (south)"
    )
    assert words(services.SYSTEM_RENAMED, label=renamed) in said()
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=2, reason="Gone", is_active=False
    )
    refused = said()
    assert words(services.SYSTEM_NOT_OFFERED) in refused
    assert f"{renamed} {own_words(code, '(retired)', 'external system')}" in refused
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    assert words(services.CANCELLED) in said()
    held.refresh_from_db()
    assert held.value == "V-7"


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_change_says_why(accession, visits, add, cs, read_in, code):
    row = add(accession, visits, "V-1")
    client = read_in(code, cs)
    url = url_of("correct", row.pk)
    typed = {"value": "V-2", "reason": REASON, "expected_revision": 1}
    changed = plain(own_words(code, services.IDENTIFIER_CHANGED))
    same = refusal(client, url, {**typed, "value": "V-1"})
    assert plain(own_words(code, services.NO_CHANGE)) in same
    # A revision that is old, or cannot be read, says once that the identifier changed.
    for revision in (9, "x", "", "9" * 40):
        for name in ("correct", "end"):
            for given in (typed, {**typed, "reason": ""}):
                data = {**given, "expected_revision": revision}
                assert refusal(client, url_of(name, row.pk), data).count(changed) == 1
    end_identifier(actor=cs, identifier_id=row.pk, expected_revision=1, reason=REASON)
    ended = refusal(client, url, {**typed, "expected_revision": 2})
    assert plain(own_words(code, services.ENDED)) in ended


# --- What stays as recorded ---------------------------------------------------------------------


def test_the_history_stores_the_same_words_in_any_language(specimen, visits, cs, read_in):
    client = read_in("ar", cs)
    url = url_of("add", "specimen", specimen.pk)
    data = {"system": visits.pk, "value": "V-1", "shown": token(client, url)}
    assert client.post(url, data).status_code == 302
    event = AuditEvent.objects.get(action="external_identifier.added")
    assert event.after["record_label"] == f"Specimen {specimen.code}"


def test_find_by_identifier_and_the_systems_pages_stay_in_english(
    accession, visits, add, sup, read_in
):
    row = add(accession, visits, "V-1")
    ExternalSystem.objects.create(code="OLD", name="Old", scheme="Visit", is_active=False)
    for url in (
        reverse("external_ids:find", query={"q": "v-1"}),
        reverse("external_ids:system-list"),
        url_of("system-detail", visits.pk),
        url_of("system-edit", visits.pk),
    ):
        page = read_in("ar", sup).get(url)
        tag, body = main_part(page)
        assert 'lang="en"' in tag
    find = body_of(read_in("ar", sup).get(reverse("external_ids:find", query={"q": "v-1"})))
    assert {"Old · Visit (retired)", "Any system", "Current"} <= texts(find)
    # A system's own form refuses in English, though it shares the views' handling.
    assert row.pk
    page = read_in("ar", sup).post(
        url_of("system-edit", visits.pk),
        {
            "name": visits.name,
            "scheme": visits.scheme,
            "is_active": "on",
            "reason": "r",
            "expected_revision": 1,
        },
    )
    assert services.NO_CHANGE in shown(body_of(page))


def test_a_records_name_is_set_apart_right_to_left(accession, visits):
    from external_ids.wording import record_name, record_text

    with translation.override("ar"):
        assert f"\u2066{accession.number}\u2069" in record_text("accession", accession)
        assert f'<span class="vr-id-text">{accession.number}</span>' in record_name(
            "accession", accession
        )
    with translation.override("fr"):
        assert record_text("accession", accession) == f"Enregistrement {accession.number}"
