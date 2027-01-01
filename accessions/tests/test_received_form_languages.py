"""The forms that record, decide and correct a received specimen, and the bench's Receipt decisions
page, in the person's language (core.language): what they show, offer, confirm and refuse, and what
they say when typing is given back after a sign-in. Identifiers, animals, specimen types, rejection
reasons and what staff wrote stay as entered, and the form that records a pool stays in English."""

import datetime
import re

import pytest
from django.core.exceptions import ValidationError
from django.db import OperationalError
from django.urls import reverse
from django.utils import timezone
from django.utils.html import escape

from accessions import official, orders, pool_rules, specimen_views, specimens
from accessions.days import laboratory_date, laboratory_today
from accessions.group_subjects import group_token
from accessions.models import Accession, Subject
from accessions.services import cancel_accession, correct_accession
from accessions.specimen_forms import (
    REASON_NOT_LISTED,
    SHOWN_STALE,
    TYPE_NOT_LISTED,
    AddSpecimenForm,
    CorrectSpecimenForm,
)
from accessions.specimen_models import (
    PERSON_NOTE,
    ContainerProblem,
    CoolantState,
    Decision,
    RejectionReason,
    Specimen,
)
from accessions.specimens import (
    create_rejection_reason,
    decide_specimen,
    update_rejection_reason,
)
from animals.groups import create_group
from animals.models import Animal
from catalog.models import SpecimenType
from catalog.services import update_specimen_type
from clients.models import ClientSite
from core.forms import REASON_HELP
from core.language import LANGUAGE_KEY
from core.models import AuditEvent, UserPreference

from .language_fixtures import (
    CHOSEN,
    EVERY,
    body_in,
    in_words,
    left_in_english,
    main_part,
    plain,
    refusals,
    texts,
    typed,
    words,
)
from .order_fixtures import place
from .pool_fixtures import store
from .specimens.test_receipt_page import add_token, card_token
from .specimens.test_verify_recovery import recover
from .test_derived_form_languages import derive

pytest_plugins = [
    "accessions.tests.order_fixtures",
    "accessions.tests.language_fixtures",
    "accessions.tests.pool_fixtures",
]
pytestmark = pytest.mark.django_db

DECISION = "specimen decision"
REASON = "Recounted the tubes at the bench."
HELP = (
    "How it departs from what the laboratory specifies, for example haemolysed or warm on arrival.",
    "Printed on the report: which results the deviation may affect.",
    "What was found, and what the client was told.",
)


def url_of(page, record):
    return reverse(f"accessions:specimen-{page}", args=[record.pk])


def both(code, first, second):
    sentences = in_words(code, "{first} {second}", "two sentences")
    return plain(sentences.format(first=words(code, first), second=words(code, second)))


def titled(code, text, **named):
    return plain(in_words(code, text).format(**named))


def heading(body):
    return re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)


def close(text):
    """Without spaces: reading a page's words puts one wherever its markup sets a record apart."""
    return re.sub(r"\s", "", plain(text))


def decision_words(code):
    """What every one of these forms says of the decision."""
    return [
        words(code, "Receipt decision"),
        words(code, "Decision"),
        words(code, "A specimen not decided yet, or rejected, takes no tests."),
        *(words(code, name, DECISION) for name in ("Accepted", "Rejected")),
        words(code, "Accepted with a deviation", DECISION),
        words(code, "Deviation", "specimen"),
        *(both(code, text, PERSON_NOTE) for text in HELP),
        words(code, "Client consulted"),
        words(code, "Client asked for testing to go ahead"),
        words(
            code, "Tick when the client, consulted, asked the laboratory to test it all the same."
        ),
        words(code, "Statement for the report"),
        words(code, "Reason for rejecting"),
        words(code, "Choose a reason"),
        words(code, "From the laboratory's list of rejection reasons."),
        words(code, "Note on the rejection"),
    ]


