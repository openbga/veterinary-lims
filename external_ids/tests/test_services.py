"""external_ids.services: adding, correcting and ending identifiers of other systems on each kind
of record, and keeping the list of systems; who may do each, what is stored and compared, the
claims a form carries, the typed arguments, the refusals for a cancelled accession and an inactive
animal, what the history keeps, and the refusal at a stricter isolation."""

import json
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from accessions.services import cancel_accession
from animals.services import update_animal
from external_ids import services
from external_ids.identifiers import VALUE_MAX, identifier_key
from external_ids.models import ExternalIdentifier, ExternalSystem
from external_ids.selectors import identifier_carriers, record_identifiers
from external_ids.services import (
    add_identifier,
    correct_identifier,
    create_system,
    end_identifier,
    update_system,
)

from .conftest import (
    ANIMAL_KEEPERS,
    NOT_ANIMAL_KEEPERS,
    NOT_RECEIVERS,
    NOT_SYSTEM_KEEPERS,
    READERS,
    RECEIVERS,
    SYSTEM_KEEPERS,
)
from .helpers import KINDS, event_count, events, insert_identifier, run, two_records

CHANGERS = {"accession": RECEIVERS, "animal": ANIMAL_KEEPERS, "specimen": RECEIVERS}
NOT_CHANGERS = {"accession": NOT_RECEIVERS, "animal": NOT_ANIMAL_KEEPERS, "specimen": NOT_RECEIVERS}
LABELS = {
    "accession": lambda record: f"Accession {record.number}",
    "animal": lambda record: f"Animal {record.number}",
    "specimen": lambda record: f"Specimen {record.code}",
}


@pytest.fixture(params=KINDS)
def kind(request):
    return request.param


@pytest.fixture
def pair(kind, receive, rex, cow, serum, cs):
    """Two records of the kind under test."""
    return two_records(kind, receive=receive, rex=rex, cow=cow, serum=serum, cs=cs)


def messages(exc):
    return exc.value.message_dict if hasattr(exc.value, "error_dict") else exc.value.messages


def text_of(exc):
    return json.dumps(messages(exc))


def shown(identifier):
    """The shown revision a page drawn now would post for `identifier` as the caller holds it:
    its revision, with its system's as it stands (ExternalIdentifier.shown_revision)."""
    system = ExternalSystem.objects.get(pk=identifier.system_id)
    return identifier.revision + system.revision - 1


def correct(actor, identifier, value, reason="Typo", revision=None):
    return correct_identifier(
        actor=actor,
        identifier_id=identifier.pk,
        expected_revision=shown(identifier) if revision is None else revision,
        value=value,
        reason=reason,
    )


def end(actor, identifier, reason="Wrong record", revision=None):
    return end_identifier(
        actor=actor,
        identifier_id=identifier.pk,
        expected_revision=shown(identifier) if revision is None else revision,
        reason=reason,
    )


def fresh(identifier):
    return ExternalIdentifier.objects.get(pk=identifier.pk)


# --- Who may do what ----------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", READERS)
def test_each_role_changes_identifiers_only_where_it_may(
    make_user, add, cs, pair, visits, kind, role
):
    first, second = pair
    actor = make_user(f"r-{role}", role)
    existing = add(first, visits, "EXISTING-1")  # by client services, who may on every kind
    before = event_count()
    if role in CHANGERS[kind]:
        created = add(second, visits, "V-1", actor=actor)
        fixed = correct(actor, created, "V-2")
        ended = end(actor, fixed)
        assert created.created_by == actor and ended.ended_by == actor
        assert event_count() == before + 3
    else:
        with pytest.raises(PermissionDenied):
            add(second, visits, "V-1", actor=actor)
        with pytest.raises(PermissionDenied):
            correct(actor, existing, "V-2")
        with pytest.raises(PermissionDenied):
            end(actor, existing)
        assert event_count() == before
        assert fresh(existing).revision == 1 and not fresh(existing).is_ended
        assert ExternalIdentifier.objects.count() == 1


@pytest.mark.django_db
def test_an_animal_keeper_who_cannot_receive_changes_animals_only(
    make_user, add, rex, accession, visits
):
    tech = make_user("tech", "technologist")
    assert add(rex, visits, "V-1", actor=tech).kind == "animal"
    with pytest.raises(PermissionDenied):
        add(accession, visits, "V-1", actor=tech)
    added = add(accession, visits, "V-1")
    with pytest.raises(PermissionDenied):
        correct(tech, added, "V-2")
    with pytest.raises(PermissionDenied):
        end(tech, added)


@pytest.mark.django_db
def test_staff_without_a_role_portal_and_inactive_accounts_are_refused(
    make_user, add, accession, clinic, visits
):
    added = add(accession, visits, "V-1")
    for actor in (
        make_user("nobody"),
        make_user("portal", client=clinic),
        make_user("gone", "client_services", is_active=False),
    ):
        with pytest.raises(PermissionDenied):
            add(accession, visits, "V-2", actor=actor)
        with pytest.raises(PermissionDenied):
            correct(actor, added, "V-3")
        with pytest.raises(PermissionDenied):
            end(actor, added)
        with pytest.raises(PermissionDenied):
            create_system(actor=actor, code="X", name="Name", scheme="Scheme")
        with pytest.raises(PermissionDenied):
            update_system(
                actor=actor,
                system_id=visits.pk,
                expected_revision=1,
                reason="x",
                name="Other",
            )
    assert not events(added)[1:]


