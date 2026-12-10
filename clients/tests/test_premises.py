"""Premises numbers on client sites: the classifier (clients.premises), the services that apply it,
the database's rules, the site pages and the reverse of migration 0003.

Every number here is invented: a PIN is built with demonstration_number from a base starting ZZ
(no State or Tribal code), a LID starts ZZ as well."""

import html
import re

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse

from clients.models import ClientSite
from clients.premises import (
    LID_CODE,
    LID_LENGTH_MESSAGE,
    LID_O_OR_I,
    NOT_TEXT,
    PIN_CHARACTERS,
    PIN_CHECK,
    PIN_LENGTH_MESSAGE,
    PIN_O_OR_I,
    check_character,
    clean_location_identifier,
    clean_premises_number,
    demonstration_number,
)
from clients.services import NUMBERS_NEED_PREMISES, create_site, update_site
from core.audit import record_event
from core.models import AuditEvent

from .conftest import READ_ONLY

PIN = demonstration_number("ZZ1234")
PIN_2 = demonstration_number("ZZ5678")
PIN_3 = demonstration_number("ZZ0001")
LID = "ZZ1234"
LID_2 = "ZZ123456"
PIN_TAKEN = (
    "Another active site of this organization already has this premises identification number."
)
LID_TAKEN = "Another active site of this organization already has this location identifier."
NO_CHANGE = "Change at least one detail before saving."
BEFORE_NUMBERS = ("clients", "0002_database_rules")
OTHER_KINDS = [kind for kind in ClientSite.Kind.values if kind != "premises"]


def refusal(call):
    """The messages by field of the ValidationError `call` raises."""
    with pytest.raises(ValidationError) as refused:
        call()
    error = refused.value
    return error.message_dict if hasattr(error, "error_dict") else {"": error.messages}


# --- The classifier -----------------------------------------------------------------------------


def test_the_aphis_worked_examples_validate():
    assert check_character("104G7M") == "3"
    assert clean_premises_number("104G7M3") == "104G7M3"
    # The 18-character example of the NAIS technical reference: its check character is "M".
    assert check_character("A12425GABC1234002") == "M"


@pytest.mark.parametrize("sample", ["A123R69", "OH341T4", "004T567", "025B7HK"])
def test_the_illustrative_samples_of_the_format_tables_are_refused(sample):
    with pytest.raises(ValidationError) as refused:
        clean_premises_number(sample)
    assert refused.value.messages == [PIN_CHECK]


def test_a_number_built_by_demonstration_number_validates_and_any_other_check_character_fails():
    checked = 0
    for number in range(0, 10000, 37):
        base = f"ZZ{number:04d}"
        pin = demonstration_number(base)
        if pin[-1] in "OI":  # a check character O or I is refused as a letter (tested below)
            continue
        assert clean_premises_number(pin) == pin
        checked += 1
        for other in "0123456789ABCDEFGHJKLMNPQRSTUVWXYZ":
            if other != pin[-1]:
                with pytest.raises(ValidationError):
                    clean_premises_number(base + other)
    assert checked > 200


@pytest.mark.parametrize("typed", [PIN.lower(), f"  {PIN} ", f"\t{PIN.lower()}\n", PIN])
def test_lowercase_and_surrounding_spaces_are_normalized(typed):
    assert clean_premises_number(typed) == PIN


@pytest.mark.parametrize("nothing", [None, "", "   ", "\n"])
def test_nothing_given_is_an_empty_number(nothing):
    assert clean_premises_number(nothing) == ""
    assert clean_location_identifier(nothing) == ""


@pytest.mark.parametrize(
    "text",
    [
        "ıA12345",  # dotless i would become an I in capitals
        "ſ234567",  # long s would become an S
        "ﬁ23456",  # a ligature would become two letters
        "１０４G7M3",  # fullwidth digits
        "ZZ12٣٤٥",  # Arabic-indic digits
        "KZ1234Y",  # Kelvin sign
        "ZZ12-4Y",
        "ZZ 234Y",
        "ZZ12\n4Y",
    ],
)
def test_text_outside_ascii_letters_and_digits_is_refused_before_capitals_are_made(text):
    for clean in (clean_premises_number, clean_location_identifier):
        with pytest.raises(ValidationError) as refused:
            clean(text)
        assert refused.value.messages == [PIN_CHARACTERS]


@pytest.mark.parametrize("value", [1234567, b"104G7M3", ["104G7M3"], True, False, 0, 1.5, object()])
def test_text_that_is_not_text_is_refused(value):
    for clean in (clean_premises_number, clean_location_identifier):
        with pytest.raises(ValidationError) as refused:
            clean(value)
        assert refused.value.messages == [NOT_TEXT]