def detail_words(code):
    """What the forms that take a specimen's details say of them."""
    return [
        words(code, "Specimen"),
        words(code, "Specimen type"),
        words(code, "Choose the specimen type"),
        words(code, "Containers"),
        words(code, "How many tubes, cups, jars or bags it came in."),
        words(code, "Collection date"),
        words(
            code,
            "Shows the accession's collection date. Change it only when this specimen was "
            "collected on another day.",
        ),
        words(code, "On arrival"),
        words(code, "Coolant on arrival"),
        *(words(code, state.label) for state in CoolantState),
        words(code, "The coolant as it was found when the package was opened."),
        words(code, "Container problems"),
        *(words(code, problem.label, "container problem") for problem in ContainerProblem),
        words(code, "Leave all clear when the containers arrived intact and labelled."),
    ]


@pytest.fixture
def pending(add):
    return add(decision=Decision.PENDING)


@pytest.fixture
def older(receive, rex, monkeypatch):
    """An accession that came in three days ago."""
    received = timezone.now() - datetime.timedelta(days=3)
    with monkeypatch.context() as patched:
        patched.setattr(timezone, "now", lambda: received)
        return receive(animals=[rex], collected_on=laboratory_date(received))


@pytest.fixture
def records():
    """Every record a page may show as entered, whatever its language."""

    def find():
        subjects = Subject.objects.all()
        return {
            *SpecimenType.objects.values_list("name", flat=True),
            *RejectionReason.objects.values_list("label", flat=True),
            *Specimen.objects.values_list("code", flat=True),
            *Accession.objects.values_list("number", flat=True),
            *(subject.label for subject in subjects),
            *(subject.species_name for subject in subjects),
            *(subject.breed_shown for subject in subjects),
            *(" · ".join([s.number, s.name, s.species_name]) for s in subjects),
            "Animal",  # the same word in some languages
            "*",
            "+",
            "−",
        }

    return find


# --- What the forms show ------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
@pytest.mark.parametrize("name", ["add", "decide", "correct"])
def test_each_form_is_in_the_persons_language(
    accession, pending, add, leaked, sup, read_in, records, name, code
):
    record = {"add": accession, "decide": pending}.get(name) or add(decision="accepted")
    english = body_in(read_in("en", sup).get(url_of(name, record)), "en")
    page = read_in(code, sup).get(url_of(name, record))
    body = body_in(page, code)
    said = plain(body)
    title, submit = {
        "add": ("Add specimen to {accession}", "Record specimen"),
        "decide": ("Decide {specimen}", "Record decision"),
        "correct": ("Correct {specimen}", "Save corrections"),
    }[name]
    named = {"accession": accession.number} if name == "add" else {"specimen": record.code}
    title = titled(code, title, **named)
    assert close(heading(body)) == close(title)
    assert f"<title>{title} · OpenBGA Veterinary LIMS</title>" in plain_marks(page)
    assert words(code, submit) in texts(body)
    wanted = [words(code, "Accessions"), *decision_words(code)]
    if name != "decide":
        wanted += detail_words(code)
        wanted += [in_words(code, "Animal"), words(code, "One of the accession's animals.")]
    if name == "add":
        wanted += [words(code, "Choose what was found"), words(code, "Add specimen")]
    if name == "correct":
        wanted += [
            words(code, "Change record"),
            words(code, "Reason for correction"),
            both(code, REASON_HELP, PERSON_NOTE),
        ]
    for text in wanted:
        assert text in said, text
    for record_shown in (accession.number, leaked.label):
        assert record_shown in said
    if code != "en":
        assert left_in_english(english, body, records()) == set()


def plain_marks(page):
    return re.sub("[\u2066\u2069]", "", page.content.decode())


def test_in_english_the_forms_read_as_before(accession, pending, sup, read_in):
    client = read_in("en", sup)
    number = accession.number
    day = accession.collected_on.isoformat()
    at = timezone.localtime(accession.received_at).strftime("%Y-%m-%d %H:%M")
    of = f"{number} , collected {day} , received {at} ."
    add = plain(body_in(client.get(url_of("add", accession)), "en"))
    assert f"Accession {of} The specimen takes the accession's number" in add
    decide = plain(body_in(client.get(url_of("decide", pending)), "en"))
    assert f"{pending.code} of accession {of} Fill in the deviation section only" in decide
    fields = AddSpecimenForm(accession=accession).fields
    for name, choices in (
        ("coolant_state", CoolantState.choices),
        ("container_problems", ContainerProblem.choices),
        ("decision", Decision.choices),
    ):
        offered = [(str(value), str(label)) for value, label in fields[name].choices if value]
        assert offered == [(str(value), label) for value, label in choices]