@pytest.mark.django_db
@pytest.mark.parametrize("who", ["pathologist", "billing", "nobody", "portal"])
def test_a_non_changer_learns_nothing_about_whether_an_identifier_exists(
    make_user, add, cs, accession, visits, clinic, who
):
    actor = (
        make_user("portal", client=clinic)
        if who == "portal"
        else make_user(who, *(() if who == "nobody" else (who,)))
    )
    added = add(accession, visits, "V-1")
    missing = added.pk + 1000
    for identifier_id in (added.pk, missing):
        with pytest.raises(PermissionDenied):
            correct_identifier(
                actor=actor,
                identifier_id=identifier_id,
                expected_revision=1,
                value="V-2",
                reason="x",
            )
        with pytest.raises(PermissionDenied):
            end_identifier(
                actor=actor, identifier_id=identifier_id, expected_revision=1, reason="x"
            )
    # a changer is told it is gone, in the ordinary way
    with pytest.raises(ValidationError) as exc:
        correct_identifier(
            actor=cs,
            identifier_id=missing,
            expected_revision=1,
            value="V-2",
            reason="x",
        )
    assert services.IDENTIFIER_CHANGED in exc.value.messages


@pytest.mark.django_db
def test_the_refusal_does_not_depend_on_the_reason_or_revision_asked_with(
    make_user, add, accession, visits
):
    pathologist = make_user("path", "pathologist")
    added = add(accession, visits, "V-1")
    # a bad reason and a bad revision are never reached by someone who may not ask
    for reason, revision in (("", 1), (None, "x"), (5, None)):
        with pytest.raises(PermissionDenied):
            correct_identifier(
                actor=pathologist,
                identifier_id=added.pk,
                expected_revision=revision,
                value="V-2",
                reason=reason,
            )
        with pytest.raises(PermissionDenied):
            end_identifier(
                actor=pathologist, identifier_id=added.pk, expected_revision=revision, reason=reason
            )


# --- The value: stored as written, compared by its key -----------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("typed", "value", "key"),
    [
        ("  V-1023  ", "V-1023", "v-1023"),
        ("V - 1023", "V - 1023", "v-1023"),
        ("v-1023", "v-1023", "v-1023"),
        (" V-1023 ", "V-1023", "v-1023"),  # em space and no-break space at the ends
        ("ＡＢ１２", "ＡＢ１２", "ab12"),  # full-width letters and digits compare as ASCII
        ("Straße 7", "Straße 7", "strasse7"),
        ("ﬃ-9", "ﬃ-9", "ffi-9"),
        ("12-3", "12-3", "12-3"),
        ("00123", "00123", "00123"),  # opaque: never a number
        ("-", "-", "-"),
    ],
)
def test_the_value_is_stored_as_written_and_compared_by_its_key(
    add, accession, visits, typed, value, key
):
    added = add(accession, visits, typed)
    stored = fresh(added)
    assert stored.value == value
    assert stored.key == key == identifier_key(value)


@pytest.mark.django_db
def test_a_value_of_the_longest_length_is_kept(add, accession, visits):
    assert len(add(accession, visits, "A" * VALUE_MAX).value) == VALUE_MAX


@pytest.mark.django_db
@pytest.mark.parametrize(
    "typed",
    [
        "",
        "   ",
        "  ",
        None,
        "A" * (VALUE_MAX + 1),
        " " + "A" * (VALUE_MAX + 1) + " ",
        "\ufdfa" * 41,  # 41 characters, a key of 615 (over KEY_MAX)
        "V​1",  # zero width space
        "V‍1",
        "﻿V1",
        "V\x001",
        "V\t1",
        "V\n1",
        "V\r1",
        "V\x7f1",
        "V  1",
        "V  1",
        "V‮1",  # right-to-left override
        "V­1",  # soft hyphen
        123,
        1.5,
        True,
        b"V-1",
        ["V-1"],
        {"v": 1},
    ],
)
def test_a_value_that_is_empty_too_long_invisible_or_not_text_is_refused_on_value(
    add, accession, visits, typed
):
    before = event_count()
    with pytest.raises(ValidationError) as exc:
        add(accession, visits, typed)
    assert "value" in exc.value.message_dict
    assert not ExternalIdentifier.objects.exists()
    assert event_count() == before


@pytest.mark.django_db
@pytest.mark.parametrize("typed", ["", "V​1", "A" * 201, 5, None, ["x"]])
def test_a_corrected_value_is_checked_the_same_way(add, accession, visits, cs, typed):
    added = add(accession, visits, "V-1")
    with pytest.raises(ValidationError) as exc:
        correct(cs, added, typed)
    assert "value" in exc.value.message_dict
    assert fresh(added).value == "V-1" and fresh(added).revision == 1


@pytest.mark.django_db
def test_a_corrected_value_is_stored_as_written_with_its_key(add, accession, visits, cs):
    added = add(accession, visits, "V-1")
    fixed = correct(cs, added, "  Ｖ - 2 ")
    stored = fresh(fixed)
    assert (stored.value, stored.key, stored.revision) == ("Ｖ - 2", "v-2", 2)


# --- One holder per system and kind -------------------------------------------------------------


@pytest.mark.django_db
def test_another_record_of_the_kind_cannot_hold_the_value_and_is_named(add, pair, visits, kind):
    first, second = pair
    add(first, visits, "V-1023")
    with pytest.raises(ValidationError) as exc:
        add(second, visits, "V-1023")
    assert LABELS[kind](first) in text_of(exc)
    assert "value" in exc.value.message_dict
    assert ExternalIdentifier.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "variant", ["v-1023", "V-1023", " V-1023 ", "V - 1023", "v - 10 23", "Ｖ-１０２３"]
)
def test_case_space_and_width_variants_collide(add, pair, visits, kind, variant):
    first, second = pair
    add(first, visits, "V-1023")
    with pytest.raises(ValidationError) as exc:
        add(second, visits, variant)
    assert LABELS[kind](first) in text_of(exc)


