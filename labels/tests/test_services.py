"""labels.services and labels.selectors: who may print and who may set the label size, the typed
arguments, the claim a print page carries, what is refused and recorded, the audit entries and the
counts of prints."""

import json
from decimal import Decimal

import pytest
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction

from accessions.models import Accession
from accessions.services import cancel_accession
from accessions.specimen_models import Decision
from accessions.specimen_selectors import accession_specimens
from accessions.specimens import correct_specimen, decide_specimen
from accounts.models import User
from core.models import AuditEvent
from labels import layout, selectors
from labels.models import MAX_LABELS, LabelPrint, LabelSettings, PrintedSpecimen
from labels.services import (
    CANCELLED,
    CLAIM_SALT,
    COPIES,
    ISOLATION,
    LANDSCAPE,
    NO_ACCESSION,
    NO_CHANGE,
    NONE_CHOSEN,
    NOT_ON_ACCESSION,
    SHOWN_MISSING,
    SIZE_NUMBER,
    SIZE_PLACES,
    SIZE_RANGE,
    SIZE_REVISION,
    TOO_MANY,
    label_settings,
    print_claim,
    print_labels,
    update_label_size,
)

from .conftest import NOT_PRINTERS, NOT_SIZE_KEEPERS, PRINTERS, SIZE_KEEPERS

pytestmark = pytest.mark.django_db

DEVIATION = {
    "decision": "deviation",
    "deviation": "Moderately haemolysed.",
    "client_consulted": True,
    "client_asked": True,
    "report_statement": "Potassium and LDH may read high.",
}


def messages(exc):
    return exc.value.message_dict if hasattr(exc.value, "error_dict") else exc.value.messages


def nothing_recorded():
    assert not LabelPrint.objects.exists()
    assert not PrintedSpecimen.objects.exists()
    assert not AuditEvent.objects.filter(action__startswith="labels.").exists()


def printing(actor, accession, specimens, *, copies=1, shown=None):
    """print_labels with everything given, the claim defaulting to the accession as it stands."""
    if shown is None:
        shown = print_claim(accession, list(accession_specimens(accession)), label_settings())
    return print_labels(
        actor=actor,
        accession_id=accession.pk,
        specimens=specimens,
        copies=copies,
        shown=shown,
    )


def assert_default_size():
    """The label size row as labels.0001 made it, and no save in the history."""
    row = LabelSettings.objects.get()
    assert (row.width_mm, row.height_mm, row.revision) == (Decimal("50.8"), Decimal("25.4"), 1)
    assert not AuditEvent.objects.filter(action="labels.size_set").exists()


def save_size(actor, *, revision=1, width="57", height="25.4", reason="New stock"):
    return update_label_size(
        actor=actor,
        expected_revision=revision,
        width_mm=width,
        height_mm=height,
        reason=reason,
    )


def set_isolation(level):
    with connection.cursor() as cursor:
        cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")


# --- Printing: what is recorded -----------------------------------------------------------------


def test_a_print_records_the_print_and_its_specimens_in_their_places_whatever_the_order_given(
    add, accession, cs, tech
):
    first, second, third = add(), add(), add()
    label_print, document = printing(
        tech, accession, [third.pk, first.pk, second.pk, third.pk, first.pk], copies=3
    )
    assert document.startswith(b"%PDF")
    stored = LabelPrint.objects.get()
    assert stored.pk == label_print.pk
    assert (stored.accession_id, stored.printed_by_id, stored.copies) == (accession.pk, tech.pk, 3)
    assert (stored.width_mm, stored.height_mm) == (Decimal("50.8"), Decimal("25.4"))
    assert stored.printed_at is not None
    items = list(PrintedSpecimen.objects.order_by("position"))
    assert [(item.position, item.specimen_id, item.code) for item in items] == [
        (1, first.pk, first.code),
        (2, second.pk, second.code),
        (3, third.pk, third.code),
    ]  # each given once, in the specimens' places


def test_specimen_records_and_ids_may_be_mixed(add, accession, cs):
    first, second = add(), add()
    printing(cs, accession, [second, first.pk])
    assert [item.code for item in PrintedSpecimen.objects.order_by("position")] == [
        first.code,
        second.code,
    ]