@pytest.mark.parametrize("code", EVERY)
def test_a_demonstration_specimen_with_a_retired_type_and_reason(
    add, serum, leaked, sup, read_in, code
):
    specimen = add(
        decision="rejected",
        rejection_reason=leaked.pk,
        rejection_note="Lid cracked.",
        is_demonstration=True,
    )
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        reason="Retired the local description.",
        is_active=False,
    )
    update_rejection_reason(
        actor=sup,
        reason_id=leaked.pk,
        expected_revision=1,
        reason="Retired the local wording.",
        is_active=False,
    )
    said = plain(body_in(read_in(code, sup).get(url_of("correct", specimen)), code))
    assert f"{specimen.code} {words(code, '(demonstration)')}" in said
    assert f"{serum.name} {words(code, '(retired)', 'specimen type')}" in said
    assert f"{leaked.label} {words(code, '(retired)', 'rejection reason')}" in said


@pytest.mark.parametrize("code", EVERY)
def test_an_accession_of_a_group_and_one_of_a_pool(
    cs, sup, receive, farm, cattle, sources, read_in, code
):
    client = read_in(code, sup)
    site = ClientSite.objects.create(client=farm, code="SOUTH", name="South yard", kind="premises")
    herd = create_group(
        actor=cs,
        client_id=farm.pk,
        premises_id=site.pk,
        name="Ivy herd",
        kind="herd",
        production_class="Dairy",
        species_id=cattle.pk,
    )
    received = receive(
        group=herd,
        group_shown=group_token(herd),
        group_counts={"group_total": 21, "group_affected": 2, "group_dead": 0},
        owner=farm,
        collection_premises=site,
        premises_shown=(site.name, site.premises_number, site.location_identifier),
    )
    said = plain(body_in(client.get(url_of("add", received)), code))
    for text in ("Animal or group", "One animal or group on this accession."):
        assert words(code, text) in said
    assert f"{herd.number} · Ivy herd · {cattle.common_name}" in said
    assert words(code, "Choose the animal or group") in said
    pool = store(cs, sources)
    said = plain(body_in(client.get(url_of("correct", pool)), code))
    assert f"{in_words(code, 'Pool', 'specimen')} *" in said
    assert words(code, "The external pool identifier stays fixed.") in said
    decision = CorrectSpecimenForm(accession=pool.accession, specimen=pool).fields["decision"]
    assert "rejected" not in [value for value, _label in decision.choices]


def test_records_are_set_apart_right_to_left(accession, pending, rex, serum, leaked, sup, read_in):
    client = read_in("ar", sup)
    body = body_in(client.get(url_of("correct", pending)), "ar")
    assert f'<span class="vr-id-text">{pending.code}</span>' in body
    animal = " · ".join(
        f"\u2066{part}\u2069" for part in (rex.number, "Rex", rex.species.common_name)
    )
    for record in (animal, f"\u2066{serum.name}\u2069", f"\u2066{leaked.label}\u2069"):
        assert record in body
    page = client.get(url_of("receipt", accession))
    bench = body_in(page, "ar")
    for record in (pending.code, accession.number, "Rex"):
        assert f'<span class="vr-id-text">{record}</span>' in bench
    assert f"<bdi>{serum.name}</bdi>" in bench
    assert f"\u2066{accession.number}\u2069 · OpenBGA" in page.content.decode()
    left = body_in(read_in("es", sup).get(url_of("correct", pending)), "es")
    assert "\u2066" not in left