@pytest.mark.django_db
@pytest.mark.parametrize("variant", ["V1023", "V_1023", "V.1023", "V--1023", "V-1023-", "1023"])
def test_punctuation_variants_do_not_collide(add, pair, visits, variant):
    first, second = pair
    add(first, visits, "V-1023")
    assert add(second, visits, variant).value == variant


@pytest.mark.django_db
def test_the_same_record_adding_it_again_is_told_so(add, pair, visits):
    first, _ = pair
    add(first, visits, "V-1023")
    with pytest.raises(ValidationError) as exc:
        add(first, visits, "v-1023")
    assert services.ALREADY_HERE in exc.value.message_dict["value"]


@pytest.mark.django_db
def test_the_same_value_of_another_system_is_allowed(add, pair, visits, referral):
    first, second = pair
    add(first, visits, "V-1023")
    assert add(second, referral, "V-1023").system == referral
    assert add(first, referral, "V-1024").system == referral


@pytest.mark.django_db
def test_the_same_value_on_another_kind_is_allowed(add, accession, rex, specimen, visits):
    add(accession, visits, "V-1023")
    add(rex, visits, "V-1023")
    add(specimen, visits, "V-1023")
    assert ExternalIdentifier.objects.filter(key="v-1023").count() == 3
    assert {i.kind for i in identifier_carriers(visits, "V-1023")} == {
        "accession",
        "animal",
        "specimen",
    }


@pytest.mark.django_db
def test_two_identifiers_of_one_system_on_one_record_are_allowed(add, pair, visits):
    first, _ = pair
    add(first, visits, "V-1")
    add(first, visits, "V-2")
    assert record_identifiers(first).count() == 2


@pytest.mark.django_db
def test_after_ending_the_value_can_be_added_to_another_record(add, pair, visits, cs, kind):
    first, second = pair
    held = add(first, visits, "V-1023")
    end(cs, held)
    moved = add(second, visits, "v-1023")
    assert moved.record_id == second.pk
    assert [i.pk for i in identifier_carriers(visits, "V-1023")] == [moved.pk]
    # the ended one stays on the first record, and the first may even take it again
    assert record_identifiers(first, include_ended=True).count() == 1
    with pytest.raises(ValidationError) as exc:
        add(first, visits, "V-1023")
    assert LABELS[kind](second) in text_of(exc)


# --- Correcting ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_correction_that_changes_nothing_is_refused(add, accession, visits, cs):
    added = add(accession, visits, "V-1023")
    before = event_count()
    for same in ("V-1023", "  V-1023 "):
        with pytest.raises(ValidationError) as exc:
            correct(cs, added, same)
        assert services.NO_CHANGE in exc.value.messages
    assert fresh(added).revision == 1 and event_count() == before


@pytest.mark.django_db
@pytest.mark.parametrize("new", ["v-1023", "V - 1023", "v - 10 23"])
def test_a_change_of_case_or_spaces_only_is_a_correction(add, accession, visits, cs, new):
    added = add(accession, visits, "V-1023")
    fixed = correct(cs, added, new)
    assert fresh(fixed).value == new.strip() and fresh(fixed).key == "v-1023"
    assert fresh(fixed).revision == 2


@pytest.mark.django_db
def test_a_correction_to_a_value_another_record_holds_is_refused_and_names_it(
    add, pair, visits, cs, kind
):
    first, second = pair
    add(first, visits, "V-1")
    mine = add(second, visits, "V-2")
    with pytest.raises(ValidationError) as exc:
        correct(cs, mine, "v - 1")
    assert LABELS[kind](first) in text_of(exc)
    assert fresh(mine).value == "V-2"


@pytest.mark.django_db
def test_a_correction_to_a_value_the_record_holds_itself_is_refused(add, accession, visits, cs):
    add(accession, visits, "V-1")
    mine = add(accession, visits, "V-2")
    with pytest.raises(ValidationError) as exc:
        correct(cs, mine, "V-1")
    assert services.ALREADY_HERE in exc.value.message_dict["value"]


@pytest.mark.django_db
def test_a_correction_may_take_a_value_that_was_ended_elsewhere(add, pair, visits, cs):
    first, second = pair
    end(cs, add(first, visits, "V-1"))
    mine = add(second, visits, "V-2")
    assert fresh(correct(cs, mine, "V-1")).key == "v-1"


@pytest.mark.django_db
def test_an_ended_identifier_is_not_corrected_or_ended_again(add, accession, visits, cs):
    added = end(cs, add(accession, visits, "V-1"))
    with pytest.raises(ValidationError) as exc:
        correct(cs, added, "V-2")
    assert services.ENDED in exc.value.messages
    with pytest.raises(ValidationError) as exc:
        end(cs, added)
    assert services.ENDED in exc.value.messages


@pytest.mark.django_db
def test_a_stale_revision_is_refused_for_correcting_and_ending(add, accession, visits, cs):
    added = add(accession, visits, "V-1")
    correct(cs, added, "V-2")
    for call in (
        lambda: correct(cs, added, "V-3", revision=1),
        lambda: end(cs, added, revision=1),
        lambda: correct(cs, added, "V-3", revision=3),
    ):
        with pytest.raises(ValidationError) as exc:
            call()
        assert services.IDENTIFIER_CHANGED in exc.value.messages
    assert fresh(added).value == "V-2" and fresh(added).revision == 2