@pytest.mark.parametrize("pin", ["ZZ123", "ZZ12345Y", "1", "ZZ1234YY"])
def test_a_premises_number_has_seven_characters(pin):
    with pytest.raises(ValidationError) as refused:
        clean_premises_number(pin)
    assert refused.value.messages == [PIN_LENGTH_MESSAGE]


@pytest.mark.parametrize("base", ["ZZ12O4", "ZZ1O34", "ZZO234", "ZZ12I4", "ZZI234", "ZZ1I34"])
def test_o_and_i_are_refused_in_positions_three_to_six_even_with_a_matching_check_character(base):
    assert clean_premises_number  # the number below would pass the check character
    pin = demonstration_number(base)
    assert check_character(base) == pin[-1]
    with pytest.raises(ValidationError) as refused:
        clean_premises_number(pin)
    assert refused.value.messages == [PIN_O_OR_I]


@pytest.mark.parametrize("letter", ["O", "I"])
def test_o_and_i_are_refused_as_the_check_character_too(letter):
    base = next(
        f"ZZ{number:04d}" for number in range(10000) if check_character(f"ZZ{number:04d}") == letter
    )
    with pytest.raises(ValidationError) as refused:
        clean_premises_number(base + letter)
    assert refused.value.messages == [PIN_O_OR_I]


@pytest.mark.parametrize("code", ["OH", "IA", "OI", "oh"])
def test_a_state_code_with_o_or_i_is_allowed_when_the_check_character_passes(code):
    base = next(
        f"{code.upper()}{number:04d}"
        for number in range(3410, 10000)
        if check_character(f"{code.upper()}{number:04d}") not in "OI"
    )
    pin = demonstration_number(base)
    assert clean_premises_number(code + pin[2:]) == pin
    wrong = pin[:-1] + ("0" if pin[-1] != "0" else "1")
    with pytest.raises(ValidationError) as refused:
        clean_premises_number(wrong)
    assert refused.value.messages == [PIN_CHECK]


@pytest.mark.parametrize("base", ["0I1234", "O01234", "1O1234", "I11234", "0O1234"])
def test_o_and_i_in_the_first_two_characters_need_both_to_be_letters(base):
    with pytest.raises(ValidationError) as refused:
        clean_premises_number(demonstration_number(base))
    assert refused.value.messages == [PIN_O_OR_I]


@pytest.mark.parametrize("typed", ["zz1234", "ZZ123456", " zz12ab ", "Zz0000", "ZZ12ab34"])
def test_a_location_identifier_is_six_or_eight_and_stored_in_capitals(typed):
    assert clean_location_identifier(typed) == typed.strip().upper()


@pytest.mark.parametrize("lid", ["ZZ12", "ZZ12345", "ZZ1234567", "ZZ1234567890"])
def test_a_location_identifier_of_another_length_is_refused(lid):
    with pytest.raises(ValidationError) as refused:
        clean_location_identifier(lid)
    assert refused.value.messages == [LID_LENGTH_MESSAGE]


@pytest.mark.parametrize("lid", ["1Z1234", "Z11234", "12345678", "1234ZZ"])
def test_a_location_identifier_starts_with_two_letters(lid):
    with pytest.raises(ValidationError) as refused:
        clean_location_identifier(lid)
    assert refused.value.messages == [LID_CODE]


@pytest.mark.parametrize("lid", ["ZZ12O4", "ZZ123I56", "ZZO123", "ZZ1234I1"])
def test_a_location_identifier_has_no_o_or_i_after_its_code(lid):
    with pytest.raises(ValidationError) as refused:
        clean_location_identifier(lid)
    assert refused.value.messages == [LID_O_OR_I]


@pytest.mark.parametrize("lid", ["OH1234", "IA1234", "oh123456", "IL123456"])
def test_a_location_identifier_may_have_o_or_i_in_its_code(lid):
    assert clean_location_identifier(lid) == lid.upper()


# --- Services ------------------------------------------------------------------------------------


@pytest.fixture
def manager(make_user):
    return make_user("manager", "client_services")


@pytest.fixture
def farm_site(manager, clinic):
    return create_site(
        actor=manager,
        client_id=clinic.pk,
        name="North farm",
        code="NORTH",
        kind="premises",
        premises_number=PIN,
        location_identifier=LID,
    )


@pytest.fixture
def make_site(manager, clinic):
    def make(client=None, **values):
        values.setdefault("name", "A site")
        values.setdefault("kind", "premises")
        return create_site(actor=manager, client_id=(client or clinic).pk, **values)

    return make


def change(manager, site, **values):
    site.refresh_from_db()
    return update_site(
        actor=manager,
        site_id=site.pk,
        expected_revision=site.revision,
        reason="Corrected",
        **values,
    )