# --- What they refuse ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_entry_says_why(
    accession, older, rex, serum, edta, leaked, cs, sup, read_in, monkeypatch, code
):
    client = read_in(code, sup)
    url = url_of("add", older)
    good = typed(client, url, specimen_type=serum.pk, coolant_state="cold")

    def said(*apart, **given):
        return refusals(client, url, good | given, *apart)

    today = laboratory_today()
    assert said(collected_on=today + datetime.timedelta(days=1)) == {
        "collected_on": [words(code, specimens.COLLECTED_IN_FUTURE)]
    }
    assert said(collected_on=today) == {
        "collected_on": [words(code, specimens.COLLECTED_AFTER_RECEIPT)]
    }
    born = words(code, specimens.BORN_AFTER, animal="Rex", day="2020-01-01")
    assert said("Rex", "2020-01-01", collected_on="2019-12-31") == {"collected_on": [born]}
    required = [words(code, specimens.REQUIRED)]
    assert said(decision="deviation", client_asked="on") == {
        "deviation": required,
        "report_statement": required,
        "client_asked": [words(code, specimens.ASKED_NOT_CONSULTED)],
    }
    assert said(decision="rejected") == {"rejection_reason": required, "rejection_note": required}
    late_type = SpecimenType.objects.create(
        code="LATE", name="Late type", container="Tube", coolant=edta.coolant
    )
    late_reason = create_rejection_reason(actor=sup, code="LATE", label="Late reason")
    assert said(
        specimen_type=late_type.pk,
        decision="rejected",
        rejection_reason=late_reason.pk,
        rejection_note="n",
    ) == {
        "specimen_type": [words(code, TYPE_NOT_LISTED)],
        "rejection_reason": [words(code, REASON_NOT_LISTED)],
    }
    # Fields left empty or unreadable: Django's own words, in every language offered.
    empty = said(subject="", specimen_type="", containers="", collected_on="", coolant_state="")
    assert set(empty) == {"subject", "specimen_type", "containers", "collected_on", "coolant_state"}
    unreadable = said(containers="0", collected_on="soon", decision="other")
    assert set(unreadable) == {"containers", "collected_on", "decision"}
    if code != "en":
        english = {
            "This field is required.",
            "Enter a valid date.",
            "Ensure this value is greater than or equal to 1.",
            "Select a valid choice. other is not one of the available choices.",
        }
        found = {t for given in (empty, unreadable) for found in given.values() for t in found}
        assert not found & english

    def deadlocked(**kwargs):
        error = OperationalError("deadlock detected")
        error.__cause__ = type("Deadlock", (Exception,), {"sqlstate": "40P01"})()
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(specimen_views, "add_specimen", deadlocked)
        assert said() == {"__all__": [words(code, specimens.CONFLICT)]}

    def gone(**kwargs):
        raise ValidationError({"subject": specimens.SUBJECT_NOT_ON_ACCESSION})

    with monkeypatch.context() as patched:
        patched.setattr(specimen_views, "add_specimen", gone)
        assert said() == {"subject": [words(code, specimens.SUBJECT_NOT_ON_ACCESSION)]}
    assert not older.specimens.exists()


@pytest.mark.parametrize("code", EVERY)
def test_what_changed_since_the_form_was_drawn_is_named(
    accession, serum, leaked, cs, sup, read_in, code
):
    client = read_in(code, sup)
    url = url_of("add", accession)
    good = typed(
        client,
        url,
        specimen_type=serum.pk,
        coolant_state="cold",
        decision="rejected",
        rejection_reason=leaked.pk,
        rejection_note="Lid cracked.",
    )

    def said(*apart):
        return refusals(client, url, good, *apart)

    label = "Leaked <b>5%</b> %s %(x)s {0}"
    shown = label.replace("<b>", "&lt;b&gt;").replace("</b>", "&lt;/b&gt;")
    row = update_rejection_reason(
        actor=sup, reason_id=leaked.pk, expected_revision=1, reason="Reworded it.", label=label
    )
    page = client.post(url, good)
    body = body_in(page, code)
    assert "<b>5%" not in body and shown in body
    now = words(code, specimens.REASON_REWORDED, label="Leaked 5% %s %(x)s {0}")
    assert now in plain(re.sub("&lt;/?b&gt;", "", body))
    update_rejection_reason(
        actor=sup,
        reason_id=leaked.pk,
        expected_revision=row.revision,
        reason="Retired it.",
        is_active=False,
    )
    assert said() == {"rejection_reason": [words(code, specimens.REASON_NOT_OFFERED)]}
    renamed = update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        reason="Use the revised name.",
        name="Serum (2 mL)",
    )
    name = words(code, specimens.TYPE_RENAMED, name="Serum (2 mL)")
    assert said("Serum (2 mL)") == {"specimen_type": [name]}
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=renamed.revision,
        reason="Retired the local description.",
        is_active=False,
    )
    assert said() == {"specimen_type": [words(code, specimens.TYPE_NOT_OFFERED)]}
    accession.refresh_from_db()
    earlier = accession.collected_on - datetime.timedelta(days=2)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Receipt slip rechecked.",
        collected_on=earlier,
    )
    moved = words(code, specimens.ACCESSION_DATE_CHANGED, day=earlier)
    assert said(earlier) == {"collected_on": [moved]}
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Received twice",
    )
    assert client.post(url, good).status_code == 302  # back to the accession, which says so
    assert not accession.specimens.exists()