@pytest.mark.django_db
def test_an_identifier_that_does_not_exist_is_refused(cs):
    for call in (
        lambda: correct_identifier(
            actor=cs, identifier_id=987654, expected_revision=1, value="V", reason="x"
        ),
        lambda: end_identifier(actor=cs, identifier_id=987654, expected_revision=1, reason="x"),
    ):
        with pytest.raises(ValidationError) as exc:
            call()
        assert services.IDENTIFIER_CHANGED in exc.value.messages


@pytest.mark.django_db
def test_a_correction_and_an_end_need_a_reason(add, accession, visits, cs):
    added = add(accession, visits, "V-1")
    for reason in ("", "   ", None, 5, ["x"]):
        with pytest.raises(ValidationError) as exc:
            correct(cs, added, "V-2", reason=reason)
        assert "reason" in exc.value.message_dict
        with pytest.raises(ValidationError) as exc:
            end(cs, added, reason=reason)
        assert "reason" in exc.value.message_dict
    assert fresh(added).revision == 1


@pytest.mark.django_db
def test_ending_keeps_the_identifier_and_records_when_who_and_why(add, accession, visits, cs):
    added = add(accession, visits, "V-1")
    ended = end(cs, added, reason="  Wrong visit  ")
    stored = fresh(ended)
    assert stored.is_ended and stored.ended_by == cs and stored.end_reason == "Wrong visit"
    assert stored.value == "V-1" and stored.revision == 2
    assert stored.ended_at is not None
    assert list(record_identifiers(accession)) == []
    assert list(record_identifiers(accession, include_ended=True)) == [stored]


# --- Claims, systems that are retired ------------------------------------------------------------


def add_with(cs, record, kind, system, value, shown):
    return add_identifier(
        actor=cs,
        kind=kind,
        record_id=record.pk,
        system=system.pk,
        value=value,
        system_shown=shown,
    )


@pytest.mark.django_db
def test_the_system_shown_is_required_and_must_match(cs, pair, visits, kind):
    record, _ = pair
    with pytest.raises(ValidationError) as exc:
        add_identifier(actor=cs, kind=kind, record_id=record.pk, system=visits.pk, value="V-1")
    assert services.SHOWN_MISSING in exc.value.message_dict["system"]
    for shown in (
        "",
        "Riverside Veterinary Clinic",
        "Riverside Veterinary Clinic · Requisition number",
    ):
        with pytest.raises(ValidationError) as exc:
            add_with(cs, record, kind, visits, "V-1", shown)
        assert "system" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        add_with(cs, record, kind, visits, "V-1", 123)
    assert "system" in exc.value.message_dict
    assert not ExternalIdentifier.objects.exists()
    assert add_with(cs, record, kind, visits, "V-1", str(visits)).system == visits


@pytest.mark.django_db
def test_a_system_renamed_after_the_form_was_shown_refuses_the_old_claim(
    add, cs, sup, accession, visits
):
    shown = str(visits)
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Renamed", name="Riverside Vets"
    )
    with pytest.raises(ValidationError) as exc:
        add_with(cs, accession, "accession", visits, "V-1", shown)
    assert "Riverside Vets" in exc.value.message_dict["system"][0]
    assert not ExternalIdentifier.objects.exists()
    visits.refresh_from_db()
    assert add_with(cs, accession, "accession", visits, "V-1", str(visits))


@pytest.mark.django_db
def test_a_retired_system_takes_no_new_identifier_but_keeps_its_old_ones(
    add, cs, sup, pair, visits, kind
):
    first, second = pair
    held = add(first, visits, "V-1")
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Retired", is_active=False
    )
    visits.refresh_from_db()
    with pytest.raises(ValidationError) as exc:
        add(second, visits, "V-2")
    assert services.SYSTEM_NOT_OFFERED in exc.value.message_dict["system"]
    # what it gave stays, and can be corrected and ended
    assert fresh(correct(cs, held, "V-1A")).value == "V-1A"
    end(cs, fresh(held))
    # and reactivated, it takes identifiers again
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=2, reason="Back", is_active=True
    )
    visits.refresh_from_db()
    assert add(second, visits, "V-2").value == "V-2"


@pytest.mark.django_db
def test_a_system_that_does_not_exist_is_refused(cs, accession):
    with pytest.raises(ValidationError) as exc:
        add_identifier(
            actor=cs,
            kind="accession",
            record_id=accession.pk,
            system=987654,
            value="V",
            system_shown="x",
        )
    assert "system" in exc.value.message_dict


@pytest.mark.django_db
def test_a_record_that_does_not_exist_is_refused(cs, visits, kind):
    with pytest.raises(ValidationError) as exc:
        add_with(cs, type("R", (), {"pk": 987654}), kind, visits, "V", str(visits))
    assert services.NO_RECORD in exc.value.messages


@pytest.mark.django_db
def test_a_record_or_a_system_may_be_given_as_the_instance(cs, accession, visits):
    added = add_identifier(
        actor=cs,
        kind="accession",
        record_id=accession,
        system=visits,
        value="V-1",
        system_shown=str(visits),
    )
    assert added.accession_id == accession.pk and added.system_id == visits.pk


# --- A cancelled accession, an inactive animal --------------------------------------------------


@pytest.fixture(params=["accession", "specimen"])
def cancelled_kind(request):
    return request.param


