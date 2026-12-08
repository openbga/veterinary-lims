"""accessions.specimens: recording, deciding and correcting specimens, and the rejection reasons;
who may do each, the typed arguments, the claims a form carries, and what the history keeps."""

import datetime

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accessions.days import laboratory_date, laboratory_today
from accessions.services import cancel_accession
from accessions.specimen_models import Decision, RejectionReason, Specimen
from accessions.specimen_selectors import (
    accession_specimens,
    deviation_statements,
    rejected_specimens,
)
from accessions.specimen_selectors import (
    orderable_specimens as may_take_tests,
)
from accessions.specimens import (
    ALREADY_DECIDED,
    CANCELLED,
    NO_CHANGE,
    NOT_UNDECIDED,
    SPECIMEN_CHANGED,
    correct_specimen,
    create_rejection_reason,
    decide_specimen,
    update_rejection_reason,
)
from catalog.services import update_specimen_type
from core.models import AuditEvent

from .conftest import CORRECTORS, NOT_CORRECTORS, NOT_RECORDERS, RECORDERS

DEVIATION = {
    "decision": "deviation",
    "deviation": "Moderately haemolysed.",
    "client_consulted": True,
    "client_asked": True,
    "report_statement": "Potassium and LDH may read high.",
}


def reject(reason, note="Cup empty on arrival."):
    return {
        "decision": "rejected",
        "rejection_reason": reason.pk,
        "reason_shown": reason.label,
        "rejection_note": note,
    }


def correct(actor, specimen, **changes):
    changes.setdefault("reason", "Bench check")
    return correct_specimen(
        actor=actor, specimen_id=specimen.pk, expected_revision=specimen.revision, **changes
    )


def decide(actor, specimen, **values):
    return decide_specimen(
        actor=actor, specimen_id=specimen.pk, expected_revision=specimen.revision, **values
    )


def messages(exc):
    return exc.value.message_dict if hasattr(exc.value, "error_dict") else exc.value.messages


# --- Who may do what ----------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("role", RECORDERS)
def test_recorders_record_and_decide(make_user, add, role):
    actor = make_user(f"r-{role}", role)
    specimen = add(actor=actor)
    assert specimen.decision == Decision.PENDING
    assert decide(actor, specimen, decision="accepted").decision == Decision.ACCEPTED


@pytest.mark.django_db
@pytest.mark.parametrize("role", NOT_RECORDERS)
def test_other_roles_neither_record_nor_decide(make_user, add, role):
    actor = make_user(f"n-{role}", role)
    with pytest.raises(PermissionDenied):
        add(actor=actor)
    specimen = add()
    with pytest.raises(PermissionDenied):
        decide(actor, specimen, decision="accepted")
    assert Specimen.objects.get().decision == Decision.PENDING


@pytest.mark.django_db
@pytest.mark.parametrize("role", CORRECTORS)
def test_correctors_correct(make_user, add, role):
    actor = make_user(f"c-{role}", role)
    specimen = add(decision="accepted")
    assert correct(actor, specimen, containers=3).containers == 3


@pytest.mark.django_db
@pytest.mark.parametrize("role", NOT_CORRECTORS)
def test_other_roles_do_not_correct(make_user, add, role):
    actor = make_user(f"nc-{role}", role)
    specimen = add(decision="accepted")
    with pytest.raises(PermissionDenied):
        correct(actor, specimen, containers=3)


@pytest.mark.django_db
def test_staff_without_a_role_portal_and_inactive_accounts_are_refused(make_user, add, clinic):
    nobody = make_user("nobody")
    portal = make_user("portal", client=clinic)
    gone = make_user("gone", "supervisor", is_active=False)
    for actor in (nobody, portal, gone):
        with pytest.raises(PermissionDenied):
            add(actor=actor)
        with pytest.raises(PermissionDenied):
            create_rejection_reason(actor=actor, code="X", label="X")
    assert not Specimen.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["client_services", "technologist", "pathologist", "billing"])
def test_only_supervisors_keep_rejection_reasons(make_user, leaked, role):
    actor = make_user(f"k-{role}", role)
    with pytest.raises(PermissionDenied):
        create_rejection_reason(actor=actor, code="BROKEN", label="Container broken")
    with pytest.raises(PermissionDenied):
        update_rejection_reason(
            actor=actor, reason_id=leaked.pk, expected_revision=1, reason="x", is_active=False
        )