@pytest.mark.parametrize("code", EVERY)
def test_a_form_that_cannot_show_it_is_current_says_so_once(
    accession, pending, add, serum, sup, read_in, code
):
    client = read_in(code, sup)
    stale = {"__all__": [words(code, SHOWN_STALE)]}
    url = url_of("add", accession)
    good = typed(client, url, specimen_type=serum.pk, coolant_state="cold")
    for shown in ("altered", ""):
        assert refusals(client, url, good | {"shown": shown}) == stale
    url = url_of("correct", add(decision="accepted"))
    good = typed(client, url, reason=REASON, containers="2")
    for given in (
        {"shown": ""},
        {"expected_revision": ""},
        {"expected_revision": "x"},
        {"shown": "", "expected_revision": "x"},
    ):
        assert refusals(client, url, good | given) == stale, given
    url = url_of("decide", pending)
    good = typed(client, url, decision="accepted")
    assert refusals(client, url, good | {"expected_revision": "x"}) == stale


@pytest.mark.parametrize("code", EVERY)
def test_a_decision_made_meanwhile_is_refused(pending, cs, tech, read_in, code):
    client = read_in(code, tech)
    url = url_of("decide", pending)
    good = typed(client, url, decision="accepted")
    done = decide_specimen(
        actor=cs, specimen_id=pending.pk, expected_revision=1, decision=Decision.ACCEPTED
    )
    assert refusals(client, url, good) == {"__all__": [words(code, specimens.SPECIMEN_CHANGED)]}
    assert refusals(client, url, good | {"expected_revision": done.revision}) == {
        "__all__": [words(code, specimens.ALREADY_DECIDED)]
    }
    # Refused by the form's own checks too: what changed is still said.
    found = refusals(client, url, good | {"decision": ""})
    assert found["__all__"] == [words(code, specimens.SPECIMEN_CHANGED)]


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_correction_says_why(
    add, edta, chem, leaked, cs, sup, read_in, monkeypatch, code
):
    specimen = add(decision="accepted")
    client = read_in(code, sup)
    url = url_of("correct", specimen)
    good = typed(client, url, reason=REASON)

    def said(*apart, **given):
        return refusals(client, url, good | given, *apart)

    assert said() == {"__all__": [words(code, specimens.NO_CHANGE)]}
    assert set(said(reason=" ", containers="2")) == {"reason"}
    place(cs, specimen, chem)
    ordered = words(code, orders.SPECIMEN_HAS_ORDERS, names=chem.code)
    good = typed(client, url, reason=REASON)
    assert said(chem.code, specimen_type=edta.pk) == {"__all__": [ordered]}

    parent = add(decision="accepted")
    derive(cs, parent, edta)
    moved = url_of("correct", parent)
    rejected = typed(client, moved, reason=REASON, decision="rejected")
    rejected |= {"rejection_reason": leaked.pk, "rejection_note": "n"}
    assert refusals(client, moved, rejected) == {"__all__": [words(code, specimens.HAS_CHILDREN)]}

    def refuse(name, error):
        def refusing(*args, **kwargs):
            raise error

        patched.setattr(specimens, name, refusing)

    names = "CHEM, CBC"
    for name, text, field, named in (
        ("refuse_changing_what_was_reviewed", orders.REVIEWED_FACTS_CHANGED, None, names),
        ("refuse_change_with_orders", orders.SPECIMEN_HAS_REVIEWED, None, names),
        ("refuse_change_with_orders", orders.OFFICIAL_ANIMAL_FIXED, "subject", None),
        ("check_correction", official.MISMATCH, None, None),
        ("check_edit", pool_rules.RELEASED, None, None),
        ("check_edit", pool_rules.MEMBER_FIXED, None, None),
    ):
        params = {"names": named} if named else None
        error = ValidationError(text, params=params)
        with monkeypatch.context() as patched:
            refuse(name, ValidationError({field: error}) if field else error)
            expected = {field or "__all__": [words(code, text, **(params or {}))]}
            assert said(*([named] if named else []), containers="2") == expected
    specimen.refresh_from_db()
    assert specimen.revision == 1