@pytest.mark.django_db
def test_a_cancelled_accession_and_its_specimens_refuse_add_and_correct_but_allow_end(
    add, cs, receive, rex, serum, visits, cancelled_kind
):
    from .helpers import new_specimen

    accession = receive(animals=[rex])
    other = receive(animals=[rex])
    if cancelled_kind == "accession":
        record, elsewhere = accession, other
    else:
        record, elsewhere = new_specimen(accession, serum, cs), new_specimen(other, serum, cs)
    kept = add(record, visits, "V-1")
    ended_later = add(record, visits, "V-2")
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    before = event_count()
    with pytest.raises(ValidationError) as exc:
        add(record, visits, "V-3")
    assert services.CANCELLED in exc.value.messages
    with pytest.raises(ValidationError) as exc:
        correct(cs, kept, "V-1A")
    assert services.CANCELLED in exc.value.messages
    assert event_count() == before and fresh(kept).value == "V-1"
    # a record elsewhere still takes identifiers, and the value of an ended one moves on
    end(cs, ended_later)
    assert add(elsewhere, visits, "V-2").record_id == elsewhere.pk
    assert fresh(ended_later).is_ended
    assert event_count() == before + 2


@pytest.mark.django_db
def test_every_specimen_of_a_cancelled_accession_is_closed(add, cs, receive, rex, serum, visits):
    from .helpers import new_specimen

    accession = receive(animals=[rex])
    first, second = new_specimen(accession, serum, cs), new_specimen(accession, serum, cs)
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=accession.revision, reason="Twice"
    )
    for specimen in (first, second):
        with pytest.raises(ValidationError):
            add(specimen, visits, "V-1")


@pytest.mark.django_db
def test_an_inactive_animal_refuses_add_and_correct_but_allows_end(add, cs, rex, cow, visits):
    kept = add(rex, visits, "V-1")
    ended_later = add(rex, visits, "V-2")
    update_animal(
        actor=cs, animal_id=rex.pk, expected_revision=rex.revision, reason="Died", is_active=False
    )
    before = event_count()
    with pytest.raises(ValidationError) as exc:
        add(rex, visits, "V-3")
    assert services.ANIMAL_INACTIVE in exc.value.messages
    with pytest.raises(ValidationError) as exc:
        correct(cs, kept, "V-1A")
    assert services.ANIMAL_INACTIVE in exc.value.messages
    assert event_count() == before
    end(cs, ended_later)
    assert add(cow, visits, "V-2").record_id == cow.pk
    # reactivated, it takes identifiers again
    rex.refresh_from_db()
    update_animal(
        actor=cs, animal_id=rex.pk, expected_revision=rex.revision, reason="Alive", is_active=True
    )
    assert add(rex, visits, "V-3").value == "V-3"
    assert fresh(correct(cs, fresh(kept), "V-1A")).value == "V-1A"


# --- Typed arguments ----------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["1", 1.0, True, None, Decimal(1), [1], "abc", ""])
def test_a_record_id_that_is_not_a_whole_number_is_a_validation_error(cs, visits, kind, bad):
    with pytest.raises(ValidationError) as exc:
        add_identifier(
            actor=cs,
            kind=kind,
            record_id=bad,
            system=visits.pk,
            value="V",
            system_shown=str(visits),
        )
    assert "record" in exc.value.message_dict


@pytest.mark.django_db
def test_a_record_of_another_model_is_a_validation_error(cs, accession, rex, visits):
    for kind, wrong in (("accession", rex), ("animal", accession), ("specimen", accession)):
        with pytest.raises(ValidationError) as exc:
            add_identifier(
                actor=cs,
                kind=kind,
                record_id=wrong,
                system=visits.pk,
                value="V",
                system_shown=str(visits),
            )
        assert "record" in exc.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [str(10**6), 1.0, True, None, Decimal(1), [1], "abc"])
def test_a_system_that_is_not_an_id_or_a_system_is_a_validation_error(cs, accession, bad):
    with pytest.raises(ValidationError) as exc:
        add_identifier(
            actor=cs,
            kind="accession",
            record_id=accession.pk,
            system=bad,
            value="V",
            system_shown="x",
        )
    assert "system" in exc.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize(
    "bad", [None, 1, "Accession", "ACCESSION", "other", "", ["accession"], True]
)
def test_a_kind_that_is_not_a_kind_is_a_validation_error(cs, accession, visits, bad):
    with pytest.raises(ValidationError) as exc:
        add_identifier(
            actor=cs,
            kind=bad,
            record_id=accession.pk,
            system=visits.pk,
            value="V",
            system_shown=str(visits),
        )
    assert "kind" in exc.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [True, False, "1", 1.0, None, Decimal(1), [1]])
def test_an_expected_revision_that_is_not_a_whole_number_is_a_validation_error(
    add, accession, visits, cs, sup, bad
):
    added = add(accession, visits, "V-1")
    with pytest.raises(ValidationError) as exc:
        correct_identifier(
            actor=cs, identifier_id=added.pk, expected_revision=bad, value="V-2", reason="x"
        )
    assert "expected_revision" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        end_identifier(actor=cs, identifier_id=added.pk, expected_revision=bad, reason="x")
    assert "expected_revision" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        update_system(
            actor=sup,
            system_id=visits.pk,
            expected_revision=bad,
            reason="x",
            name="Other",
        )
    assert "expected_revision" in exc.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["1", 1.0, True, None, Decimal(1), [1], "abc"])