def test_a_site_of_kind_premises_is_created_with_its_numbers_in_capitals(manager, clinic):
    site = create_site(
        actor=manager,
        client_id=clinic.pk,
        name="North farm",
        kind="premises",
        premises_number=f" {PIN.lower()} ",
        location_identifier=LID.lower(),
    )
    site.refresh_from_db()
    assert (site.premises_number, site.location_identifier) == (PIN, LID)
    assert site.premises_demo is False


def test_a_site_may_have_one_number_or_none(make_site):
    only_pin = make_site(premises_number=PIN)
    only_lid = make_site(location_identifier=LID)
    none = make_site()
    assert (only_pin.location_identifier, only_lid.premises_number) == ("", "")
    assert (none.premises_number, none.location_identifier) == ("", "")


def test_the_created_event_has_the_numbers_and_the_demonstration_mark(farm_site):
    event = AuditEvent.objects.get(action="site.created")
    assert event.after["premises_number"] == PIN
    assert event.after["location_identifier"] == LID
    assert event.after["premises_demo"] is False


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_numbers_are_refused_on_a_site_of_another_kind_naming_the_field(manager, clinic, kind):
    both = refusal(
        lambda: create_site(
            actor=manager,
            client_id=clinic.pk,
            name="Office",
            kind=kind,
            premises_number=PIN,
            location_identifier=LID,
        )
    )
    assert both == {
        "premises_number": [NUMBERS_NEED_PREMISES],
        "location_identifier": [NUMBERS_NEED_PREMISES],
    }
    only_lid = refusal(
        lambda: create_site(
            actor=manager, client_id=clinic.pk, name="Office", kind=kind, location_identifier=LID
        )
    )
    assert only_lid == {"location_identifier": [NUMBERS_NEED_PREMISES]}
    assert not ClientSite.objects.exists() and not AuditEvent.objects.exists()


def test_a_number_that_is_not_well_formed_is_refused_naming_the_field(manager, clinic):
    wrong = PIN[:-1] + ("0" if PIN[-1] != "0" else "1")
    errors = refusal(
        lambda: create_site(
            actor=manager,
            client_id=clinic.pk,
            name="North farm",
            kind="premises",
            premises_number=wrong,
            location_identifier="ZZ12",
        )
    )
    assert errors == {"premises_number": [PIN_CHECK], "location_identifier": [LID_LENGTH_MESSAGE]}
    assert not ClientSite.objects.exists()


def test_numbers_are_added_in_a_change_with_the_earlier_ones_in_the_history(manager, make_site):
    site = make_site()
    updated = change(manager, site, premises_number=PIN.lower(), location_identifier=LID)
    assert (updated.premises_number, updated.location_identifier, updated.revision) == (PIN, LID, 2)
    event = AuditEvent.objects.get(action="site.updated")
    assert (event.before["premises_number"], event.after["premises_number"]) == ("", PIN)
    assert (event.before["location_identifier"], event.after["location_identifier"]) == ("", LID)
    assert event.reason == "Corrected"


def test_a_change_of_another_detail_keeps_the_numbers(manager, farm_site):
    updated = change(manager, farm_site, phone="555-0111")
    assert (updated.premises_number, updated.location_identifier) == (PIN, LID)


def test_a_change_of_kind_away_from_premises_is_refused_while_numbers_are_present(
    manager, farm_site
):
    errors = refusal(
        lambda: update_site(
            actor=manager,
            site_id=farm_site.pk,
            expected_revision=1,
            reason="Wrong kind",
            kind="clinic",
        )
    )
    assert errors == {
        "premises_number": [NUMBERS_NEED_PREMISES],
        "location_identifier": [NUMBERS_NEED_PREMISES],
    }
    farm_site.refresh_from_db()
    assert farm_site.kind == "premises" and farm_site.revision == 1
    assert not AuditEvent.objects.filter(action="site.updated").exists()


def test_a_change_of_kind_clears_the_numbers_in_the_same_save(manager, farm_site):
    updated = change(manager, farm_site, kind="clinic", premises_number="", location_identifier="")
    assert (updated.kind, updated.premises_number, updated.location_identifier) == (
        "clinic",
        "",
        "",
    )


def test_numbers_are_refused_when_a_change_gives_them_to_a_site_of_another_kind(manager, make_site):
    site = make_site(kind="clinic")
    errors = refusal(lambda: change(manager, site, premises_number=PIN))
    assert errors == {"premises_number": [NUMBERS_NEED_PREMISES]}