# --- At the bench -------------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_the_bench_page_is_in_the_persons_language(
    accession, pending, add, leaked, sup, read_in, records, code
):
    add(decision="accepted", container_problems=["leaked", "unlabelled"], is_demonstration=True)
    add(decision="deviation", deviation="Warm.", report_statement="Glucose may be low.")
    url = url_of("receipt", accession)
    english = body_in(read_in("en", sup).get(url), "en")
    page = read_in(code, sup).get(url)
    body = body_in(page, code)
    said = plain(body)
    title = titled(code, "Receipt decisions for {accession}", accession=accession.number)
    assert close(heading(body)) == close(title)
    assert f"<title>{title} · OpenBGA Veterinary LIMS</title>" in plain_marks(page)
    done = plain(in_words(code, "%(done)s of %(total)s", "progress") % {"done": 2, "total": 3})
    problems = in_words(code, ", ").join(
        words(code, name, "container problem") for name in ("Leaked", "Unlabelled")
    )
    wanted = [
        *decision_words(code),
        *detail_words(code),
        f"{done} {words(code, 'decided', 'progress')}",
        words(code, "Receipt decisions"),
        plain(
            in_words(code, 'Collected <time datetime="%(day)s">%(day)s</time>', "accession")
            % {"day": accession.collected_on.isoformat()}
        ),
        words(code, "Add a specimen"),
        words(code, "Record specimen"),
        words(code, "Save and next specimen"),
        words(code, "Save and add another"),
        words(code, "Correct", "specimen"),
        words(code, "Change", "collection date"),
        words(code, "(the accession's)", "collection date"),
        words(code, "None", "container problem"),
        words(code, "Castrated male", "animal sex"),
        words(
            code,
            "Decide each specimen as it comes out of the box. A specimen not decided yet, or "
            "rejected, takes no tests. Coolant and container problems are recorded when a "
            "specimen is added; a recorded specimen is changed with Correct and a reason.",
        ),
        problems,
        words(code, "(demonstration)"),
    ]
    for text in wanted:
        assert text in said, text
    assert {words(code, "One fewer container"), words(code, "One more container")} <= texts(body)
    if code != "en":
        assert left_in_english(english, body, records()) == set()


@pytest.mark.parametrize("code", EVERY)
def test_an_accession_without_specimens_at_the_bench(accession, tech, read_in, code):
    said = plain(body_in(read_in(code, tech).get(url_of("receipt", accession)), code))
    assert words(code, "No specimens yet") in said
    assert words(code, "Add each specimen that came with the accession below.") in said


@pytest.mark.parametrize("code", EVERY)
def test_a_pool_at_the_bench_keeps_its_identifier(sources, cs, tech, read_in, code):
    pool = store(cs, sources, reference="EXT-A-77")
    page = read_in(code, tech).get(url_of("receipt", pool.accession))
    said = plain(body_in(page, code))
    assert plain(in_words(code, "Pool %(number)s") % {"number": "EXT-A-77"}) in said


def told(client, response, code):
    """The one message the next page says, which is in `code` like the page."""
    assert response.status_code == 302, plain(main_part(response)[1])
    page = client.get(response["Location"].partition("#")[0])
    (message,) = page.context["messages"]
    assert plain(str(message)) in plain(body_in(page, code))
    return plain(str(message))