def test_an_identifier_id_that_is_not_a_whole_number_is_a_validation_error(cs, bad):
    for call in (
        lambda: correct_identifier(
            actor=cs, identifier_id=bad, expected_revision=1, value="V", reason="x"
        ),
        lambda: end_identifier(actor=cs, identifier_id=bad, expected_revision=1, reason="x"),
    ):
        with pytest.raises(ValidationError) as exc:
            call()
        assert "identifier" in exc.value.message_dict


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [1, 0, "yes", "false", "", None, 1.0, [True], Decimal(1)])
def test_a_flag_that_is_not_a_boolean_is_a_validation_error_never_taken_as_yes(sup, visits, bad):
    with pytest.raises(ValidationError) as exc:
        update_system(
            actor=sup, system_id=visits.pk, expected_revision=1, reason="x", is_active=bad
        )
    assert "is_active" in exc.value.message_dict
    visits.refresh_from_db()
    assert visits.is_active and visits.revision == 1


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [5, 1.5, ["x"], b"x", True])
def test_system_text_that_is_not_text_is_a_validation_error(sup, visits, bad):
    for field in ("name", "scheme"):
        with pytest.raises(ValidationError) as exc:
            update_system(
                actor=sup, system_id=visits.pk, expected_revision=1, reason="x", **{field: bad}
            )
        assert field in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        update_system(actor=sup, system_id=visits.pk, expected_revision=1, reason="x", code=bad)
    assert "code" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        create_system(actor=sup, code=bad, name="N", scheme="S")
    assert "code" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        create_system(actor=sup, code="OK-1", name=bad, scheme="S")
    assert "name" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        create_system(actor=sup, code="OK-1", name="N", scheme=bad)
    assert "scheme" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        create_system(actor=sup, code="OK-1", name="N", scheme="S", reason=bad)
    assert "reason" in exc.value.message_dict
    assert not ExternalSystem.objects.filter(code="OK-1").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["1", 1.0, True, None, Decimal(1), "abc", [1]])
def test_a_system_id_that_is_not_a_whole_number_is_a_validation_error(sup, bad):
    with pytest.raises(ValidationError) as exc:
        update_system(actor=sup, system_id=bad, expected_revision=1, reason="x", name="Other")
    assert "system_id" in exc.value.message_dict


@pytest.mark.django_db
def test_an_unknown_system_argument_is_a_programming_error_not_a_save(sup, visits):
    with pytest.raises(TypeError):
        update_system(actor=sup, system_id=visits.pk, expected_revision=1, reason="x", colour="red")


# --- Systems ------------------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", SYSTEM_KEEPERS)
def test_system_keepers_create_and_update_systems(make_user, role):
    actor = make_user(f"k-{role}", role)
    row = create_system(actor=actor, code="K-1", name="Name", scheme="Scheme")
    renamed = update_system(
        actor=actor, system_id=row.pk, expected_revision=1, reason="Wording", name="Other"
    )
    assert renamed.name == "Other" and renamed.revision == 2


@pytest.mark.django_db
@pytest.mark.parametrize("role", NOT_SYSTEM_KEEPERS)
def test_other_staff_cannot_keep_the_list_of_systems(make_user, visits, role):
    actor = make_user(f"n-{role}", role)
    before = event_count()
    with pytest.raises(PermissionDenied):
        create_system(actor=actor, code="K-1", name="Name", scheme="Scheme")
    with pytest.raises(PermissionDenied):
        update_system(
            actor=actor, system_id=visits.pk, expected_revision=1, reason="x", name="Other"
        )
    assert event_count() == before and ExternalSystem.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("rvc-visit-2", "RVC-VISIT-2"),
        ("  ref_9  ", "REF_9"),
        ("A", "A"),
        ("9x", "9X"),
        ("Ab-Cd_1", "AB-CD_1"),
    ],
)
def test_a_code_is_saved_in_capitals(sup, typed, stored):
    row = create_system(actor=sup, code=typed, name="Name", scheme="Scheme")
    assert ExternalSystem.objects.get(pk=row.pk).code == stored


@pytest.mark.django_db
@pytest.mark.parametrize(
    "code", ["", "   ", "-A", "_A", "A B", "A.B", "A!", "A" * 21, "É-1", "A​1", "A\n1"]
)
def test_a_code_that_is_not_in_the_format_is_refused(sup, code):
    with pytest.raises(ValidationError) as exc:
        create_system(actor=sup, code=code, name="Name", scheme="Scheme")
    assert "code" in exc.value.message_dict
    assert not ExternalSystem.objects.exists()


@pytest.mark.django_db
def test_a_code_in_use_is_refused_whatever_its_case(sup, visits):
    with pytest.raises(ValidationError) as exc:
        create_system(actor=sup, code="rvc-visit", name="Another", scheme="Other")
    assert "code" in exc.value.message_dict
    assert ExternalSystem.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "scheme"),
    [("", "S"), ("  ", "S"), ("N", ""), ("N", "  "), ("N" * 121, "S"), ("N", "S" * 81)],
)
def test_a_system_needs_a_name_and_a_scheme_within_their_lengths(sup, name, scheme):
    with pytest.raises(ValidationError):
        create_system(actor=sup, code="OK-1", name=name, scheme=scheme)
    assert not ExternalSystem.objects.exists()


@pytest.mark.django_db
def test_a_system_is_saved_with_its_text_trimmed(sup):
    row = create_system(actor=sup, code="ok-1", name="  Name  ", scheme=" Scheme ", reason=" Why ")
    stored = ExternalSystem.objects.get(pk=row.pk)
    assert (stored.name, stored.scheme, stored.is_active, stored.revision) == (
        "Name",
        "Scheme",
        True,
        1,
    )
    assert events(stored)[0].reason == "Why"


@pytest.mark.django_db
def test_an_update_needs_a_reason(sup, visits):
    for reason in ("", "  ", None, 5):
        with pytest.raises(ValidationError) as exc:
            update_system(
                actor=sup, system_id=visits.pk, expected_revision=1, reason=reason, name="Other"
            )
        assert "reason" in exc.value.message_dict
    with pytest.raises(TypeError):
        update_system(actor=sup, system_id=visits.pk, expected_revision=1, name="Other")