def test_a_number_given_twice_among_active_sites_of_an_organization_is_a_message(
    manager, clinic, farm_site, make_site
):
    # Typed in lowercase it is the same number once classified.
    for values, message in (
        ({"premises_number": PIN.lower()}, PIN_TAKEN),
        ({"location_identifier": LID.lower()}, LID_TAKEN),
    ):
        errors = refusal(lambda values=values: make_site(name="South farm", **values))
        assert message in [m for messages in errors.values() for m in messages]
    assert ClientSite.objects.count() == 1
    # The transaction goes on after a refusal.
    assert make_site(name="South farm", premises_number=PIN_2).premises_number == PIN_2


def test_a_change_to_a_number_another_active_site_has_is_a_message(manager, farm_site, make_site):
    other = make_site(name="South farm", premises_number=PIN_2, location_identifier=LID_2)
    errors = refusal(lambda: change(manager, other, premises_number=PIN))
    assert PIN_TAKEN in [m for messages in errors.values() for m in messages]
    errors = refusal(lambda: change(manager, other, location_identifier=LID))
    assert LID_TAKEN in [m for messages in errors.values() for m in messages]
    other.refresh_from_db()
    assert (other.premises_number, other.location_identifier) == (PIN_2, LID_2)


def test_a_deactivated_sites_numbers_can_be_used_again(manager, farm_site, make_site):
    change(manager, farm_site, is_active=False)
    again = make_site(name="New farm", premises_number=PIN, location_identifier=LID)
    assert again.is_active and again.premises_number == PIN
    farm_site.refresh_from_db()
    assert not farm_site.is_active and farm_site.premises_number == PIN


def test_reactivating_a_site_whose_number_is_taken_is_refused(manager, farm_site, make_site):
    change(manager, farm_site, is_active=False)
    make_site(name="New farm", premises_number=PIN)
    errors = refusal(lambda: change(manager, farm_site, is_active=True))
    assert PIN_TAKEN in [m for messages in errors.values() for m in messages]
    farm_site.refresh_from_db()
    assert not farm_site.is_active


def test_two_organizations_may_have_the_same_number(manager, clinic, dairy, farm_site, make_site):
    theirs = make_site(
        client=dairy, name="Their farm", premises_number=PIN, location_identifier=LID
    )
    assert ClientSite.objects.filter(premises_number=PIN, is_active=True).count() == 2
    assert theirs.client == dairy


def test_the_demonstration_mark_is_set_only_by_the_creating_call(manager, make_site):
    site = make_site(premises_number=PIN, premises_demo=True)
    site.refresh_from_db()
    assert site.premises_demo is True
    event = AuditEvent.objects.get(action="site.created")
    assert event.after["premises_demo"] is True
    unmarked = make_site(premises_number=PIN_2)
    assert unmarked.premises_demo is False


def test_the_mark_is_dropped_when_a_site_is_created_without_numbers(make_site):
    assert make_site(premises_demo=True).premises_demo is False


@pytest.mark.parametrize("value", [1, 0, "yes", "", None, [True], 1.0])
def test_a_demonstration_mark_that_is_not_a_boolean_is_refused(manager, clinic, value):
    errors = refusal(
        lambda: create_site(
            actor=manager,
            client_id=clinic.pk,
            name="North farm",
            kind="premises",
            premises_number=PIN,
            premises_demo=value,
        )
    )
    assert list(errors) == ["premises_demo"]
    assert not ClientSite.objects.exists()


@pytest.mark.parametrize(
    "values",
    [
        {"premises_number": PIN_2, "location_identifier": LID_2},
        {"premises_number": "", "location_identifier": ""},
    ],
)
def test_the_mark_is_cleared_when_both_numbers_change(manager, make_site, values):
    site = make_site(premises_number=PIN, location_identifier=LID, premises_demo=True)
    updated = change(manager, site, **values)
    assert updated.premises_demo is False
    site.refresh_from_db()
    assert site.premises_demo is False
    event = AuditEvent.objects.get(action="site.updated")
    assert (event.before["premises_demo"], event.after["premises_demo"]) == (True, False)


# Ruled (P06): a number left as the seed wrote it stays marked while it is stored; the number a
# person changed loses its own mark, and a later change of the other clears the site's.
@pytest.mark.parametrize(
    ("changed", "value", "kept"),
    [
        ("premises_number", PIN_2, "location_identifier"),
        ("location_identifier", LID_2, "premises_number"),
    ],
)
def test_each_number_keeps_its_own_mark(manager, make_site, changed, value, kept):
    site = make_site(premises_number=PIN, location_identifier=LID, premises_demo=True)
    first = change(manager, site, **{changed: value})
    assert first.premises_demo is True
    assert getattr(first, f"{changed}_demo") is False and getattr(first, f"{kept}_demo") is True
    event = AuditEvent.objects.get(action="site.updated")
    assert (event.before[f"{changed}_replaced"], event.after[f"{changed}_replaced"]) == (
        False,
        True,
    )
    other = PIN_2 if kept == "premises_number" else LID_2
    second = change(manager, first, **{kept: other})
    assert (second.premises_demo, second.premises_number_demo) == (False, False)
    assert second.location_identifier_demo is False


