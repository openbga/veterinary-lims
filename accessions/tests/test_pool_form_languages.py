"""The forms that record a pool and correct its membership in the person's language (core.language):
what they show, offer and refuse, and what they say when typing is given back after a sign-in.
Identifiers, animals, species, specimen types, tests and reasons stay as entered."""

import re

import pytest
from django.urls import reverse
from django.utils import translation
from django.utils.html import escape

from accessions import pool_rules, pools, specimens
from accessions.pool_models import REFERENCE_FORMAT, REFERENCE_TAKEN
from accessions.specimen_forms import SHOWN_STALE
from accessions.specimen_models import TESTABLE, Specimen
from accessions.specimen_wording import member_text
from accessions.specimens import add_specimen, correct_specimen
from catalog.models import SpecimenType
from catalog.services import update_specimen_type
from core.forms import REASON_HELP
from core.language import LANGUAGE_KEY
from core.models import AuditEvent, UserPreference

from .language_fixtures import (
    CHOSEN,
    EVERY,
    body_in,
    in_words,
    left_in_english,
    plain,
    refusals,
    texts,
    typed,
    words,
)
from .order_fixtures import place
from .pool_fixtures import amend, choice, receipt, set_limit, store
from .specimens.test_verify_recovery import recover

pytest_plugins = [
    "accessions.tests.order_fixtures",
    "accessions.tests.language_fixtures",
    "accessions.tests.pool_fixtures",
]
pytestmark = pytest.mark.django_db

DECISION = "specimen decision"
MEMBERS_HELP = (
    "Choose the specimen identifiers in the order on the external record. Each must belong to a "
    "different animal of the same species."
)
NOT_LISTED = "Choose a listed specimen from this accession."


def add_url(accession_id):
    return reverse("accessions:pool-add", args=[accession_id])


def correct_url(pool):
    return reverse("accessions:pool-correct", args=[pool.pk])


@pytest.fixture
def pool(cs, sources):
    return store(cs, sources[:2], reference="EXT-2026-A (pen 7)")


def filled(client, sources, **given):
    """What the form that records a pool posts once it is filled in."""
    first = sources[0]
    return typed(
        client,
        add_url(first.accession_id),
        reference="EXT-B",
        members=[sources[1].pk, first.pk],
        specimen_type=first.specimen_type_id,
        containers="1",
        coolant_state="none",
        decision="accepted",
        **given,
    )


def records_of(sources, pool=None):
    """Every text on a form that stays as the laboratory recorded it."""
    kept = {
        *SpecimenType.objects.values_list("name", flat=True),
        sources[0].accession.number,
        *(row.code for row in sources),
        *(member_text(row) for row in sources),
        *"*(",
    }
    return kept | ({pool.code, pool.subject.number} if pool else set())


# --- What the forms show ------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_recording_a_pool_is_in_the_persons_language(sources, cs, read_in, code):
    url = add_url(sources[0].accession_id)
    english = body_in(read_in("en", cs).get(url), "en")
    page = read_in(code, cs).get(url)
    body = body_in(page, code)
    said = plain(body)
    title = words(code, "Record pool")
    assert plain(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)) == title
    assert f"<title>{title} · OpenBGA Veterinary LIMS</title>" in page.content.decode()
    assert re.search(rf'<button[^>]*type="submit"[^>]*>\s*{re.escape(title)}', body)
    for text in (
        "Accessions",
        "Existing pool",
        "External pool identifier",
        "Copy the identifier from the record. It stays fixed on this accession.",
        "Member specimens",
        MEMBERS_HELP,
        "Specimen type",
        "Containers",
        "Collection date",
        "Coolant on arrival",
        "Container problems",
        "Receipt decision",
        "Copy the recorded receipt decision.",
        "Client consulted",
        "Statement for the report",
    ):
        assert words(code, text) in said, text
    choices = page.context["form"].fields["decision"].choices
    with translation.override(code):
        offered = [(str(value), str(label)) for value, label in choices]
    assert offered == [
        ("accepted", words(code, "Accepted", DECISION)),
        ("deviation", words(code, "Accepted with a deviation", DECISION)),
    ]
    assert len(offered) == len(TESTABLE)
    for row in sources:
        assert row.code in said and row.subject.number in said
    if code != "en":
        assert left_in_english(english, body, records_of(sources)) == set()