def test_a_print_audits_what_was_printed_and_nothing_of_a_person(add, accession, cs, clinic, rex):
    first, second = add(), add()
    label_print, _document = printing(cs, accession, [second.pk, first.pk], copies=2)
    event = AuditEvent.objects.get(action="labels.printed")
    stored = LabelPrint.objects.get()
    assert event.actor == cs
    assert event.object_type == "labels.labelprint"
    assert event.object_id == str(label_print.pk)
    assert event.before == {} and event.reason == ""
    assert event.after == {
        "accession": accession.number,
        "specimens": [first.code, second.code],
        "copies": 2,
        "labels": 4,
        "width_mm": "50.8",
        "height_mm": "25.4",
        "printed_at": stored.printed_at.isoformat(),
    }
    # Full precision: the same instant as the row, not the frame's millisecond serializer.
    assert event.after["printed_at"] == label_print.printed_at.isoformat()
    text = json.dumps(event.after)
    for private in (rex.name, clinic.name, clinic.account_number, rex.number):
        assert private not in text


def test_the_audit_names_the_size_the_print_was_made_at(add, accession, cs, sup):
    specimen = add()
    save_size(sup, width="60", height="30")
    label_print, _ = printing(cs, accession, [specimen.pk])
    event = AuditEvent.objects.get(action="labels.printed")
    assert (event.after["width_mm"], event.after["height_mm"]) == ("60.0", "30.0")
    assert (label_print.width_mm, label_print.height_mm) == (Decimal("60.0"), Decimal("30.0"))


def test_a_print_of_the_most_labels_allowed_goes_ahead(add, accession, cs):
    specimens = [add() for _ in range(MAX_LABELS // 10)]
    label_print, document = printing(cs, accession, specimens, copies=10)
    assert document.startswith(b"%PDF")
    assert AuditEvent.objects.get(action="labels.printed").after["labels"] == MAX_LABELS
    assert label_print.items.count() == len(specimens)


# Ruled (L07): the service takes a list, tuple or set; a generator chooses nothing.
def test_a_generator_of_specimens_is_refused_as_no_choice(add, accession, cs):
    first, second = add(), add()
    shown = print_claim(accession, list(accession_specimens(accession)), label_settings())
    chosen = (specimen.pk for specimen in (second, first))
    with pytest.raises(ValidationError) as refused:
        printing(cs, accession, chosen, shown=shown)
    assert refused.value.message_dict == {"specimens": [NONE_CHOSEN]}
    assert not PrintedSpecimen.objects.exists()


def test_a_tuple_of_specimens_is_printed(add, accession, cs):
    first, second = add(), add()
    shown = print_claim(accession, list(accession_specimens(accession)), label_settings())
    issued, _ = printing(cs, accession, (second.pk, first.pk), shown=shown)
    assert sorted(issued.items.values_list("code", flat=True)) == [first.code, second.code]


# --- Printing: who may -------------------------------------------------------------------------


@pytest.mark.parametrize("role", PRINTERS)
def test_printers_print(make_user, add, accession, role):
    actor = make_user(f"p-{role}", role)
    specimen = add()
    label_print, document = printing(actor, accession, [specimen.pk])
    assert document.startswith(b"%PDF")
    assert label_print.printed_by == actor


@pytest.mark.parametrize("role", NOT_PRINTERS)
def test_other_roles_do_not_print(make_user, add, accession, role):
    actor = make_user(f"n-{role}", role)
    specimen = add()
    with pytest.raises(PermissionDenied):
        printing(actor, accession, [specimen.pk])
    nothing_recorded()


def test_staff_without_a_role_portal_and_inactive_accounts_do_not_print(
    make_user, add, accession, clinic
):
    specimen = add()
    for actor in (
        make_user("nobody"),
        make_user("portal", client=clinic),
        make_user("gone", "supervisor", is_active=False),
    ):
        with pytest.raises(PermissionDenied):
            printing(actor, accession, [specimen.pk])
    nothing_recorded()


def test_the_role_is_asked_before_the_arguments(make_user, accession):
    actor = make_user("n-billing", "billing")
    with pytest.raises(PermissionDenied):
        print_labels(actor=actor, accession_id="x", specimens=None, copies="x", shown=None)
    nothing_recorded()


def test_the_role_is_checked_on_the_held_reading(make_user, add, accession):
    specimen = add()
    shown = print_claim(accession, list(accession_specimens(accession)), label_settings())
    deactivated = make_user("deactivated", "technologist")
    unroled = make_user("unroled", "technologist")
    loaded = [User.objects.get(pk=deactivated.pk), User.objects.get(pk=unroled.pk)]
    User.objects.filter(pk=deactivated.pk).update(is_active=False)
    unroled.groups.clear()
    assert loaded[0].is_active  # the caller's objects still say it is allowed
    for actor in loaded:
        with pytest.raises(PermissionDenied):
            printing(actor, accession, [specimen.pk], shown=shown)
    nothing_recorded()


# --- Printing: typed arguments -----------------------------------------------------------------


@pytest.mark.parametrize("copies", [True, False, "2", 2.0, Decimal(2), None, 0, 11, -1])
def test_copies_are_a_real_whole_number_from_one_to_ten(add, accession, cs, copies):
    specimen = add()
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [specimen.pk], copies=copies)
    assert "copies" in messages(exc)
    nothing_recorded()


def test_the_copies_limits_are_inclusive_and_say_so(add, accession, cs):
    specimen = add()
    for copies in (1, 10):
        assert printing(cs, accession, [specimen.pk], copies=copies)[0].copies == copies
    for copies in (0, 11):
        with pytest.raises(ValidationError) as exc:
            printing(cs, accession, [specimen.pk], copies=copies)
        assert messages(exc) == {"copies": [COPIES]}
    assert LabelPrint.objects.count() == 2


@pytest.mark.parametrize(
    "chosen",
    [
        "abc",
        b"abc",
        None,
        [],
        (),
        [True],
        ["1"],
        [1.0],
        [Decimal(1)],
        [None],
        [object()],
        "accession",
    ],
)
def test_specimens_are_ids_or_specimens(add, accession, cs, chosen):
    add()
    if chosen == "accession":
        chosen = [accession]  # an Accession instance is not a specimen
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, chosen)
    assert "specimens" in messages(exc)
    nothing_recorded()