def test_the_mark_stays_when_the_numbers_do_not_change(manager, make_site):
    site = make_site(premises_number=PIN, location_identifier=LID, premises_demo=True)
    updated = change(manager, site, phone="555-0111")
    assert updated.premises_demo is True
    # The same numbers typed in another case are the same numbers.
    with pytest.raises(ValidationError):
        change(manager, site, premises_number=PIN.lower())
    site.refresh_from_db()
    assert site.premises_demo is True
    event = AuditEvent.objects.get(action="site.updated")
    assert (event.before["premises_demo"], event.after["premises_demo"]) == (True, True)


def test_an_update_cannot_set_the_demonstration_mark(manager, make_site):
    site = make_site(premises_number=PIN)
    updated = change(manager, site, phone="555-0111", premises_demo=True)
    assert updated.premises_demo is False
    site.refresh_from_db()
    assert site.premises_demo is False
    # Alone it is no change at all.
    assert NO_CHANGE in refusal(lambda: change(manager, site, premises_demo=True))[""]


def test_typing_the_stored_number_in_lowercase_is_no_change(manager, farm_site):
    errors = refusal(
        lambda: change(
            manager,
            farm_site,
            premises_number=f" {PIN.lower()} ",
            location_identifier=LID.lower(),
            name="  North farm ",
        )
    )
    assert errors == {"": [NO_CHANGE]}
    farm_site.refresh_from_db()
    assert farm_site.revision == 1 and not AuditEvent.objects.filter(action="site.updated")


def test_the_updated_event_has_the_numbers_and_the_demonstration_mark(manager, make_site):
    site = make_site(premises_number=PIN)
    change(manager, site, premises_number=PIN_2, location_identifier=LID)
    event = AuditEvent.objects.get(action="site.updated")
    assert event.before["premises_number"] == PIN and event.after["premises_number"] == PIN_2
    assert event.before["location_identifier"] == "" and event.after["location_identifier"] == LID
    assert "premises_demo" in event.before and "premises_demo" in event.after


@pytest.mark.parametrize("role", READ_ONLY)
def test_a_role_that_does_not_manage_clients_cannot_create_or_change_a_site(
    make_user, clinic, farm_site, role
):
    actor = make_user(f"actor-{role}", role)
    with pytest.raises(PermissionDenied):
        create_site(
            actor=actor,
            client_id=clinic.pk,
            name="Refused",
            kind="premises",
            premises_number=PIN_2,
        )
    with pytest.raises(PermissionDenied):
        update_site(
            actor=actor,
            site_id=farm_site.pk,
            expected_revision=1,
            reason="Refused",
            premises_number=PIN_2,
        )
    farm_site.refresh_from_db()
    assert farm_site.premises_number == PIN and farm_site.revision == 1
    assert not ClientSite.objects.filter(name="Refused").exists()


def test_a_stale_site_change_is_refused(manager, farm_site):
    change(manager, farm_site, phone="555-0111")
    with pytest.raises(ValidationError, match="This site changed"):
        update_site(
            actor=manager,
            site_id=farm_site.pk,
            expected_revision=1,
            reason="Late",
            premises_number=PIN_2,
        )


# --- The database --------------------------------------------------------------------------------


def refused_by(constraint, sql, params=()):
    with pytest.raises(IntegrityError, match=constraint):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, params)


def accepted(sql, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, params)


@pytest.fixture
def premises(clinic):
    return ClientSite.objects.create(client=clinic, name="North farm", kind="premises")


@pytest.fixture
def office(clinic):
    return ClientSite.objects.create(client=clinic, name="Front office", kind="office")


SET_PIN = "UPDATE clients_clientsite SET premises_number = %s WHERE id = %s"
SET_LID = "UPDATE clients_clientsite SET location_identifier = %s WHERE id = %s"


@pytest.mark.parametrize("pin", [PIN.lower(), "ZZ123", "ZZ-234Y", " ZZ123Y"])
def test_the_database_refuses_a_premises_number_of_the_wrong_shape(premises, pin):
    refused_by("client_site_pin_shape", SET_PIN, [pin, premises.pk])


@pytest.mark.parametrize("lid", [LID.lower(), "ZZ12", "ZZ12345", "Z1234567", "123456"])
def test_the_database_refuses_a_location_identifier_of_the_wrong_shape(premises, lid):
    refused_by("client_site_lid_shape", SET_LID, [lid, premises.pk])