@pytest.mark.django_db
def test_a_role_taken_while_the_change_waits_is_read_on_the_held_account(add, make_user):
    actor = make_user("leaving", "client_services")
    actor.groups.clear()  # the caller's object still says client services
    with pytest.raises(PermissionDenied):
        add(actor=actor)


# --- Identifier ---------------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_identifier_is_the_accession_number_and_the_next_place(add, accession, leaked):
    first = add()
    second = add(**reject(leaked))
    third = add()
    assert [s.code for s in (first, second, third)] == [
        f"{accession.number}-{n}" for n in (1, 2, 3)
    ]


@pytest.mark.django_db(transaction=True)
def test_a_rolled_back_specimen_issues_nothing_and_a_kept_one_is_never_given_again(
    add, accession, leaked
):
    with pytest.raises(RuntimeError), transaction.atomic():
        add()
        raise RuntimeError("undo")
    first = add(**reject(leaked))
    assert first.code == f"{accession.number}-1"
    assert add().code == f"{accession.number}-2"
    assert not AuditEvent.objects.filter(object_id="0").exists()


@pytest.mark.django_db
def test_a_cancelled_accession_takes_no_specimen_and_keeps_its_own(cs, add, accession):
    specimen = add()
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="Twice")
    with pytest.raises(ValidationError) as exc:
        add()
    assert CANCELLED in exc.value.messages
    with pytest.raises(ValidationError, match="cancelled"):
        decide(cs, specimen, decision="accepted")
    with pytest.raises(ValidationError, match="cancelled"):
        correct(cs, specimen, containers=2)
    assert Specimen.objects.get().code == f"{accession.number}-1"
    assert list(may_take_tests()) == []


# --- Details ------------------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_animal_is_one_of_the_accessions(add, receive, rex):
    other = receive(animals=[rex]).subjects.get()
    with pytest.raises(ValidationError) as exc:
        add(subject=other.pk)
    assert "subject" in exc.value.message_dict


@pytest.mark.django_db
def test_a_collection_date_is_kept_only_where_it_differs(add, accession, rex):
    assert add(collected_on=accession.collected_on).collected_on is None
    day = accession.collected_on - datetime.timedelta(days=2)
    specimen = add(collected_on=day)
    assert specimen.collected_on == day
    assert specimen.collection_date == day


@pytest.mark.django_db
def test_a_collection_date_is_not_after_receipt_nor_before_birth(add, receive, rex):
    received = receive(animals=[rex], collected_on=laboratory_today() - datetime.timedelta(days=5))
    subject = received.subjects.get()
    later = laboratory_date(received.received_at) + datetime.timedelta(days=1)
    for day, words in (
        (later, "has not come|cannot follow"),
        (datetime.date(2019, 12, 31), "born on 2020-01-01"),
    ):
        with pytest.raises(ValidationError, match=words):
            add(accession_id=received.pk, subject=subject.pk, collected_on=day)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("containers", 0),
        ("containers", 100),
        ("containers", "2"),
        ("containers", True),
        ("coolant_state", "frozen"),
        ("container_problems", "leaked"),
        ("container_problems", ["cracked"]),
        ("collected_on", "2026-01-01"),
        ("collected_on", datetime.datetime(2026, 1, 1)),
        ("subject", "1"),
        ("specimen_type", 1.0),
        ("decision", "maybe"),
        ("client_consulted", "yes"),
        ("deviation", 5),
    ],
)
def test_arguments_are_typed(add, name, value):
    with pytest.raises(ValidationError) as exc:
        add(**{name: value, "type_shown": "Serum"})
    assert name in exc.value.message_dict
    assert not Specimen.objects.exists()


@pytest.mark.django_db
def test_container_problems_are_read_once_each_once_in_list_order(add):
    specimen = add(container_problems=iter(["wrong_tube", "broken", "broken"]))
    assert specimen.container_problems == ["broken", "wrong_tube"]