@pytest.mark.parametrize("code", EVERY)
def test_the_bench_confirms_and_refuses_in_the_persons_language(
    accession, pending, subject, serum, leaked, cs, tech, read_in, code
):
    client = read_in(code, tech)
    url = url_of("receipt", accession)
    shown = client.get(url).content.decode()
    card = {
        "action": "decide",
        "specimen": pending.pk,
        "decision": "rejected",
        "rejection_reason": leaked.pk,
        "rejection_note": "",
        "expected_revision": "1",
        "shown": card_token(shown, pending.pk),
    }
    page = client.post(url, card)
    body = body_in(page, code)
    form = page.context["cards"][0]["form"]
    assert list(form.errors) == ["rejection_note"]
    assert words(code, specimens.REQUIRED) in plain(body)
    rejected = told(client, client.post(url, card | {"rejection_note": "Lid cracked."}), code)
    pattern = in_words(code, "{specimen}: {decision}.", DECISION)
    decision = words(code, "Rejected", DECISION)
    expected = pattern.format(specimen=pending.code, decision=decision)
    assert close(rejected) == close(expected)
    # Posted again from the page drawn before it, and for a card that is not there.
    page = client.post(url, card | {"rejection_note": "Lid cracked."})
    assert words(code, specimens.SPECIMEN_CHANGED) in plain(body_in(page, code))
    gone = client.post(url, card | {"specimen": pending.pk + 1})
    assert told(client, gone, code) == words(code, specimens.SPECIMEN_CHANGED)

    add = {
        "action": "add",
        "subject": subject.pk,
        "specimen_type": serum.pk,
        "containers": "2",
        "collected_on": accession.collected_on.isoformat(),
        "coolant_state": "warm",
        "decision": "accepted",
        "shown": add_token(shown),
    }
    added = told(client, client.post(url, add | {"then": "another"}), code)
    made = accession.specimens.get(containers=2)
    expected = titled(
        code,
        "Specimen {specimen} recorded: {decision}.",
        specimen=made.code,
        decision=words(code, "Accepted", DECISION),
    )
    assert close(added) == close(expected)


# --- Typing given back after a sign-in ----------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_typing_given_back_says_why_a_choice_is_made_again(
    client, accession, serum, leaked, cs, sup, monkeypatch, code
):
    if code != "en":
        UserPreference.objects.create(user=cs, key=LANGUAGE_KEY, value=code)
    edits = {
        "specimen_type": str(serum.pk),
        "coolant_state": "cold",
        "decision": "rejected",
        "rejection_reason": str(leaked.pk),
        "rejection_note": "Lid cracked.",
    }

    def intervene():
        update_specimen_type(
            actor=sup,
            specimen_type_id=serum.pk,
            expected_revision=serum.revision,
            reason="Use the revised name.",
            name="Revised serum",
        )
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=1, reason="Reworded.", label="Leak"
        )
        correct_accession(
            actor=sup,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Receipt slip rechecked.",
            collected_on=accession.collected_on - datetime.timedelta(days=2),
        )

    pages = []
    get = client.get
    monkeypatch.setattr(client, "get", lambda *args: pages.append(get(*args)) or pages[-1])
    recovered = recover(client, cs, url_of("add", accession), edits, intervene)
    assert recovered["specimen_type"] == recovered["rejection_reason"] == ""
    assert recovered["collected_on"] == "" and recovered["rejection_note"] == "Lid cracked."
    said = plain(body_in(pages[-1], code))
    again = "Choose again. The original wording could not be confirmed after sign-in."
    assert words(code, again) in said
    assert both(code, "From the laboratory's list of rejection reasons.", again) in said
    date_help = (
        "Shows the accession's collection date. Change it only when this specimen was collected on "
        "another day."
    )
    date_again = (
        "Enter the date again. The accession collection date you saw before sign-in could not be "
        "confirmed."
    )
    assert both(code, date_help, date_again) in said


# --- What stays as recorded, and in English -----------------------------------------------------