def test_the_database_checks_shape_only_not_the_check_character(premises):
    wrong = PIN[:-1] + ("0" if PIN[-1] != "0" else "1")
    accepted(SET_PIN, [wrong, premises.pk])
    premises.refresh_from_db()
    assert premises.premises_number == wrong  # a raw write is not an application path


@pytest.mark.parametrize("kind", OTHER_KINDS)
def test_the_database_refuses_numbers_on_a_site_of_another_kind(clinic, kind):
    site = ClientSite.objects.create(client=clinic, name="Elsewhere", kind=kind)
    refused_by("client_site_numbers_on_premises", SET_PIN, [PIN, site.pk])
    refused_by("client_site_numbers_on_premises", SET_LID, [LID, site.pk])


def test_the_database_refuses_taking_a_site_out_of_kind_premises_with_numbers(clinic):
    site = ClientSite.objects.create(
        client=clinic,
        name="North farm",
        kind="premises",
        premises_number=PIN,
        location_identifier=LID,
    )
    refused_by(
        "client_site_numbers_on_premises",
        "UPDATE clients_clientsite SET kind = 'clinic' WHERE id = %s",
        [site.pk],
    )


def test_the_database_refuses_the_demonstration_mark_without_numbers(premises):
    refused_by(
        "client_site_demo_marks_numbers",
        "UPDATE clients_clientsite SET premises_demo = true WHERE id = %s",
        [premises.pk],
    )
    accepted(SET_LID, [LID, premises.pk])
    accepted("UPDATE clients_clientsite SET premises_demo = true WHERE id = %s", [premises.pk])
    # Ruled (P06): a number marked as replaced is one of a marked site's stored numbers, and the
    # site stays marked only while one number is the demonstration's.
    refused_by(
        "client_site_demo_values",
        "UPDATE clients_clientsite SET premises_number_replaced = true WHERE id = %s",
        [premises.pk],
    )
    refused_by(
        "client_site_demo_values",
        "UPDATE clients_clientsite SET location_identifier_replaced = true WHERE id = %s",
        [premises.pk],
    )
    refused_by(
        "client_site_demo_marks_numbers",
        "UPDATE clients_clientsite SET location_identifier = '' WHERE id = %s",
        [premises.pk],
    )


def test_the_database_refuses_a_second_active_site_with_the_same_number(clinic, premises):
    second = ClientSite.objects.create(client=clinic, name="South farm", kind="premises")
    accepted(SET_PIN, [PIN, premises.pk])
    accepted(SET_LID, [LID, premises.pk])
    refused_by("client_site_pin", SET_PIN, [PIN, second.pk])
    refused_by("client_site_lid", SET_LID, [LID, second.pk])
    # An inactive site holds no claim on the number, and another organization has its own.
    accepted("UPDATE clients_clientsite SET is_active = false WHERE id = %s", [premises.pk])
    accepted(SET_PIN, [PIN, second.pk])
    refused_by(
        "client_site_pin",
        "UPDATE clients_clientsite SET is_active = true WHERE id = %s",
        [premises.pk],
    )


def test_the_database_lets_two_organizations_hold_the_same_number(clinic, dairy, premises):
    theirs = ClientSite.objects.create(client=dairy, name="Their farm", kind="premises")
    accepted(SET_PIN, [PIN, premises.pk])
    accepted(SET_PIN, [PIN, theirs.pk])
    assert ClientSite.objects.filter(premises_number=PIN).count() == 2


def test_many_sites_may_have_no_number(clinic, premises):
    ClientSite.objects.create(client=clinic, name="East farm", kind="premises")
    ClientSite.objects.create(client=clinic, name="West farm", kind="premises")
    assert ClientSite.objects.filter(premises_number="").count() == 3


# --- The pages -----------------------------------------------------------------------------------


@pytest.fixture
def staff(client, manager):
    client.force_login(manager)
    return client


def create_url(clinic):
    return reverse("clients:site-create", args=[clinic.pk])


def edit_url(site):
    return reverse("clients:site-edit", args=[site.client_id, site.pk])


def site_data(**changes):
    data = {
        "name": "North farm",
        "code": "NORTH",
        "kind": "premises",
        "address_line1": "",
        "address_line2": "",
        "city": "",
        "state": "",
        "postal_code": "",
        "phone": "",
        "premises_number": "",
        "location_identifier": "",
        "instructions": "",
    }
    return data | changes


def edit_data(site, **changes):
    data = site_data(
        name=site.name,
        code=site.code,
        kind=site.kind,
        premises_number=site.premises_number,
        location_identifier=site.location_identifier,
    )
    data |= {"is_active": "on", "expected_revision": site.revision, "reason": "Corrected"}
    return data | changes


def shown(response):
    return html.unescape(response.content.decode())