@pytest.mark.django_db
def test_the_code_never_changes(sup, visits):
    for code in ("OTHER", "rvc-visit-2", ""):
        with pytest.raises(ValidationError) as exc:
            update_system(
                actor=sup,
                system_id=visits.pk,
                expected_revision=1,
                reason="x",
                name="Other",
                code=code,
            )
        assert services.CODE_FIXED in exc.value.message_dict["code"]
    visits.refresh_from_db()
    assert visits.code == "RVC-VISIT" and visits.name != "Other"
    # naming the same code beside a real change is harmless
    renamed = update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=1,
        reason="x",
        name="Other",
        code="rvc-visit",
    )
    assert renamed.code == "RVC-VISIT" and renamed.name == "Other"


@pytest.mark.django_db
def test_an_update_that_changes_nothing_is_refused(sup, visits):
    before = event_count()
    for changes in (
        {},
        {"name": visits.name},
        {"name": f"  {visits.name} ", "scheme": visits.scheme},
        {"is_active": True},
        {"code": visits.code},
    ):
        with pytest.raises(ValidationError) as exc:
            update_system(
                actor=sup, system_id=visits.pk, expected_revision=1, reason="x", **changes
            )
        assert services.NO_CHANGE in exc.value.messages
    visits.refresh_from_db()
    assert visits.revision == 1 and event_count() == before


@pytest.mark.django_db
def test_a_case_change_of_the_name_is_a_change(sup, visits):
    renamed = update_system(
        actor=sup,
        system_id=visits.pk,
        expected_revision=1,
        reason="x",
        name=visits.name.upper(),
    )
    assert renamed.name == visits.name.upper()


@pytest.mark.django_db
def test_a_stale_system_revision_or_a_missing_system_is_refused(sup, visits):
    update_system(actor=sup, system_id=visits.pk, expected_revision=1, reason="x", name="Other")
    for system_id, revision in ((visits.pk, 1), (visits.pk, 5), (987654, 1)):
        with pytest.raises(ValidationError) as exc:
            update_system(
                actor=sup,
                system_id=system_id,
                expected_revision=revision,
                reason="x",
                name="Third",
            )
        assert services.SYSTEM_CHANGED in exc.value.messages


@pytest.mark.django_db
def test_two_active_systems_cannot_share_a_name_and_scheme_whatever_the_case(sup, visits):
    with pytest.raises(ValidationError) as exc:
        create_system(
            actor=sup, code="DUP-1", name=visits.name.upper(), scheme=visits.scheme.lower()
        )
    assert "Another active system has this name and scheme." in text_of(exc)
    # another scheme of the same system is a different entry
    other = create_system(actor=sup, code="DUP-2", name=visits.name, scheme="Requisition number")
    with pytest.raises(ValidationError) as exc:
        update_system(
            actor=sup,
            system_id=other.pk,
            expected_revision=1,
            reason="x",
            scheme=visits.scheme.upper(),
        )
    assert "Another active system has this name and scheme." in text_of(exc)
    other.refresh_from_db()
    assert other.scheme == "Requisition number" and other.revision == 1


@pytest.mark.django_db
def test_a_retired_duplicate_is_allowed_but_not_reactivated_beside_an_active_one(sup, visits):
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Retired", is_active=False
    )
    twin = create_system(actor=sup, code="TWIN", name=visits.name, scheme=visits.scheme)
    assert twin.is_active
    with pytest.raises(ValidationError) as exc:
        update_system(
            actor=sup, system_id=visits.pk, expected_revision=2, reason="Back", is_active=True
        )
    assert "Another active system has this name and scheme." in text_of(exc)
    visits.refresh_from_db()
    assert not visits.is_active and visits.revision == 2
    # once the twin is retired too, it can come back
    update_system(
        actor=sup, system_id=twin.pk, expected_revision=1, reason="Retired", is_active=False
    )
    update_system(
        actor=sup, system_id=visits.pk, expected_revision=2, reason="Back", is_active=True
    )
    visits.refresh_from_db()
    assert visits.is_active and visits.revision == 3


@pytest.mark.django_db
def test_retiring_and_reactivating_flip_the_flag_with_a_reason(sup, visits):
    retired = update_system(
        actor=sup, system_id=visits.pk, expected_revision=1, reason="Closed", is_active=False
    )
    assert not retired.is_active and retired.revision == 2
    back = update_system(
        actor=sup, system_id=visits.pk, expected_revision=2, reason="Reopened", is_active=True
    )
    assert back.is_active and back.revision == 3
    assert [e.reason for e in events(visits)] == ["Closed", "Reopened"]


# --- What the history keeps ---------------------------------------------------------------------


@pytest.mark.django_db
def test_each_change_writes_exactly_one_event_with_before_after_and_reason(
    add, pair, visits, cs, kind
):
    record, _ = pair
    added = add(record, visits, "  V-1023 ")
    first = events(added)
    assert len(first) == 1 and first[0].action == "external_identifier.added"
    assert first[0].actor == cs and first[0].reason == "" and first[0].before == {}
    label = LABELS[kind](record)
    assert first[0].after == {
        "system": visits.pk,
        "system_code": "RVC-VISIT",
        "kind": kind,
        "record": record.pk,
        "record_label": label,
        "value": "V-1023",
        "ended_at": None,
        "ended_by": None,
        "demonstration": False,
    }
    fixed = correct(cs, added, "v-1023A", reason="Typed wrong")
    second = events(added)[1:]
    assert len(second) == 1 and second[0].action == "external_identifier.corrected"
    assert second[0].before["value"] == "V-1023" and second[0].after["value"] == "v-1023A"
    assert second[0].reason == "Typed wrong"
    done = end(cs, fixed, reason="Not used any more")
    third = events(added)[2:]
    assert len(third) == 1 and third[0].action == "external_identifier.ended"
    assert third[0].before["ended_at"] is None
    assert third[0].after["ended_by"] == cs.pk
    assert third[0].after["value"] == "v-1023A" and third[0].reason == "Not used any more"
    # full precision, as stored
    assert third[0].after["ended_at"] == fresh(done).ended_at.isoformat()
    assert len(events(added)) == 3