def test_the_history_stores_the_same_values_in_any_language(accession, serum, leaked, sup, read_in):
    client = read_in("ar", sup)
    url = url_of("add", accession)
    data = typed(
        client,
        url,
        specimen_type=serum.pk,
        coolant_state="dry_ice",
        container_problems=["leaked"],
        decision="rejected",
        rejection_reason=leaked.pk,
        rejection_note="Lid cracked.",
    )
    assert client.post(url, data).status_code == 302
    after = AuditEvent.objects.get(action="specimen.added").after
    assert after["coolant_state"] == "dry_ice" and after["container_problems"] == ["leaked"]
    assert after["decision"] == "rejected" and after["rejection_reason_label"] == leaked.label
    assert after["specimen_type_name"] == serum.name


@pytest.mark.parametrize("code", CHOSEN)
def test_the_form_that_records_a_pool_stays_in_english(sources, cs, read_in, code):
    url = reverse("accessions:pool-add", args=[sources[0].accession_id])
    client = read_in("en", cs)
    data = typed(client, url, reference="EXT-A", decision="deviation")
    english = main_part(client.get(url))[1]
    client = read_in(code, cs)
    page = client.get(url)
    tag, body = main_part(page)
    assert 'lang="en"' in tag

    def own(text):
        """What the page itself says: the controls' words around it are the frame's."""
        inside = re.findall(r"<(legend|label|option|h1)\b[^>]*>(.*?)</\1>", text, re.S)
        helps = re.findall(r'class="form-text"[^>]*>(.*?)</div>', text, re.S)
        return [plain(found) for _tag, found in inside] + [plain(found) for found in helps]

    assert own(body) == own(english) and len(own(body)) > 30
    assert "\u2066" not in body
    data |= {"members": [row.pk for row in sources], "coolant_state": "cold", "containers": "1"}
    data["specimen_type"] = sources[0].specimen_type_id
    errors = client.post(url, data).context["form"].errors
    assert errors == {"deviation": [specimens.REQUIRED], "report_statement": [specimens.REQUIRED]}
    errors = client.post(url, data | {"shown": ""}).context["form"].errors
    assert errors == {"__all__": [SHOWN_STALE]}


def test_a_pool_form_given_back_after_a_sign_in_stays_in_english(
    client, sources, serum, cs, sup, monkeypatch
):
    UserPreference.objects.create(user=cs, key=LANGUAGE_KEY, value="ar")
    edits = {"specimen_type": str(serum.pk), "coolant_state": "cold", "decision": "accepted"}

    def intervene():
        update_specimen_type(
            actor=sup,
            specimen_type_id=serum.pk,
            expected_revision=serum.revision,
            reason="Use the revised name.",
            name="Revised serum",
        )

    pages = []
    get = client.get
    monkeypatch.setattr(client, "get", lambda *args: pages.append(get(*args)) or pages[-1])
    url = reverse("accessions:pool-add", args=[sources[0].accession_id])
    assert recover(client, cs, url, edits, intervene)["specimen_type"] == ""
    help_text = str(pages[-1].context["form"].fields["specimen_type"].help_text)
    assert "The original wording could not be confirmed after sign-in." in help_text
    assert plain(help_text) in plain(main_part(pages[-1])[1])


def test_the_offer_of_a_correction_leaves_out_what_it_cannot_become(add, pending):
    decided = add(decision="accepted")
    values = [
        [str(value) for value, _label in form.fields["decision"].choices]
        for form in (
            CorrectSpecimenForm(accession=row.accession, specimen=row) for row in (pending, decided)
        )
    ]
    assert values == [
        ["pending", "accepted", "deviation", "rejected"],
        ["accepted", "deviation", "rejected"],
    ]


def test_markup_in_a_type_is_shown_as_written(accession, serum, sup, read_in):
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        reason="Use the revised name.",
        name="<b>Swab</b>",
    )
    for page in ("add", "receipt"):
        body = body_in(read_in("hi", sup).get(url_of(page, accession)), "hi")
        assert "<b>Swab" not in body and escape("<b>Swab</b>") in body


def test_an_animal_without_a_name_is_offered_by_its_number(receive, farm, cattle, sup, read_in):
    cow = Animal.objects.create(number="AN-000955", client=farm, species=cattle, sex="female")
    accession = receive(submitter=farm, animals=[cow])
    body = body_in(read_in("ur", sup).get(url_of("add", accession)), "ur")
    assert f"\u2066AN-000955\u2069 · \u2066{cattle.common_name}\u2069" in body