def demonstration_mark(page):
    """The warning label drawn beside demonstration numbers (the page's help text names it too,
    so the words alone do not show it)."""
    return re.search(
        r'<span class="vr-status[^"]*" data-tone="warning"[^>]*>(?:(?!</span>).)*'
        r"Demonstration values</span>",
        page,
        re.S,
    )


def test_a_site_form_post_with_a_lowercase_number_stores_it_in_capitals(staff, clinic):
    response = staff.post(
        create_url(clinic),
        site_data(premises_number=PIN.lower(), location_identifier=f" {LID.lower()} "),
    )
    assert response.status_code == 302
    site = ClientSite.objects.get()
    assert (site.premises_number, site.location_identifier) == (PIN, LID)


def test_a_wrong_check_character_shows_the_message_and_keeps_what_was_typed(staff, clinic):
    wrong = PIN[:-1] + ("0" if PIN[-1] != "0" else "1")
    response = staff.post(
        create_url(clinic),
        site_data(
            name="Typed farm",
            premises_number=wrong.lower(),
            phone="555-0111",
            instructions="Gate 2",
        ),
    )
    assert response.status_code == 200
    page = shown(response)
    assert PIN_CHECK in page
    assert 'value="Typed farm"' in page and f'value="{wrong.lower()}"' in page
    assert 'value="555-0111"' in page and "Gate 2" in page
    assert not ClientSite.objects.exists()


def test_numbers_on_a_site_of_another_kind_are_refused_on_the_form(staff, clinic):
    response = staff.post(create_url(clinic), site_data(kind="clinic", premises_number=PIN))
    assert response.status_code == 200
    assert NUMBERS_NEED_PREMISES in shown(response)
    assert response.context["form"].errors.keys() == {"premises_number"}
    assert not ClientSite.objects.exists()


def test_a_number_another_active_site_has_is_a_message_on_the_form_not_a_server_error(
    staff, clinic, farm_site
):
    response = staff.post(create_url(clinic), site_data(name="South farm", premises_number=PIN))
    assert response.status_code == 200
    assert PIN_TAKEN in shown(response)
    assert ClientSite.objects.count() == 1


def test_an_edit_keeps_typing_when_the_service_refuses_it(staff, farm_site):
    response = staff.post(edit_url(farm_site), edit_data(farm_site, phone="555-0111"))
    assert response.status_code == 302
    farm_site.refresh_from_db()
    stale = edit_data(farm_site, phone="555-0122", expected_revision=1)
    response = staff.post(edit_url(farm_site), stale)
    assert response.status_code == 200
    assert "This site changed" in shown(response) and 'value="555-0122"' in shown(response)


def test_an_edit_typing_the_stored_number_in_lowercase_changes_nothing(staff, farm_site):
    response = staff.post(
        edit_url(farm_site),
        edit_data(farm_site, premises_number=PIN.lower(), location_identifier=LID.lower()),
    )
    assert response.status_code == 200 and NO_CHANGE in shown(response)
    farm_site.refresh_from_db()
    assert farm_site.revision == 1


def test_a_read_only_role_cannot_post_a_site(client, make_user, clinic):
    client.force_login(make_user("reader", "technologist"))
    response = client.post(create_url(clinic), site_data(premises_number=PIN))
    assert response.status_code == 403
    assert not ClientSite.objects.exists()


def test_the_organization_page_shows_the_numbers_of_a_site(staff, clinic, farm_site):
    page = shown(staff.get(reverse("clients:client-detail", args=[clinic.pk])))
    assert "Premises numbers" in page
    assert "PIN" in page and PIN in page and LID in page
    assert not demonstration_mark(page)


def test_the_organization_page_marks_demonstration_numbers(staff, clinic, make_site):
    make_site(name="Demo farm", premises_number=PIN, location_identifier=LID, premises_demo=True)
    page = shown(staff.get(reverse("clients:client-detail", args=[clinic.pk])))
    assert PIN in page and LID in page and demonstration_mark(page)


def test_a_demonstration_sites_form_says_so_until_a_number_changes(staff, make_site):
    site = make_site(premises_number=PIN, premises_demo=True)
    page = shown(staff.get(edit_url(site)))
    assert "invented for the demonstration" in page
    response = staff.post(
        edit_url(site), edit_data(site, premises_number=PIN_2, reason="Real number")
    )
    assert response.status_code == 302
    site.refresh_from_db()
    assert site.premises_number == PIN_2 and site.premises_demo is False
    assert "invented for the demonstration" not in shown(staff.get(edit_url(site)))