def test_an_empty_choice_says_to_choose_one(accession, cs):
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [])
    assert messages(exc) == {"specimens": [NONE_CHOSEN]}


def test_a_good_id_beside_a_bad_one_prints_nothing(add, accession, cs):
    specimen = add()
    with pytest.raises(ValidationError):
        printing(cs, accession, [specimen.pk, True])
    nothing_recorded()


@pytest.mark.parametrize("kind", ["str", "bool", "float", "none", "specimen"])
def test_the_accession_is_an_id_or_an_accession(add, accession, cs, kind):
    specimen = add()
    shown = print_claim(accession, [specimen], label_settings())
    given = {
        "str": str(accession.pk),
        "bool": True,
        "float": float(accession.pk),
        "none": None,
        "specimen": specimen,
    }[kind]
    with pytest.raises(ValidationError) as exc:
        print_labels(actor=cs, accession_id=given, specimens=[specimen.pk], copies=1, shown=shown)
    assert "accession" in messages(exc)
    nothing_recorded()


def test_an_accession_instance_stands_for_its_id(add, accession, cs):
    specimen = add()
    shown = print_claim(accession, [specimen], label_settings())
    print_labels(actor=cs, accession_id=accession, specimens=[specimen], copies=1, shown=shown)
    assert LabelPrint.objects.get().accession_id == accession.pk