@pytest.mark.django_db
def test_a_refused_change_writes_no_event(add, accession, visits, cs, sup):
    added = add(accession, visits, "V-1")
    before = event_count()
    for call in (
        lambda: correct(cs, added, "V-1"),
        lambda: correct(cs, added, ""),
        lambda: correct(cs, added, "V-2", revision=9),
        lambda: add(accession, visits, "v-1"),
        lambda: add(accession, visits, "\x00"),
        lambda: create_system(actor=sup, code="!", name="N", scheme="S"),
        lambda: update_system(actor=sup, system_id=visits.pk, expected_revision=1, reason="x"),
    ):
        with pytest.raises(ValidationError):
            call()
    assert event_count() == before


@pytest.mark.django_db
def test_system_events_hold_the_state_before_and_after(sup, visits):
    created = create_system(actor=sup, code="n-1", name="Name", scheme="Scheme", reason="Needed")
    [made] = events(created)
    assert made.action == "externalsystem.created" and made.actor == sup
    assert made.before == {} and made.reason == "Needed"
    assert made.after == {"code": "N-1", "name": "Name", "scheme": "Scheme", "is_active": True}
    update_system(
        actor=sup,
        system_id=created.pk,
        expected_revision=1,
        reason="Reworded",
        name="Name 2",
        is_active=False,
    )
    changed = events(created)[1]
    assert changed.action == "externalsystem.updated" and changed.reason == "Reworded"
    assert changed.before == made.after
    assert changed.after == {
        "code": "N-1",
        "name": "Name 2",
        "scheme": "Scheme",
        "is_active": False,
    }
    assert len(events(created)) == 2


@pytest.mark.django_db
def test_the_payload_holds_the_value_as_written_and_no_persons_details(
    add, cs, receive, rex, serum, visits
):
    from .helpers import new_specimen

    accession = receive(
        animals=[rex], owner_name="Pat Q. Examplesurname", client_reference="CLIENT-REF-1"
    )
    specimen = new_specimen(accession, serum, cs)
    rows = []
    for record in (accession, rex, specimen):
        added = add(record, visits, "  Mixed-Case 77 ")
        fixed = correct(cs, added, "Mixed-Case 78")
        rows.append(end(cs, fixed))
    for row in rows:
        for event in events(row):
            payload = json.dumps([event.before, event.after, event.reason])
            for private in (
                "Pat Q. Examplesurname",
                "Examplesurname",
                cs.email,
                "cs@example",
                rex.name,
                "Example Clinic",
                "CLIENT-REF-1",
            ):
                assert private not in payload, (event.action, private)
    first = events(rows[0])[0]
    assert first.after["value"] == "Mixed-Case 77"  # as written, not the key
    assert "mixed-case77" not in json.dumps(first.after)


@pytest.mark.django_db
def test_the_text_of_an_identifier_never_shows_its_value(add, pair, visits, kind):
    record, _ = pair
    added = add(record, visits, "SECRET-VISIT-9")
    assert "SECRET-VISIT-9" not in str(added)
    assert "SECRET-VISIT-9" not in repr(str(added)).upper().replace("IDENTIFIER", "")
    assert str(added) == f"{kind.capitalize()} identifier"


# --- Isolation ----------------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_a_stricter_isolation_is_refused_by_every_service(
    add, cs, sup, accession, visits, isolation
):
    added = add(accession, visits, "V-1")
    with transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        for call in (
            lambda: add(accession, visits, "V-2"),
            lambda: correct(cs, added, "V-3"),
            lambda: end(cs, added),
            lambda: create_system(actor=sup, code="ISO-1", name="N", scheme="S"),
            lambda: update_system(
                actor=sup, system_id=visits.pk, expected_revision=1, reason="x", name="Other"
            ),
        ):
            with pytest.raises(ValidationError) as exc:
                call()
            assert services.ISOLATION in exc.value.messages
    assert ExternalIdentifier.objects.count() == 1 and fresh(added).revision == 1
    assert not ExternalSystem.objects.filter(code="ISO-1").exists()
    assert add(accession, visits, "V-2").value == "V-2"  # at READ COMMITTED it goes ahead


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_the_trigger_refuses_a_raw_write_at_a_stricter_isolation(
    add, cs, accession, visits, isolation
):
    added = add(accession, visits, "V-1")
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        insert_identifier(visits, cs, accession=accession, value="V-9")
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        run(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        run("UPDATE external_ids_externalidentifier SET value = 'V-5' WHERE id = %s", [added.pk])
    assert ExternalIdentifier.objects.count() == 1
    insert_identifier(visits, cs, accession=accession, value="V-9")  # READ COMMITTED: accepted


@pytest.mark.django_db
@pytest.mark.parametrize("record_id", [0, -1, 2**63, 10**30])
def test_an_id_no_bigint_holds_is_an_ordinary_refusal(add, accession, visits, cs, record_id):
    from external_ids.services import add_identifier, end_identifier

    with pytest.raises(ValidationError):
        add_identifier(
            actor=cs,
            kind="accession",
            record_id=record_id,
            system=visits.pk,
            value="V-1",
            system_shown=str(visits),
        )
    with pytest.raises(ValidationError):
        end_identifier(actor=cs, identifier_id=record_id, expected_revision=1, reason="Test")