@pytest.mark.parametrize("code", EVERY)
def test_correcting_a_membership_is_in_the_persons_language(sources, pool, cs, read_in, code):
    english = body_in(read_in("en", cs).get(correct_url(pool)), "en")
    page = read_in(code, cs).get(correct_url(pool))
    body = body_in(page, code)
    said = plain(body)
    title = words(code, "Correct pool membership")
    assert plain(re.search(r"<h1[^>]*>(.*?)</h1>", body, re.S).group(1)) == title
    assert f"<title>{title} · OpenBGA Veterinary LIMS</title>" in page.content.decode()
    assert words(code, "Save correction") in texts(body)
    for text in (
        "Accessions",
        "Pool membership",
        "Member specimens",
        MEMBERS_HELP,
        "Reason for correction",
        REASON_HELP,
    ):
        assert words(code, text) in said, text
    for record in (pool.code, "EXT-2026-A (pen 7)", *(row.code for row in sources)):
        assert record in said
    if code != "en":
        # "Pool" is the word in Spanish, French, Portuguese and Indonesian too.
        kept = records_of(sources, pool) | {", pool"}
        assert left_in_english(english, body, kept) == set()


def test_in_english_the_forms_read_as_before(sources, pool, cs, read_in):
    client = read_in("en", cs)
    number = pool.accession.number
    said = plain(body_in(client.get(add_url(pool.accession_id)), "en"))
    assert (
        f"Accession {number} . Record an existing pool from the supplied membership list. Its "
        "results belong to the pool as a whole."
    ) in said
    said = plain(body_in(client.get(correct_url(pool)), "en"))
    assert (
        f"Accession {number} , pool EXT-2026-A (pen 7) ( {pool.code} ). Each correction keeps the "
        "earlier list and its reason."
    ) in said
    options = choice(cs, pool.accession)
    assert {pk: member_text(row) for pk, row in options.specimens.items()} == options.labels


@pytest.mark.parametrize("code", EVERY)
def test_a_member_from_a_many_animal_receipt_keeps_its_reference(
    sources, pool, cs, read_in, monkeypatch, code
):
    """A tube's word is the person's; the reference on it, and an animal's own, stay as entered."""
    from accessions.bulk_models import BulkRow

    first, _second, third = sources
    shown = add_specimen(
        actor=cs,
        accession_id=pool.accession_id,
        subject=third.subject_id,
        is_demonstration=True,
        **receipt(first.specimen_type),
    )
    rows = {
        first.pk: BulkRow(reference="T-5", is_tube=True),
        shown.pk: BulkRow(reference="Ear 41", is_tube=False),
    }
    monkeypatch.setattr(
        "accessions.specimen_wording.original_receipt", lambda row, _subject: rows.get(row.pk)
    )
    body = body_in(read_in(code, cs).get(correct_url(pool)), code)
    labels = {plain(text) for text in re.findall(r"<option[^>]*>(.*?)</option>", body, re.S)}
    tube = in_words(code, "Tube %(reference)s", "receipt") % {"reference": "T-5"}
    assert (tube == "Tube T-5") is (code in ("en", "fr"))
    mark = words(code, "(demonstration)")
    animal, species = third.subject.number, third.subject.species_name
    assert {
        f"{first.code} · {first.subject.number} · {tube} · {species}",
        f"{shown.code} {mark} · {animal} · Ear 41 · {species}",
        f"{third.code} · {animal} · {species}",
    } <= labels


@pytest.mark.parametrize("code", EVERY)
def test_an_accession_without_eligible_specimens_says_so(receive, rex, cs, read_in, code):
    accession = receive(animals=[rex])
    said = plain(body_in(read_in(code, cs).get(add_url(accession.pk)), code))
    for text in (
        "No eligible specimens",
        "This accession has no eligible individual specimens to list.",
    ):
        assert words(code, text) in said


def test_records_are_set_apart_right_to_left(sources, pool, cs, read_in):
    client = read_in("ar", cs)
    add, correct = (
        body_in(client.get(url), "ar") for url in (add_url(pool.accession_id), correct_url(pool))
    )
    first = sources[0]
    option = (
        f"\u2066{first.code}\u2069 · \u2066{first.subject.number}\u2069 · "
        f"\u2066{first.subject.species_name}\u2069"
    )
    assert option in add and option in correct
    assert f"\u2066{first.specimen_type.name}\u2069" in add
    assert f'<span class="vr-id-text">{pool.code}</span>' in correct
    assert '<span class="vr-id vr-id-wrap vr-id-whole">EXT-2026-A (pen 7)</span>' in correct
    client = read_in("es", cs)
    for url in (add_url(pool.accession_id), correct_url(pool)):
        assert "\u2066" not in body_in(client.get(url), "es")