def test_more_than_the_most_labels_is_refused_before_anything_is_read(add, accession, cs):
    specimens = [add() for _ in range(MAX_LABELS // 10 + 1)]
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, specimens, copies=10)
    assert exc.value.messages == [TOO_MANY]
    nothing_recorded()


# --- The claim a print page carries ------------------------------------------------------------


def test_a_claim_is_required_and_must_be_the_one_signed_for_the_accession(
    add, accession, cs, receive, rex
):
    specimen = add()
    other = receive(animals=[rex])
    other_specimen = add(accession_id=other.pk, subject=other.subjects.get().pk)
    real = print_claim(accession, [specimen], label_settings())
    head, signature = real.rsplit(":", 1)
    flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
    payload = signing.loads(real, salt=CLAIM_SALT)
    wrong_shapes = [
        {**payload, "size": True},
        {**payload, "size": "0"},
        {**payload, "specimens": [specimen.pk]},
        {k: v for k, v in payload.items() if k != "specimens"},
        {k: v for k, v in payload.items() if k != "size"},
        {k: v for k, v in payload.items() if k != "accession"},
        [payload],
        "text",
    ]
    bad = [
        None,
        "",
        " ",
        "garbage",
        "a:b:c",
        f"{head}:{flipped}",
        f"x{real}",
        real[:-3],
        real.upper(),
        b"bytes",
        real.encode(),
        123,
        ["x"],
        {"x": 1},
        print_claim(other, [other_specimen], label_settings()),  # signed for another accession
        signing.dumps(payload, salt="another.salt"),  # signed, but not for this purpose
        signing.dumps(payload),  # signed with no salt
        *(signing.dumps(shape, salt=CLAIM_SALT) for shape in wrong_shapes),
    ]
    for shown in bad:
        with pytest.raises(ValidationError) as exc:
            print_labels(
                actor=cs,
                accession_id=accession.pk,
                specimens=[specimen.pk],
                copies=1,
                shown=shown,
            )
        assert exc.value.messages == [SHOWN_MISSING], shown
    nothing_recorded()
    assert printing(cs, accession, [specimen.pk], shown=real)[0].pk


def test_a_tampered_payload_is_refused(add, accession, cs):
    specimen = add()
    real = print_claim(accession, [specimen], label_settings())
    payload, stamp, signature = real.rsplit(":", 2)
    changed = ("B" if payload[0] != "B" else "C") + payload[1:]
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [specimen.pk], shown=f"{changed}:{stamp}:{signature}")
    assert exc.value.messages == [SHOWN_MISSING]
    nothing_recorded()


def test_the_size_changing_after_the_claim_refuses_the_print_with_the_size(add, accession, cs, sup):
    specimen = add()
    shown = print_claim(accession, [specimen], label_settings())
    save_size(sup, width="60", height="30")
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [specimen.pk], shown=shown)
    assert "60 × 30 mm" in exc.value.messages[0]
    assert "size changed" in exc.value.messages[0]
    assert not LabelPrint.objects.exists()
    assert not AuditEvent.objects.filter(action="labels.printed").exists()
    assert printing(cs, accession, [specimen.pk])[0].width_mm == Decimal("60.0")  # a fresh claim


def test_a_specimen_decided_after_the_claim_refuses_the_print_naming_it(add, accession, cs, tech):
    decided, untouched = add(), add()
    shown = print_claim(accession, list(accession_specimens(accession)), label_settings())
    decide_specimen(
        actor=tech,
        specimen_id=decided.pk,
        expected_revision=decided.revision,
        decision="accepted",
    )
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [decided.pk, untouched.pk], shown=shown)
    assert decided.code in exc.value.messages[0]
    assert untouched.code not in exc.value.messages[0]
    nothing_recorded()
    # Printing only the specimen that did not change goes ahead on the same claim.
    assert printing(cs, accession, [untouched.pk], shown=shown)[0].pk
    # A fresh claim prints the decided one.
    assert printing(cs, accession, [decided.pk])[0].pk


def test_a_specimen_corrected_after_the_claim_refuses_the_print_naming_it(add, accession, cs):
    specimen = add(decision="accepted")
    shown = print_claim(accession, [specimen], label_settings())
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Recount",
        containers=3,
    )
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [specimen.pk], shown=shown)
    assert specimen.code in exc.value.messages[0]
    nothing_recorded()
    assert printing(cs, accession, [specimen.pk])[0].pk


def test_a_specimen_the_claim_did_not_show_is_refused_naming_it(add, accession, cs):
    first = add()
    shown = print_claim(accession, [first], label_settings())
    second = add()  # recorded after the page was drawn
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [first.pk, second.pk], shown=shown)
    assert second.code in exc.value.messages[0]
    nothing_recorded()


# --- Printing: policy ---------------------------------------------------------------------------


def test_a_rejected_specimen_takes_no_label_and_names_itself(add, accession, cs, leaked):
    fine = add(decision="accepted")
    rejected = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty")
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [fine.pk, rejected.pk])
    assert rejected.code in messages(exc)["specimens"][0]
    assert fine.code not in messages(exc)["specimens"][0]
    nothing_recorded()
    assert printing(cs, accession, [fine.pk])[0].pk  # the others are not held up