# --- Decisions ----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_deviation_records_its_text_the_consultation_and_the_statement(add, tech):
    specimen = add(actor=tech, **DEVIATION)
    assert specimen.decided_by == tech and specimen.decided_at is not None
    assert specimen.is_testable
    for missing in ("deviation", "report_statement"):
        with pytest.raises(ValidationError) as exc:
            add(**{**DEVIATION, missing: "  "})
        assert exc.value.message_dict[missing]
    with pytest.raises(ValidationError) as exc:
        add(**{**DEVIATION, "client_consulted": False, "client_asked": True})
    assert "client_asked" in exc.value.message_dict


@pytest.mark.django_db
def test_a_rejection_needs_a_reason_and_a_note(add, leaked):
    with pytest.raises(ValidationError) as exc:
        add(decision="rejected", rejection_note="Empty.")
    assert "rejection_reason" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        add(**reject(leaked, note=""))
    assert "rejection_note" in exc.value.message_dict


@pytest.mark.django_db
def test_fields_of_another_decision_are_refused(add, leaked):
    with pytest.raises(ValidationError) as exc:
        add(decision="accepted", deviation="Something")
    assert "deviation" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        add(**{**DEVIATION, "rejection_note": "x"})
    assert "rejection_note" in exc.value.message_dict


@pytest.mark.django_db
def test_deciding_is_once_and_a_decided_specimen_is_not_undecided(add, cs, tech):
    specimen = add()
    decided = decide(tech, specimen, decision="accepted")
    with pytest.raises(ValidationError) as exc:
        decide(tech, decided, decision="accepted")
    assert ALREADY_DECIDED in exc.value.messages
    with pytest.raises(ValidationError) as exc:
        correct(cs, decided, decision="pending")
    assert NOT_UNDECIDED in exc.value.message_dict["decision"]
    with pytest.raises(ValidationError):
        decide(tech, add(), decision="pending")


@pytest.mark.django_db
def test_a_stale_revision_saves_nothing(add, cs, tech):
    specimen = add()
    stale = Specimen.objects.get(pk=specimen.pk)
    decide(tech, specimen, decision="accepted")
    for attempt in (
        lambda: decide(tech, stale, decision="accepted"),
        lambda: correct(cs, stale, containers=4),
    ):
        with pytest.raises(ValidationError) as exc:
            attempt()
        assert SPECIMEN_CHANGED in exc.value.messages
    assert Specimen.objects.get().containers == 1


@pytest.mark.django_db
def test_testable_rejected_and_deviation_selectors(add, accession, leaked):
    accepted = add(decision="accepted")
    deviation = add(**DEVIATION)
    rejected = add(**reject(leaked))
    pending = add()
    assert list(accession_specimens(accession)) == [accepted, deviation, rejected, pending]
    assert list(may_take_tests(accession)) == [accepted, deviation]
    assert list(rejected_specimens(accession)) == [rejected]
    assert rejected_specimens(accession)[0].rejection_reason == leaked
    assert deviation_statements(accession) == [(deviation.code, DEVIATION["report_statement"])]


# --- Claims of what the form showed -------------------------------------------------------------


@pytest.mark.django_db
def test_a_type_renamed_or_retired_while_the_form_was_open_saves_nothing(add, sup, serum, edta):
    with pytest.raises(ValidationError, match="now called"):
        add(specimen_type=edta.pk, type_shown="Whole blood")
    update_specimen_type(
        actor=sup, specimen_type_id=edta.pk, expected_revision=1, reason="Gone", is_active=False
    )
    with pytest.raises(ValidationError) as exc:
        add(specimen_type=edta.pk)
    assert "specimen_type" in exc.value.message_dict
    with pytest.raises(ValidationError):
        add(specimen_type=serum.pk, type_shown=None)
    assert not Specimen.objects.exists()


@pytest.mark.django_db
def test_a_type_the_specimen_holds_stays_when_retired(add, cs, sup, serum):
    specimen = add(decision="accepted")
    update_specimen_type(
        actor=sup, specimen_type_id=serum.pk, expected_revision=1, reason="Gone", is_active=False
    )
    corrected = correct(cs, specimen, specimen_type=serum.pk, containers=2)
    assert corrected.specimen_type == serum


@pytest.mark.django_db
def test_a_reason_reworded_or_retired_while_the_form_was_open_saves_nothing(add, sup, leaked):
    with pytest.raises(ValidationError, match="now reads"):
        add(**{**reject(leaked), "reason_shown": "Leaked"})
    with pytest.raises(ValidationError):
        add(**{**reject(leaked), "reason_shown": None})
    update_rejection_reason(
        actor=sup, reason_id=leaked.pk, expected_revision=1, reason="Unused", is_active=False
    )
    with pytest.raises(ValidationError) as exc:
        add(**reject(leaked))
    assert "rejection_reason" in exc.value.message_dict
    assert not Specimen.objects.exists()