@pytest.mark.parametrize("code", EVERY)
def test_markup_and_percent_signs_in_a_reference_are_shown_as_written(sources, cs, read_in, code):
    reference = "<b>7</b> 5% %s %(x)s {0}"
    target = store(cs, sources[:2], reference=reference)
    body = body_in(read_in(code, cs).get(correct_url(target)), code)
    assert "<b>7" not in body and escape(reference) in body


# --- What they refuse ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_pool_says_why(sources, pool, cs, serum, read_in, monkeypatch, code):
    client = read_in(code, cs)
    url = add_url(pool.accession_id)
    good = filled(client, sources)

    def said(*apart, **given):
        return refusals(client, url, good | given, *apart)

    first = sources[0].pk
    eligible = {"members": [words(code, pools.ELIGIBLE)]}
    assert said(members=[first]) == eligible
    assert said(members=[first, first]) == eligible
    assert said(members=[first, pool.pk]) == {"members": [words(code, NOT_LISTED)]}
    assert said(reference="ext 2026 a pen 7") == {"__all__": [words(code, REFERENCE_TAKEN)]}
    assert said(reference="--- / ---") == {"reference": [words(code, REFERENCE_FORMAT)]}
    stale = {"__all__": [words(code, pools.STALE)]}
    current = words(code, SHOWN_STALE)
    assert said(shown="") == {"__all__": [current]}
    required = words(code, specimens.REQUIRED)
    assert said(decision="deviation") == {"deviation": [required], "report_statement": [required]}
    empty = said(reference="", members=[], specimen_type="", containers="", coolant_state="")
    assert set(empty) == {"reference", "members", "specimen_type", "containers", "coolant_state"}
    unknown = said(decision="pending", containers="0", reference="9" * 61)
    assert set(unknown) == {"decision", "containers", "reference"}
    if code != "en":
        found = [text for refused in (empty, unknown) for rows in refused.values() for text in rows]
        assert "This field is required." not in found
        assert not any(text.startswith(("Select a valid", "Ensure this")) for text in found)
    with monkeypatch.context() as patched:
        patched.setattr("accessions.pools.pools_open", lambda _accession: False)
        assert said() == {"__all__": [words(code, pool_rules.FINAL_RELEASED)]}
    correct_specimen(
        actor=cs,
        specimen_id=sources[2].pk,
        expected_revision=sources[2].revision,
        containers=2,
        reason="Recounted the tubes.",
    )
    assert said() == stale
    assert Specimen.objects.filter(subject__kind="pool").count() == 1


@pytest.mark.parametrize("code", EVERY)
def test_a_renamed_type_is_named_once_and_set_apart(sources, cs, sup, serum, read_in, code):
    """The refusal comes from the form as posted and is shown on the form drawn again."""
    client = read_in(code, cs)
    good = filled(client, sources)
    update_specimen_type(
        actor=sup,
        specimen_type_id=serum.pk,
        expected_revision=serum.revision,
        reason="Use the revised name.",
        name="Revised serum",
    )
    url = add_url(sources[0].accession_id)
    renamed = words(code, specimens.TYPE_RENAMED, name="Revised serum")
    assert refusals(client, url, good, "Revised serum") == {"specimen_type": [renamed]}
    page = client.post(url, good)
    with translation.override(code):
        (shown,) = page.context["form"].errors["specimen_type"]
    marks = 1 if code in ("ar", "ur") else 0
    assert str(shown).count("\u2066") == str(shown).count("\u2069") == marks


@pytest.mark.parametrize("code", EVERY)
def test_a_refused_correction_says_why(sources, pool, cs, sup, titre, read_in, monkeypatch, code):
    client = read_in(code, cs)
    url = correct_url(pool)
    first, second, third = sources
    good = typed(client, url, members=[second.pk, first.pk], reason="Read the list again.")

    def said(*apart, **given):
        return refusals(client, url, good | given, *apart)

    unchanged = [words(code, pools.UNCHANGED)]
    assert said(members=[first.pk, second.pk]) == {"members": unchanged}
    assert said(members=[first.pk]) == {"members": [words(code, pools.ELIGIBLE)]}
    assert said(members=[first.pk, pool.pk]) == {"members": [words(code, NOT_LISTED)]}
    assert set(said(members=[], reason="")) == {"members", "reason"}
    assert said(pool_shown="") == {"__all__": [words(code, pools.STALE)]}
    test = set_limit(sup, titre, [first, second])
    place(cs, pool, test)
    good = typed(client, url, members=[third.pk, second.pk, first.pk], reason="Read again.")
    over = words(code, pool_rules.OVER_LIMIT, names=test.code)
    assert said(test.code) == {"members": [over]}
    with monkeypatch.context() as patched:
        patched.setattr("accessions.pools.has_pool_results", lambda _specimen: True)
        assert said() == {"__all__": [words(code, pools.HAS_RESULTS)]}
    amend(cs, pool, [second, third])
    assert said() == {"__all__": [words(code, pools.STALE)]}