def test_every_rejected_specimen_is_named(add, accession, cs, leaked):
    first = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty")
    second = add(decision="rejected", rejection_reason=leaked, rejection_note="Empty")
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [first.pk, second.pk])
    text = messages(exc)["specimens"][0]
    assert first.code in text and second.code in text


@pytest.mark.parametrize("decision", ["pending", "accepted", "deviation"])
def test_a_specimen_not_rejected_takes_a_label(add, accession, cs, decision):
    values = {"pending": {}, "accepted": {"decision": "accepted"}, "deviation": DEVIATION}
    specimen = add(**values[decision])
    assert specimen.decision == (Decision.PENDING if decision == "pending" else decision)
    assert printing(cs, accession, [specimen.pk])[0].items.get().specimen_id == specimen.pk


@pytest.mark.parametrize("decision", ["pending", "accepted", "deviation"])
def test_any_specimen_of_a_cancelled_accession_takes_no_label(add, accession, cs, decision):
    values = {"pending": {}, "accepted": {"decision": "accepted"}, "deviation": DEVIATION}
    specimens = [add(**values[decision]), add()]
    cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=1, reason="Entered twice"
    )
    for chosen in ([specimens[0].pk], [s.pk for s in specimens]):
        with pytest.raises(ValidationError) as exc:
            printing(cs, accession, chosen)
        assert exc.value.messages == [CANCELLED]
    nothing_recorded()


def test_a_specimen_of_another_accession_is_refused(add, accession, cs, receive, rex):
    mine = add()
    other = receive(animals=[rex])
    theirs = add(accession_id=other.pk, subject=other.subjects.get().pk)
    for chosen in ([theirs.pk], [mine.pk, theirs.pk]):
        with pytest.raises(ValidationError) as exc:
            printing(cs, accession, chosen)
        assert messages(exc) == {"specimens": [NOT_ON_ACCESSION]}
    nothing_recorded()


def test_a_specimen_that_does_not_exist_is_refused(add, accession, cs):
    mine = add()
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [mine.pk, mine.pk + 10**6])
    assert messages(exc) == {"specimens": [NOT_ON_ACCESSION]}
    nothing_recorded()


def test_an_accession_that_does_not_exist_is_refused(add, accession, cs):
    specimen = add()
    unknown = Accession(pk=accession.pk + 10**6)
    shown = print_claim(unknown, [specimen], label_settings())
    with pytest.raises(ValidationError) as exc:
        print_labels(
            actor=cs, accession_id=unknown.pk, specimens=[specimen.pk], copies=1, shown=shown
        )
    assert exc.value.messages == [NO_ACCESSION]
    nothing_recorded()


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_a_stricter_isolation_is_refused_by_the_services(add, accession, cs, sup, isolation):
    specimen = add()
    shown = print_claim(accession, [specimen], label_settings())
    with transaction.atomic():
        set_isolation(isolation)
        with pytest.raises(ValidationError) as exc:
            printing(cs, accession, [specimen.pk], shown=shown)
        assert ISOLATION in exc.value.messages
    with transaction.atomic():
        set_isolation(isolation)
        with pytest.raises(ValidationError) as exc:
            save_size(sup)
        assert ISOLATION in exc.value.messages
    nothing_recorded()
    assert_default_size()
    assert printing(cs, accession, [specimen.pk], shown=shown)[0].pk  # at READ COMMITTED


def test_a_label_that_does_not_fit_is_refused_and_nothing_is_recorded(
    add, accession, cs, monkeypatch
):
    specimen = add()
    shown = print_claim(accession, [specimen], label_settings())
    monkeypatch.setattr(layout, "BAR_MODULE", (5.0, 6.0))
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [specimen.pk], shown=shown)
    assert "too small" in exc.value.messages[0]
    assert layout.LARGER in exc.value.messages[0]
    nothing_recorded()


def test_a_stock_too_small_written_without_the_service_is_refused_at_print(add, accession, cs):
    specimen = add()
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE labels_labelsettings SET width_mm = 30, height_mm = 15, revision = 2"
        )
    with pytest.raises(ValidationError) as exc:
        printing(cs, accession, [specimen.pk])
    assert layout.LARGER in exc.value.messages[0]
    nothing_recorded()


# --- The label size: who may -------------------------------------------------------------------