# --- Corrections and history --------------------------------------------------------------------


@pytest.mark.django_db
def test_a_correction_needs_a_reason_and_a_change(add, cs):
    specimen = add(decision="accepted")
    with pytest.raises(ValidationError) as exc:
        correct(cs, specimen, containers=2, reason="  ")
    assert "reason" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        correct(cs, specimen, containers=1, coolant_state="cold")
    assert NO_CHANGE in exc.value.messages


@pytest.mark.django_db
def test_a_correction_keeps_the_first_values_and_the_reason(add, cs, tech, leaked):
    specimen = add(actor=tech, **DEVIATION)
    corrected = correct(cs, specimen, reason="Rechecked: clotted, not haemolysed", **reject(leaked))
    assert corrected.decision == Decision.REJECTED
    assert corrected.deviation == "" and corrected.report_statement == ""
    assert corrected.decided_by == cs
    event = AuditEvent.objects.get(action="specimen.corrected")
    assert event.reason == "Rechecked: clotted, not haemolysed"
    assert event.before["decision"] == "deviation"
    assert event.before["deviation"] == DEVIATION["deviation"]
    assert event.before["report_statement"] == DEVIATION["report_statement"]
    assert event.before["decided_by"] == tech.pk
    assert event.after["rejection_reason_label"] == leaked.label
    assert event.after["decided_at"] == corrected.decided_at.isoformat()


@pytest.mark.django_db
def test_a_correction_moves_the_animal_within_the_accession(receive, add, cs, rex, cow, farm):
    accession = receive(animals=[rex, cow], owner=farm)
    first, second = accession.subjects.order_by("sequence")
    specimen = add(accession_id=accession.pk, subject=first.pk, decision="accepted")
    assert correct(cs, specimen, subject=second.pk).subject == second


@pytest.mark.django_db
def test_the_history_keeps_narrative_as_written_and_no_person_details(add, tech, leaked):
    specimen = add(actor=tech, **DEVIATION)
    event = AuditEvent.objects.get(action="specimen.added")
    assert event.object_type == "accessions.specimen"
    assert event.object_id == str(specimen.pk)
    assert event.after["deviation"] == DEVIATION["deviation"]
    assert event.after["code"] == specimen.code
    assert event.after["accession"] == specimen.accession.number
    text = str(event.after)
    assert "@example.invalid" not in text
    assert "Synthetic" not in text  # the veterinarian's name is not in the specimen's history


# --- Rejection reasons --------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_reason_keeps_its_code_and_records_each_change(sup, leaked):
    added = create_rejection_reason(actor=sup, code=" broken ", label=" Container broken ")
    assert (added.code, added.label) == ("BROKEN", "Container broken")
    with pytest.raises(ValidationError) as exc:
        create_rejection_reason(actor=sup, code="BROKEN", label="Another")
    assert exc.value.messages
    with pytest.raises(ValidationError) as exc:
        create_rejection_reason(actor=sup, code="CRACKED", label="container BROKEN")
    with pytest.raises(ValidationError) as exc:
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=1, reason="x", code="OTHER"
        )
    assert "code" in exc.value.message_dict
    with pytest.raises(ValidationError) as exc:
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=1, reason="x", label=leaked.label
        )
    assert NO_CHANGE in exc.value.messages
    changed = update_rejection_reason(
        actor=sup, reason_id=leaked.pk, expected_revision=1, reason="Clearer", label="Leaked"
    )
    assert changed.revision == 2
    with pytest.raises(ValidationError):
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=1, reason="x", is_active=False
        )
    event = AuditEvent.objects.get(action="rejectionreason.updated")
    assert (event.before["label"], event.after["label"]) == (
        "Container leaked in transit",
        "Leaked",
    )
    with pytest.raises(ValidationError):
        update_rejection_reason(
            actor=sup, reason_id=leaked.pk, expected_revision=2, reason="x", is_active="no"
        )
    assert RejectionReason.objects.get(pk=leaked.pk).is_active