def test_the_portal_gets_no_premises_numbers(
    client, make_user, clinic, dairy, farm_site, make_site
):
    from clients.models import PortalAccess
    from core.models import Lab

    Lab.objects.create(name="Example Reference Laboratory", phone="555-0142")
    make_site(
        client=dairy,
        name="Their farm",
        premises_number=PIN_2,
        location_identifier=LID_2,
        premises_demo=True,
    )
    account = make_user("portal-clinic", client=clinic)
    PortalAccess.objects.create(user=account, client=clinic, whole_organization=True)
    client.force_login(account)
    response = client.get(reverse("portal:home"))
    page = response.content.decode()
    assert response.status_code == 200
    assert "North farm" in page  # the site itself is shown, as before
    for hidden in (PIN, LID, PIN_2, LID_2, "Demonstration values", "Premises numbers"):
        assert hidden not in page


# --- The reverse of migration 0003 ---------------------------------------------------------------


def migrate(targets=None):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets or executor.loader.graph.leaf_nodes())


def applied(app="clients"):
    with connection.cursor() as cursor:
        cursor.execute("SELECT name FROM django_migrations WHERE app = %s ORDER BY name", [app])
        return [row[0] for row in cursor.fetchall()]


def columns():
    with connection.cursor() as cursor:
        return {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, "clients_clientsite"
            )
        }


@pytest.fixture
def restore():
    yield
    migrate()


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_the_numbers_cleanly_and_upgrades_again(restore, clinic):
    ClientSite.objects.create(client=clinic, name="Front office", kind="office")
    migrate([BEFORE_NUMBERS])
    assert applied()[-1] == "0002_database_rules"
    assert not {"premises_number", "location_identifier", "premises_demo"} & columns()
    migrate()
    assert {"premises_number", "location_identifier", "premises_demo"} <= columns()
    assert applied()[-1] == "0003_site_premises_numbers"
    assert ClientSite.objects.get().name == "Front office"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kept", ["premises_number", "location_identifier"])
def test_the_reverse_is_refused_while_a_site_has_a_number(restore, clinic, kept):
    ClientSite.objects.create(
        client=clinic,
        name="North farm",
        kind="premises",
        **{kept: PIN if "number" in kept else LID},
    )
    before = applied()
    with pytest.raises(DatabaseError, match="Premises numbers of client sites or their history"):
        migrate([BEFORE_NUMBERS])
    assert applied() == before
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_NUMBERS])
    assert {"premises_number", "location_identifier", "premises_demo"} <= columns()


@pytest.mark.django_db(transaction=True)
def test_the_reverse_is_refused_for_a_history_event_alone(restore, make_user, clinic):
    manager = make_user("manager", "client_services")
    site = create_site(actor=manager, client_id=clinic.pk, name="Front office", kind="office")
    with connection.cursor() as cursor:
        cursor.execute("UPDATE clients_clientsite SET name = name WHERE id = %s", [site.pk])
        # Only the history keeps a number: the site itself holds none.
        assert not ClientSite.objects.exclude(premises_number="", location_identifier="").exists()
    assert AuditEvent.objects.filter(object_type="clients.clientsite").exists()
    before = applied()
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_NUMBERS])
    assert applied() == before


@pytest.mark.django_db(transaction=True)
def test_the_reverse_is_refused_for_an_event_of_the_before_state_alone(restore, make_user, clinic):
    manager = make_user("manager", "client_services")
    site = ClientSite.objects.create(client=clinic, name="Front office", kind="office")
    with transaction.atomic():
        record_event(
            actor=manager,
            action="site.updated",
            obj=site,
            before={"premises_number": "", "name": "Front office"},
            after={"name": "Front desk"},
            reason="Renamed",
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_NUMBERS])


@pytest.mark.django_db(transaction=True)
def test_history_of_a_site_from_before_the_numbers_does_not_block_the_reverse(
    restore, make_user, clinic
):
    manager = make_user("manager", "client_services")
    site = ClientSite.objects.create(client=clinic, name="Front office", kind="office")
    with transaction.atomic():
        record_event(actor=manager, action="site.created", obj=site, after={"name": "Front office"})
    migrate([BEFORE_NUMBERS])
    assert applied()[-1] == "0002_database_rules"
    assert AuditEvent.objects.filter(object_type="clients.clientsite").count() == 1


@pytest.mark.django_db(transaction=True)
def test_the_site_numbers_guard_refuses_a_row_written_without_the_application(restore, clinic):
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO clients_clientsite (client_id, code, name, kind, address_line1, "
            "address_line2, city, state, postal_code, phone, instructions, premises_number, "
            "location_identifier, premises_demo, is_active, revision) VALUES "
            "(%s, '', 'Raw farm', 'premises', '', '', '', '', '', '', '', %s, '', false, true, 1)",
            [clinic.pk, PIN],
        )
    with pytest.raises(DatabaseError, match="manage.py migrate"):
        migrate([BEFORE_NUMBERS])