@pytest.mark.parametrize("role", SIZE_KEEPERS)
def test_supervisors_and_admins_set_the_label_size(make_user, role):
    row = save_size(make_user(f"k-{role}", role))
    assert (row.width_mm, row.height_mm, row.revision) == (Decimal("57.0"), Decimal("25.4"), 2)
    assert LabelSettings.objects.get().revision == 2


@pytest.mark.parametrize("role", NOT_SIZE_KEEPERS)
def test_other_roles_do_not_set_the_label_size(make_user, role):
    actor = make_user(f"n-{role}", role)
    with pytest.raises(PermissionDenied):
        save_size(actor)
    nothing_recorded()
    assert_default_size()


def test_no_role_portal_and_inactive_accounts_do_not_set_the_label_size(make_user, clinic):
    for actor in (
        make_user("nobody"),
        make_user("portal", client=clinic),
        make_user("gone", "supervisor", is_active=False),
    ):
        with pytest.raises(PermissionDenied):
            save_size(actor)
    nothing_recorded()
    assert_default_size()


def test_the_role_is_asked_before_the_arguments_of_a_size(make_user):
    actor = make_user("tech", "technologist")
    with pytest.raises(PermissionDenied):
        update_label_size(
            actor=actor, expected_revision="x", width_mm="x", height_mm=None, reason=None
        )


def test_the_size_role_is_checked_on_the_held_reading(make_user):
    actor = make_user("keeper", "supervisor")
    loaded = User.objects.get(pk=actor.pk)
    User.objects.filter(pk=actor.pk).update(is_active=False)
    with pytest.raises(PermissionDenied):
        save_size(loaded)
    nothing_recorded()
    assert_default_size()


# --- The label size: arguments and rules ---------------------------------------------------------


@pytest.mark.parametrize("reason", ["", "   ", "\n", None, 5, b"reason", ["x"]])
def test_a_reason_is_required_text(sup, reason):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, reason=reason)
    assert "reason" in messages(exc)
    assert_default_size()
    nothing_recorded()


@pytest.mark.parametrize("revision", [True, "0", 0.0, Decimal(0), None])
def test_the_expected_revision_is_a_real_whole_number(sup, revision):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, revision=revision)
    assert "expected_revision" in messages(exc)
    assert_default_size()


def test_the_expected_revision_is_the_stored_one_and_a_stale_one_is_refused(sup):
    assert save_size(sup, revision=1, width="57").revision == 2  # the default is 1 (labels.0001)
    for stale in (0, 1, 3):
        with pytest.raises(ValidationError) as exc:
            save_size(sup, revision=stale, width="58")
        assert exc.value.messages == [SIZE_REVISION]
    with pytest.raises(ValidationError):
        save_size(sup, revision=-1, width="58")
    assert save_size(sup, revision=2, width="58").revision == 3
    assert save_size(sup, revision=3, width="59").revision == 4
    with pytest.raises(ValidationError) as exc:
        save_size(sup, revision=2, width="60")
    assert exc.value.messages == [SIZE_REVISION]
    assert LabelSettings.objects.get().width_mm == Decimal("59.0")
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 3


def test_the_second_of_two_first_saves_is_refused_as_stale(make_user):
    first, second = make_user("one", "supervisor"), make_user("two", "admin")
    save_size(first, revision=1, width="57")
    with pytest.raises(ValidationError) as exc:
        save_size(second, revision=1, width="60")  # it was shown the default
    assert exc.value.messages == [SIZE_REVISION]
    assert LabelSettings.objects.get().width_mm == Decimal("57.0")
    assert LabelSettings.objects.count() == 1


@pytest.mark.parametrize(
    ("width", "height"),
    [
        ("50.8", "25.4"),
        (Decimal("50.8"), Decimal("25.4")),
        (Decimal("50.80"), Decimal("25.40")),
        (Decimal("5.08E+1"), Decimal("254E-1")),
        (" 50.8 ", " 25.4 "),
        ("50.80", "25.40"),
    ],
)
def test_the_default_saved_as_it_is_changes_nothing(sup, width, height):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, width=width, height=height)
    assert exc.value.messages == [NO_CHANGE]
    assert_default_size()
    nothing_recorded()