def test_ordering_on_a_pool_still_names_the_tests_in_english(sources, pool, cs, sup, titre):
    """The forms that order tests are in English: the service's refusal is as it was."""
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError) as refused:
        place(cs, pool, titre)
    assert refused.value.message_dict == {
        "tests": [
            "The following tests have no recorded pool limit or allow fewer members than this "
            f"record lists: {titre.code}."
        ]
    }


# --- Saving, and typing given back --------------------------------------------------------------


def test_the_history_stores_the_same_values_in_any_language(sources, cs, read_in):
    client = read_in("ar", cs)
    url = add_url(sources[0].accession_id)
    assert client.post(url, filled(client, sources)).status_code == 302
    pool = Specimen.objects.get(subject__kind="pool")
    after = AuditEvent.objects.get(action="specimen.pool_recorded").after
    assert after["members"] == [sources[1].pk, sources[0].pk]
    assert pool.subject.pool.reference == "EXT-B" and pool.decision == "accepted"
    url = correct_url(pool)
    data = typed(client, url, members=[sources[0].pk, sources[1].pk], reason="Read again.")
    assert client.post(url, data).status_code == 302
    event = AuditEvent.objects.get(action="specimen.pool_corrected")
    assert event.reason == "Read again."
    assert event.after["members"] == [sources[0].pk, sources[1].pk]


def test_a_choice_made_in_one_language_is_saved_in_another(sources, cs, read_in):
    """What a form shows is claimed by the records, not by their words."""
    data = filled(read_in("ur", cs), sources)
    client = read_in("fr", cs)
    assert client.post(add_url(sources[0].accession_id), data).status_code == 302


@pytest.mark.parametrize("code", CHOSEN)
@pytest.mark.parametrize("correcting", [False, True])
def test_typing_given_back_after_a_sign_in_says_what_to_choose_again(
    client, sources, pool, cs, sup, serum, monkeypatch, correcting, code
):
    UserPreference.objects.create(user=cs, key=LANGUAGE_KEY, value=code)
    edits = {"members": str(sources[0].pk)}
    if correcting:
        edits |= {"reason": "Read the list again."}
    else:
        edits |= {"specimen_type": str(serum.pk), "coolant_state": "cold", "decision": "accepted"}

    def intervene():
        correct_specimen(
            actor=cs,
            specimen_id=sources[2].pk,
            expected_revision=sources[2].revision,
            containers=2,
            reason="Recounted the tubes.",
        )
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
    url = correct_url(pool) if correcting else add_url(pool.accession_id)
    recover(client, cs, url, edits, intervene)
    said = plain(body_in(pages[-1], code))
    two = in_words(code, "{first} {second}", "two sentences")
    again = two.format(first=words(code, MEMBERS_HELP), second=words(code, pools.STALE))
    assert plain(again) in said
    assert pages[-1].context["form"]["members"].value() == []
    if not correcting:
        renamed = "Choose again. The original wording could not be confirmed after sign-in."
        assert words(code, renamed) in said


def test_literal_words_agree_with_what_they_name(sources, pool, cs, read_in):
    """Written out, as a test that reads the catalogue cannot see a wrong term: a pool's members are
    never the accession's other specimens, and the page is never said to be the pool's report."""
    wanted = {
        "es": ("Muestras del pool", "Guardar corrección", "Composición del pool"),
        "fr": ("Échantillons du pool", "Enregistrer la correction", "Composition du pool"),
        "ar": ("العينات المكوِّنة", "حفظ التصحيح", "مكونات العينة المجمَّعة"),
        "zh-hans": ("组成样本", "保存更正", "混合样本的组成"),
    }
    for code, found in wanted.items():
        said = plain(body_in(read_in(code, cs).get(correct_url(pool)), code))
        assert all(text in said for text in found), code