def test_a_size_saved_again_in_another_form_changes_nothing(sup):
    save_size(sup, revision=1, width="57", height="25.4")
    for width, height in [
        (Decimal("57.0"), Decimal("25.40")),
        (57, "25.4"),
        ("57.00", Decimal("25.4")),
        ("5.7E+1", "25.4"),
    ]:
        with pytest.raises(ValidationError) as exc:
            save_size(sup, revision=2, width=width, height=height)
        assert exc.value.messages == [NO_CHANGE]
    assert LabelSettings.objects.get().revision == 2
    assert AuditEvent.objects.filter(action="labels.size_set").count() == 1


def test_a_whole_number_is_a_size(sup):
    row = save_size(sup, width=60, height=30)
    assert (row.width_mm, row.height_mm) == (Decimal("60.0"), Decimal("30.0"))
    row.refresh_from_db()
    assert isinstance(row.width_mm, Decimal)


@pytest.mark.parametrize(
    "value",
    [
        57.0,
        50.8,
        True,
        False,
        None,
        [],
        b"57",
        "",
        " ",
        "abc",
        "5,7",
        "NaN",
        "-NaN",
        "sNaN",
        "Infinity",
        "-Infinity",
        "inf",
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
    ],
)
@pytest.mark.parametrize("name", ["width_mm", "height_mm"])
def test_a_size_is_a_finite_number_never_a_float(sup, name, value):
    values = {"width_mm": "57", "height_mm": "25.4", name: value}
    with pytest.raises(ValidationError) as exc:
        save_size(sup, **{"width": values["width_mm"], "height": values["height_mm"]})
    assert messages(exc)[name] == [SIZE_NUMBER]
    assert_default_size()
    nothing_recorded()


@pytest.mark.parametrize("value", ["-0", "0", "-0.0", Decimal("-0"), Decimal("-0.0"), 0, "-1"])
@pytest.mark.parametrize("name", ["width_mm", "height_mm"])
def test_zero_and_negative_zero_are_out_of_range_not_odd_values(sup, name, value):
    values = {"width_mm": "57", "height_mm": "25.4", name: value}
    with pytest.raises(ValidationError) as exc:
        save_size(sup, **{"width": values["width_mm"], "height": values["height_mm"]})
    assert messages(exc)[name] == [SIZE_RANGE]
    assert_default_size()


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("width_mm", "29.9"),
        ("width_mm", "150.1"),
        ("width_mm", "151"),
        ("width_mm", Decimal("1E+400")),
        ("width_mm", "1e999999999"),
        ("width_mm", "-1e999999999"),
        ("width_mm", "9" * 5000),
        ("height_mm", "14.9"),
        ("height_mm", "100.1"),
        ("height_mm", "101"),
        ("height_mm", "1e999999999"),
    ],
)
def test_a_size_out_of_range_is_a_validation_error(sup, name, value):
    values = {"width": "57", "height": "25.4"}
    values["width" if name == "width_mm" else "height"] = value
    with pytest.raises(ValidationError) as exc:
        save_size(sup, **values)
    assert messages(exc)[name] == [SIZE_RANGE]
    assert_default_size()


@pytest.mark.parametrize("value", ["50.85", Decimal("50.85"), "50.81", "57.05", "50.80000001"])
def test_a_size_more_precise_than_a_tenth_is_a_validation_error(sup, value):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, width=value)
    assert messages(exc) == {"width_mm": [SIZE_PLACES]}
    assert_default_size()


def test_every_invalid_size_is_reported_with_the_reason_together(sup):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, width="abc", height="500", reason="")
    assert set(messages(exc)) == {"width_mm", "height_mm", "reason"}


def test_the_largest_label_is_kept(sup):
    row = save_size(sup, width="150", height="100")
    assert (row.width_mm, row.height_mm) == (Decimal("150.0"), Decimal("100.0"))


def test_a_label_higher_than_it_is_wide_is_refused(sup):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, width="40", height="50")
    assert messages(exc) == {"height_mm": [LANDSCAPE]}
    assert_default_size()
    row = save_size(sup, width="50", height="50")  # a square one is landscape enough
    assert row.height_mm == row.width_mm


@pytest.mark.parametrize(
    ("width", "height"), [("40", "15"), ("30", "15"), ("45", "15"), ("30", "25")]
)
def test_a_size_too_small_for_the_codes_of_a_long_identifier_is_refused(sup, width, height):
    with pytest.raises(ValidationError) as exc:
        save_size(sup, width=width, height=height)
    assert layout.LARGER in exc.value.messages[0]
    assert_default_size()
    nothing_recorded()


def test_the_size_audit_keeps_before_after_and_the_reason(sup, make_user):
    admin = make_user("boss", "admin")
    save_size(sup, revision=1, width="57", height="30", reason="New roll of stock")
    save_size(admin, revision=2, width="60.5", height="35", reason="Wider roll")
    first, second = AuditEvent.objects.filter(action="labels.size_set").order_by("occurred_at")
    assert first.actor == sup and second.actor == admin
    assert first.object_type == "labels.labelsettings" and first.object_id == "1"
    assert first.before == {"width_mm": "50.8", "height_mm": "25.4"}  # the default, never saved
    assert first.after == {"width_mm": "57.0", "height_mm": "30.0"}
    assert first.reason == "New roll of stock"
    assert second.before == first.after
    assert second.after == {"width_mm": "60.5", "height_mm": "35.0"}
    assert second.reason == "Wider roll"


def test_the_reason_is_kept_trimmed_and_the_size_audited_normalized(sup):
    save_size(sup, width=Decimal("5.7E+1"), height=" 30 ", reason="  Spaced out \n")
    event = AuditEvent.objects.get(action="labels.size_set")
    assert event.reason == "Spaced out"
    assert event.after == {"width_mm": "57.0", "height_mm": "30.0"}


def test_the_label_size_row_is_the_default_at_revision_1_until_saved(sup):
    row = LabelSettings.objects.get()  # labels.0001 makes it; no history says it was saved
    assert (row.width_mm, row.height_mm, row.revision) == (Decimal("50.8"), Decimal("25.4"), 1)
    assert not selectors.size_was_saved()
    save_size(sup, width="57")
    assert label_settings().revision == 2 and selectors.size_was_saved()
    assert LabelSettings.objects.count() == 1


def test_a_table_emptied_by_truncate_reads_as_the_default_and_a_save_makes_the_row_again(sup):
    with connection.cursor() as cursor:
        cursor.execute("TRUNCATE labels_labelsettings")
    assert (label_settings().width_mm, label_settings().revision) == (Decimal("50.8"), 1)
    assert save_size(sup, revision=1, width="57").revision == 2


# --- Selectors ----------------------------------------------------------------------------------


def test_print_counts_count_times_and_labels_per_specimen(add, accession, cs, tech):
    first, second, never = add(), add(), add()
    printing(cs, accession, [first.pk, second.pk], copies=2)
    again, _ = printing(tech, accession, [first.pk], copies=3)
    counts = selectors.print_counts([first.pk, second.pk, never.pk])
    assert set(counts) == {first.pk, second.pk}  # a specimen never printed is absent
    assert counts[first.pk] == (2, 5, again.printed_at)
    first_print = LabelPrint.objects.order_by("printed_at").first()
    assert counts[second.pk] == (1, 2, first_print.printed_at)
    assert first_print.printed_at < again.printed_at
    assert selectors.print_counts([]) == {}
    assert selectors.print_counts(pk for pk in [first.pk]) == {first.pk: counts[first.pk]}
    assert selectors.print_counts([never.pk]) == {}


def test_accession_prints_are_newest_first_with_who_and_their_items_in_order(
    add, accession, cs, tech, receive, rex
):
    first, second = add(), add()
    older, _ = printing(cs, accession, [second.pk, first.pk])
    newer, _ = printing(tech, accession, [second.pk], copies=2)
    other = receive(animals=[rex])
    foreign = add(accession_id=other.pk, subject=other.subjects.get().pk)
    printing(cs, other, [foreign.pk])
    prints = selectors.accession_prints(accession.pk)
    assert [p.pk for p in prints] == [newer.pk, older.pk]
    assert [p.printed_by for p in prints] == [tech, cs]
    assert [item.code for item in prints[1].items.all()] == [first.code, second.code]
    assert [p.pk for p in selectors.accession_prints(accession.pk, limit=1)] == [newer.pk]
    assert selectors.accession_prints(other.pk)[0].items.get().specimen_id == foreign.pk
    assert selectors.print_counts([second.pk])[second.pk][:2] == (2, 3)
