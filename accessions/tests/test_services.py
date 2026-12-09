"""accessions.services: receiving with animals and the copy taken of them, correcting with a
reason, cancelling, and the number prefix; who may do each, and what the history keeps."""

import datetime
import json
from decimal import Decimal

import pytest
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, Subject
from accessions.services import (
    ACCESSION_CHANGED,
    NewAnimalError,
    cancel_accession,
    correct_accession,
    update_numbering,
)
from animals.models import Animal
from animals.services import DuplicateIdentifier, read_confirmation
from clients.models import Client, ClientContact, ClientSite
from core.models import AuditEvent

from .conftest import NOT_RECEIVERS, RECEIVERS

pytestmark = pytest.mark.django_db


def events(action):
    return list(AuditEvent.objects.filter(action=action).order_by("pk"))


def payload(event):
    return json.dumps([event.before, event.after])


# --- Who may receive ----------------------------------------------------------------------------


@pytest.mark.parametrize("role", RECEIVERS)
def test_receivers_receive(make_user, receive, rex, role):
    accession = receive(actor=make_user(role, role), animals=[rex.pk])
    assert accession.number.endswith("-000001")


@pytest.mark.parametrize("role", NOT_RECEIVERS)
def test_other_roles_are_refused_and_nothing_is_kept(make_user, receive, rex, role):
    with pytest.raises(PermissionDenied):
        receive(actor=make_user(role, role), animals=[rex.pk])
    assert not Accession.objects.exists()
    assert not AccessionCounter.objects.exists()


def test_a_portal_account_and_an_account_without_a_role_are_refused(make_user, receive, rex):
    portal = make_user("portal", client=rex.client)
    for actor in (portal, make_user("nobody")):
        with pytest.raises(PermissionDenied):
            receive(actor=actor, animals=[rex.pk])
    assert not Accession.objects.exists()


def test_a_role_taken_away_is_read_on_the_held_account(cs, receive, rex):
    from django.contrib.auth.models import Group

    stale = type(cs).objects.get(pk=cs.pk)
    list(stale.groups.all())  # the caller's reading still shows the role
    cs.groups.remove(Group.objects.get(name="client_services"))
    with pytest.raises(PermissionDenied):
        receive(actor=stale, animals=[rex.pk])


# --- Receiving ----------------------------------------------------------------------------------


def test_receipt_records_every_detail_and_defaults(cs, receive, rex, site, vet, farm, today):
    accession = receive(
        animals=[rex.pk],
        submitter_site=site,
        veterinarian=vet,
        veterinarian_licence="  SYN-0001 ",
        client_reference=" REF-1 ",
        purpose="regulatory",
        priority="stat",
        history="  Off feed.  ",
        bill_to=farm,
    )
    accession.refresh_from_db()
    assert accession.status == "received" and accession.revision == 1
    assert accession.received_by == cs and accession.created_by == cs
    assert accession.bill_to == farm and accession.submitter_site == site
    assert accession.veterinarian_licence == "SYN-0001" and accession.client_reference == "REF-1"
    assert accession.history == "Off feed." and accession.is_stat
    assert abs(timezone.now() - accession.received_at) < datetime.timedelta(minutes=1)
    assert accession.collected_on == today


def test_bill_to_is_the_submitter_unless_changed(receive, rex, clinic):
    assert receive(animals=[rex.pk]).bill_to == clinic


def test_numbers_follow_the_year_of_receipt_and_its_sequence(receive, rex):
    first = receive(animals=[rex.pk])
    second = receive(animals=[rex.pk])
    year = timezone.localdate().year % 100
    assert (first.number, second.number) == (f"{year:02d}-000001", f"{year:02d}-000002")
    assert (second.year, second.sequence) == (timezone.localdate().year, 2)


def test_a_receipt_before_new_year_takes_the_old_years_series(receive, rex):
    late = timezone.make_aware(datetime.datetime(2025, 12, 31, 23, 50))
    early = timezone.make_aware(datetime.datetime(2026, 1, 1, 0, 5))
    old = receive(animals=[rex.pk], received_at=late, collected_on=datetime.date(2025, 12, 31))
    new = receive(animals=[rex.pk], received_at=early, collected_on=datetime.date(2025, 12, 31))
    assert (old.number, new.number) == ("25-000001", "26-000001")
    again = receive(animals=[rex.pk], received_at=late, collected_on=datetime.date(2025, 12, 30))
    assert again.number == "25-000002"


def test_the_year_is_the_laboratorys_not_utcs(settings, receive, rex):
    # 2026-01-01 03:00 UTC is still 2025-12-31 in New York.
    settings.TIME_ZONE = "America/New_York"
    timezone.deactivate()
    moment = datetime.datetime(2026, 1, 1, 3, 0, tzinfo=datetime.UTC)
    accession = receive(
        animals=[rex.pk], received_at=moment, collected_on=datetime.date(2025, 12, 31)
    )
    assert accession.number == "25-000001"


def test_a_refused_receipt_takes_no_number_and_a_rolled_back_one_gives_it_back(receive, rex):
    with pytest.raises(ValidationError):
        receive(animals=[])
    with pytest.raises(RuntimeError), transaction.atomic():
        receive(animals=[rex.pk])
        raise RuntimeError("the caller's work failed")
    assert receive(animals=[rex.pk]).number.endswith("-000001")


def test_a_cancelled_number_is_never_given_again(cs, receive, rex):
    first = receive(animals=[rex.pk])
    cancel_accession(actor=cs, accession_id=first.pk, expected_revision=1, reason="Twice")
    assert receive(animals=[rex.pk]).number.endswith("-000002")


def test_the_subject_keeps_a_copy_of_species_breed_sex_and_age_at_collection(receive, rex):
    collected = datetime.date(2026, 1, 1)
    accession = receive(animals=[rex.pk], collected_on=collected, received_at=_at(2026, 1, 2))
    subject = accession.subjects.get()
    assert (subject.species, subject.breed, subject.sex) == (rex.species, rex.breed, rex.sex)
    assert subject.age_days == Decimal(2192) and subject.age_text == "6 years"
    assert subject.age_estimated is False and subject.sequence == 1
    # A later change to the animal leaves the copy as it was.
    Animal.objects.filter(pk=rex.pk).update(sex="male", birth_date=datetime.date(2024, 1, 1))
    subject.refresh_from_db()
    assert subject.sex == "male_castrated" and subject.age_text == "6 years"


def test_an_estimated_age_is_copied_as_estimated(receive, clinic, dog):
    animal = Animal.objects.create(
        number="AN-000950",
        client=clinic,
        species=dog,
        estimated_age_value=Decimal("8"),
        estimated_age_unit="months",
        estimated_age_given_on=datetime.date(2026, 1, 1),
    )
    accession = receive(
        animals=[animal.pk], collected_on=datetime.date(2026, 1, 31), received_at=_at(2026, 2, 1)
    )
    subject = accession.subjects.get()
    assert subject.age_days == Decimal("243.5000") + 30
    assert subject.age_estimated and subject.age_text == "about 8 months"


def test_an_animal_without_an_age_copies_none(receive, clinic, dog):
    animal = Animal.objects.create(number="AN-000951", client=clinic, species=dog)
    subject = receive(animals=[animal.pk]).subjects.get()
    assert subject.age_days is None and subject.age_text == "" and subject.age is None


def test_a_collection_before_an_animals_birth_is_refused(receive, rex):
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], collected_on=datetime.date(2019, 12, 31))
    assert "born on 2020-01-01" in str(caught.value.message_dict["collected_on"])


def test_animals_of_the_submitter_and_the_owner_organization_are_offered(receive, rex, cow, farm):
    accession = receive(animals=[rex.pk, cow.pk], owner=farm)
    assert [s.animal for s in accession.subjects.order_by("sequence")] == [rex, cow]


def test_an_animal_of_another_organization_is_refused(receive, cow):
    with pytest.raises(ValidationError) as caught:
        receive(animals=[cow.pk])
    assert "animals" in caught.value.message_dict
    assert not Accession.objects.exists()


def test_an_inactive_animal_is_refused(receive, rex):
    Animal.objects.filter(pk=rex.pk).update(is_active=False)
    with pytest.raises(ValidationError):
        receive(animals=[rex.pk])


def test_an_animal_chosen_twice_is_on_the_accession_once(receive, rex):
    assert receive(animals=[rex.pk, rex.pk]).subjects.count() == 1


def test_at_least_one_animal_is_needed(receive):
    with pytest.raises(ValidationError) as caught:
        receive(animals=[])
    assert "animals" in caught.value.message_dict


def test_new_animals_are_recorded_numbered_and_put_on_the_accession(cs, receive, rex, dog):
    accession = receive(
        animals=[rex.pk],
        owner_name="Sam Example",
        collected_on=datetime.date(2026, 3, 1),
        received_at=_at(2026, 3, 2),
        new_animals=[
            {
                "client_id": rex.client_id,
                "species": dog,
                "name": "Nova",
                "sex": "female",
                "estimated_age_value": Decimal("3"),
                "estimated_age_unit": "months",
                "identifiers": [("microchip", "985112000000777")],
            }
        ],
    )
    nova = Animal.objects.get(name="Nova")
    assert nova.number == "AN-000001" and nova.created_by == cs
    # A practice's new patient carries the owner named on the accession; its estimate is given
    # for the collection date.
    assert nova.owner_name == "Sam Example"
    assert nova.estimated_age_given_on == datetime.date(2026, 3, 1)
    assert nova.identifiers.get().value == "985112000000777"
    subjects = list(accession.subjects.order_by("sequence"))
    assert [s.animal for s in subjects] == [rex, nova]
    assert subjects[1].age_text == "about 3 months"
    created = events("animal.created")[0]
    assert created.reason == f"Recorded on receipt of accession {accession.number}"


def test_a_producers_new_animal_takes_no_owner_name(receive, farm, cattle):
    accession = receive(
        submitter=farm,
        new_animals=[{"client_id": farm.pk, "species": cattle, "sex": "female"}],
    )
    assert accession.subjects.get().animal.owner_name == ""


def test_a_new_animal_of_another_organization_is_refused(receive, other, dog):
    with pytest.raises(NewAnimalError) as caught:
        receive(new_animals=[{"client_id": other.pk, "species": dog}])
    assert caught.value.index == 0
    assert not Animal.objects.exists()


def test_a_refused_new_animal_names_its_row_and_keeps_nothing(receive, rex, dog, cattle):
    with pytest.raises(NewAnimalError) as caught:
        receive(
            animals=[rex.pk],
            new_animals=[
                {"client_id": rex.client_id, "species": dog, "name": "Fine"},
                {"client_id": rex.client_id, "species": dog, "sex": "not-a-sex"},
            ],
        )
    assert caught.value.index == 1 and "sex" in caught.value.error.message_dict
    assert not Animal.objects.exclude(pk=rex.pk).exists()
    assert not Accession.objects.exists() and not AccessionCounter.objects.exists()


def test_a_new_animal_born_after_collection_is_refused(receive, rex, dog):
    with pytest.raises(NewAnimalError) as caught:
        receive(
            collected_on=datetime.date(2026, 1, 1),
            received_at=_at(2026, 1, 2),
            new_animals=[
                {
                    "client_id": rex.client_id,
                    "species": dog,
                    "birth_date": datetime.date(2026, 1, 2),
                }
            ],
        )
    assert "birth_date" in caught.value.error.message_dict


def advance_the_signing_clock(monkeypatch):
    """Each token is signed a second after the last: a token carries the second it was issued in
    (django.core.signing.dumps is timestamped), so two notices of the same facts are compared by
    the facts they sign (read_confirmation), never as strings."""
    seconds = iter(range(1_800_000_000, 1_900_000_000))
    monkeypatch.setattr(
        signing.TimestampSigner, "timestamp", lambda self: signing.b62_encode(next(seconds))
    )


def test_a_duplicate_identifier_asks_for_confirmation(monkeypatch, receive, rex, dog):
    advance_the_signing_clock(monkeypatch)
    rex.identifiers.create(scheme="microchip", value="985112000000888")
    row = {
        "client_id": rex.client_id,
        "species": dog,
        "identifiers": [("microchip", "985 112 000 000 888")],
    }
    with pytest.raises(DuplicateIdentifier) as notice:
        receive(new_animals=[row])
    assert notice.value.index == 0 and notice.value.confirmation
    assert not Accession.objects.exists()
    # Ticking the box without the token the notice was issued with confirms nothing.
    with pytest.raises(DuplicateIdentifier):
        receive(new_animals=[row], confirm_duplicates=True)
    # A forged or altered token confirms nothing either; a fresh one is issued.
    with pytest.raises(DuplicateIdentifier) as again:
        receive(new_animals=[{**row, "confirmation": "forged"}], confirm_duplicates=True)
    assert again.value.confirmation != notice.value.confirmation  # issued later
    assert read_confirmation(again.value.confirmation) == read_confirmation(
        notice.value.confirmation
    )
    # The token without the box confirms nothing.
    with pytest.raises(DuplicateIdentifier):
        receive(new_animals=[{**row, "confirmation": notice.value.confirmation}])
    accession = receive(
        new_animals=[{**row, "confirmation": notice.value.confirmation}], confirm_duplicates=True
    )
    assert accession.subjects.get().animal.identifiers.get().value == "985 112 000 000 888"


def test_a_token_of_another_person_or_of_other_holders_confirms_nothing(
    monkeypatch, make_user, receive, rex, dog, clinic
):
    advance_the_signing_clock(monkeypatch)
    rex.identifiers.create(scheme="microchip", value="985112000000888")
    row = {
        "client_id": clinic.pk,
        "species": dog,
        "identifiers": [("microchip", "985112000000888")],
    }
    with pytest.raises(DuplicateIdentifier) as notice:
        receive(new_animals=[row])
    token = notice.value.confirmation
    other = make_user("other-cs", "client_services")
    with pytest.raises(DuplicateIdentifier):
        receive(actor=other, new_animals=[{**row, "confirmation": token}], confirm_duplicates=True)
    # Another animal now holds it too: the notice shown no longer says what holds.
    twin = Animal.objects.create(number="AN-000960", client=clinic, species=dog)
    twin.identifiers.create(scheme="microchip", value="985 112 000 000 888")
    with pytest.raises(DuplicateIdentifier) as fresh:
        receive(new_animals=[{**row, "confirmation": token}], confirm_duplicates=True)
    assert read_confirmation(fresh.value.confirmation) != read_confirmation(token)
    assert not Accession.objects.exists()


def test_each_new_animal_gets_its_own_notice(receive, rex, cow, farm, dog, cattle):
    rex.identifiers.create(scheme="microchip", value="985112000000888")
    cow.identifiers.create(scheme="ear_tag", value="Barn 9")
    rows = [
        {"client_id": rex.client_id, "species": dog, "name": "Plain"},
        {"client_id": farm.pk, "species": cattle, "identifiers": [("ear_tag", "barn 9")]},
        {
            "client_id": rex.client_id,
            "species": dog,
            "identifiers": [("microchip", "985112000000888")],
        },
    ]
    with pytest.raises(DuplicateIdentifier) as first:
        receive(owner=farm, new_animals=rows)
    assert first.value.index == 1
    rows[1]["confirmation"] = first.value.confirmation
    with pytest.raises(DuplicateIdentifier) as second:
        receive(owner=farm, new_animals=rows, confirm_duplicates=True)
    assert second.value.index == 2
    rows[2]["confirmation"] = second.value.confirmation
    accession = receive(owner=farm, new_animals=rows, confirm_duplicates=True)
    assert accession.subjects.count() == 3


def test_two_new_animals_with_the_same_identifier_are_refused(receive, clinic, dog):
    from accessions.services import NewAnimalError

    rows = [
        {"client_id": clinic.pk, "species": dog, "identifiers": [("ear_tag", "Pen 4")]},
        {"client_id": clinic.pk, "species": dog, "identifiers": [("ear_tag", "PEN-4")]},
    ]
    with pytest.raises(NewAnimalError) as refused:
        receive(new_animals=rows)
    assert refused.value.index == 1 and "identifier_value" in refused.value.message_dict
    assert not Animal.objects.exists()


@pytest.mark.parametrize(
    ("details", "field"),
    [
        ({"collected_on": None}, "collected_on"),
        ({"route": ""}, "route"),
        ({"route": "pigeon"}, "route"),
        ({"purpose": "curiosity"}, "purpose"),
        ({"priority": "urgent"}, "priority"),
        ({"veterinarian_licence": "SYN-1"}, "veterinarian_licence"),
        ({"history": "x" * 4001}, "history"),
    ],
)
def test_details_are_checked(receive, rex, details, field):
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], **details)
    assert field in caught.value.message_dict


def test_dates_in_the_future_or_out_of_order_are_refused(receive, rex, today):
    tomorrow = today + datetime.timedelta(days=1)
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], collected_on=tomorrow)
    assert "collected_on" in caught.value.message_dict
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], received_at=timezone.now() + datetime.timedelta(hours=1))
    assert "received_at" in caught.value.message_dict
    with pytest.raises(ValidationError) as caught:
        receive(
            animals=[rex.pk],
            collected_on=datetime.date(2026, 3, 2),
            received_at=_at(2026, 3, 1),
        )
    assert "collected_on" in caught.value.message_dict


def test_an_owner_organization_and_an_owner_name_together_are_refused(receive, rex, farm):
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], owner=farm, owner_name="Sam Example")
    assert "owner_name" in caught.value.message_dict


def test_the_submitter_as_owner_means_no_owner_organization(receive, rex, clinic):
    assert receive(animals=[rex.pk], owner=clinic).owner is None


def test_site_and_veterinarian_are_the_submitters_and_active(receive, rex, other, site, vet):
    foreign_site = ClientSite.objects.create(client=other, name="Elsewhere")
    foreign_vet = ClientContact.objects.create(client=other, name="Synthetic Other", phone="1")
    for details, field in (
        ({"submitter_site": foreign_site}, "submitter_site"),
        ({"veterinarian": foreign_vet}, "veterinarian"),
    ):
        with pytest.raises(ValidationError) as caught:
            receive(animals=[rex.pk], **details)
        assert field in caught.value.message_dict
    ClientSite.objects.filter(pk=site.pk).update(is_active=False)
    ClientContact.objects.filter(pk=vet.pk).update(is_active=False)
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], submitter_site=site, veterinarian=vet)
    assert {"submitter_site", "veterinarian"} <= set(caught.value.message_dict)


def test_inactive_organizations_are_refused(receive, rex, clinic, farm):
    Client.objects.filter(pk=farm.pk).update(is_active=False)
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk], bill_to=farm)
    assert "bill_to" in caught.value.message_dict
    Client.objects.filter(pk=clinic.pk).update(is_active=False)
    with pytest.raises(ValidationError) as caught:
        receive(animals=[rex.pk])
    assert "submitter" in caught.value.message_dict


def test_the_receiver_is_an_active_staff_account(make_user, receive, rex, clinic):
    for receiver in (make_user("portal", client=clinic), make_user("norole")):
        with pytest.raises(ValidationError) as caught:
            receive(animals=[rex.pk], received_by=receiver)
        assert "received_by" in caught.value.message_dict
    tech = make_user("tech", "technologist")
    assert receive(animals=[rex.pk], received_by=tech).received_by == tech


def test_the_receipt_is_audited_without_the_licence_or_the_owners_name(receive, rex, vet):
    accession = receive(
        animals=[rex.pk], veterinarian=vet, veterinarian_licence="SYN-LIC-77", owner_name="Pat Q"
    )
    (event,) = events("accession.received")
    assert event.object_id == str(accession.pk) and event.actor.username == "cs"
    assert event.after["number"] == accession.number and event.after["animals"] == [rex.number]
    assert event.after["veterinarian_licence_given"] and event.after["owner_name_given"]
    assert "SYN-LIC-77" not in payload(event) and "Pat Q" not in payload(event)


# --- Correcting ---------------------------------------------------------------------------------


def _at(year, month, day, hour=9):
    return timezone.make_aware(datetime.datetime(year, month, day, hour))


def test_a_correction_changes_details_with_a_reason_and_keeps_the_first_value(cs, receive, rex):
    accession = receive(animals=[rex.pk], client_reference="REF-1")
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=1,
        reason="Typed wrongly",
        client_reference="REF-2",
    )
    assert corrected.client_reference == "REF-2" and corrected.revision == 2
    (event,) = events("accession.corrected")
    assert event.reason == "Typed wrongly"
    assert (event.before["client_reference"], event.after["client_reference"]) == (
        "REF-1",
        "REF-2",
    )


def test_a_correction_records_that_personal_details_changed_not_their_values(cs, receive, rex, vet):
    accession = receive(
        animals=[rex.pk], veterinarian=vet, veterinarian_licence="SYN-OLD", owner_name="Old Name"
    )
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=1,
        reason="Form reread",
        veterinarian_licence="SYN-NEW",
        owner_name="New Name",
    )
    (event,) = events("accession.corrected")
    assert event.after["veterinarian_licence_changed"] and event.after["owner_name_changed"]
    for value in ("SYN-OLD", "SYN-NEW", "Old Name", "New Name"):
        assert value not in payload(event)


@pytest.mark.parametrize("reason", ["", "   "])
def test_a_correction_needs_a_reason(cs, receive, rex, reason):
    accession = receive(animals=[rex.pk])
    with pytest.raises(ValidationError) as caught:
        correct_accession(
            actor=cs, accession_id=accession.pk, expected_revision=1, reason=reason, route="mail"
        )
    assert "reason" in caught.value.message_dict


def test_a_correction_that_changes_nothing_or_a_stale_one_is_refused(cs, receive, rex):
    accession = receive(animals=[rex.pk])
    with pytest.raises(ValidationError, match="Change at least one"):
        correct_accession(
            actor=cs, accession_id=accession.pk, expected_revision=1, reason="x", route="courier"
        )
    correct_accession(
        actor=cs, accession_id=accession.pk, expected_revision=1, reason="x", route="mail"
    )
    with pytest.raises(ValidationError) as caught:
        correct_accession(
            actor=cs, accession_id=accession.pk, expected_revision=1, reason="x", route="courier"
        )
    assert caught.value.messages == [ACCESSION_CHANGED]


@pytest.mark.parametrize("role", NOT_RECEIVERS)
def test_other_roles_cannot_correct_or_cancel(make_user, receive, rex, role):
    accession = receive(animals=[rex.pk])
    actor = make_user(role, role)
    with pytest.raises(PermissionDenied):
        correct_accession(
            actor=actor, accession_id=accession.pk, expected_revision=1, reason="x", route="mail"
        )
    with pytest.raises(PermissionDenied):
        cancel_accession(actor=actor, accession_id=accession.pk, expected_revision=1, reason="x")
    accession.refresh_from_db()
    assert accession.revision == 1 and accession.status == "received"


def test_the_submitter_and_number_are_not_correctable(cs, receive, rex, other):
    accession = receive(animals=[rex.pk])
    with pytest.raises(ValidationError, match="Change at least one"):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=1,
            reason="x",
            submitter=other,
            number="26-999999",
        )


def test_a_corrected_collection_date_moves_each_animals_age(cs, receive, rex):
    accession = receive(
        animals=[rex.pk], collected_on=datetime.date(2026, 1, 1), received_at=_at(2026, 1, 20)
    )
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=1,
        reason="Collection date misread",
        collected_on=datetime.date(2026, 1, 15),
    )
    subject = accession.subjects.get()
    assert subject.age_days == Decimal(2192 + 14)
    assert events("accession.corrected")[0].after["ages_moved_by_days"] == 14


def test_a_corrected_collection_date_before_an_animals_birth_is_refused(cs, receive, rex):
    accession = receive(animals=[rex.pk])
    with pytest.raises(ValidationError) as caught:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=1,
            reason="x",
            collected_on=datetime.date(2019, 6, 1),
        )
    assert "collected_on" in caught.value.message_dict


def test_the_owner_organization_stays_while_its_animals_are_on_the_accession(
    cs, receive, rex, cow, farm, other
):
    accession = receive(animals=[rex.pk, cow.pk], owner=farm)
    with pytest.raises(ValidationError) as caught:
        correct_accession(
            actor=cs, accession_id=accession.pk, expected_revision=1, reason="x", owner=other
        )
    assert "owner" in caught.value.message_dict
    plain = receive(animals=[rex.pk])
    corrected = correct_accession(
        actor=cs, accession_id=plain.pk, expected_revision=1, reason="Owner known", owner=farm
    )
    assert corrected.owner == farm


def test_a_retired_site_stays_on_a_correction_of_something_else(cs, receive, rex, site):
    accession = receive(animals=[rex.pk], submitter_site=site)
    ClientSite.objects.filter(pk=site.pk).update(is_active=False)
    corrected = correct_accession(
        actor=cs, accession_id=accession.pk, expected_revision=1, reason="x", route="mail"
    )
    assert corrected.submitter_site == site


# --- Cancelling ---------------------------------------------------------------------------------


def test_cancelling_keeps_the_number_and_records_who_when_and_why(cs, receive, rex):
    accession = receive(animals=[rex.pk])
    cancelled = cancel_accession(
        actor=cs, accession_id=accession.pk, expected_revision=1, reason="  Received twice  "
    )
    cancelled.refresh_from_db()
    assert cancelled.status == "cancelled" and cancelled.cancel_reason == "Received twice"
    assert cancelled.cancelled_by == cs and cancelled.cancelled_at is not None
    assert cancelled.number == accession.number and cancelled.revision == 2
    (event,) = events("accession.cancelled")
    assert event.reason == "Received twice" and event.after["status"] == "cancelled"


def test_a_cancelled_accession_is_not_cancelled_again_or_corrected(cs, receive, rex):
    accession = receive(animals=[rex.pk])
    cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason="x")
    with pytest.raises(ValidationError, match="already cancelled"):
        cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=2, reason="x")
    with pytest.raises(ValidationError, match="is cancelled"):
        correct_accession(
            actor=cs, accession_id=accession.pk, expected_revision=2, reason="x", route="mail"
        )


def test_cancelling_needs_a_reason_and_the_current_revision(cs, receive, rex):
    accession = receive(animals=[rex.pk])
    with pytest.raises(ValidationError):
        cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=1, reason=" ")
    with pytest.raises(ValidationError) as caught:
        cancel_accession(actor=cs, accession_id=accession.pk, expected_revision=7, reason="x")
    assert caught.value.messages == [ACCESSION_CHANGED]


# --- The number prefix --------------------------------------------------------------------------


def test_an_administrator_sets_the_prefix_and_new_numbers_take_it(make_user, receive, rex):
    admin = make_user("adm", "admin")
    before = receive(animals=[rex.pk])
    settings_row = update_numbering(
        actor=admin, expected_revision=1, number_prefix=" vd ", reason="Laboratory's format"
    )
    assert settings_row.number_prefix == "VD" and settings_row.revision == 2
    after = receive(animals=[rex.pk])
    assert after.number == f"VD{after.year % 100:02d}-000002"
    before.refresh_from_db()
    assert not before.number.startswith("VD")
    (event,) = events("accession_numbering.updated")
    assert (event.before, event.after) == ({"number_prefix": ""}, {"number_prefix": "VD"})


@pytest.mark.parametrize("prefix", ["ABCDE", "V1", "V-D", "ÄB"])
def test_a_prefix_is_up_to_four_letters(make_user, prefix):
    with pytest.raises(ValidationError) as caught:
        update_numbering(
            actor=make_user("adm", "admin"), expected_revision=1, number_prefix=prefix, reason="x"
        )
    assert "number_prefix" in caught.value.message_dict


def test_only_an_administrator_sets_the_prefix(make_user):
    for role in ("supervisor", "client_services", "technologist"):
        with pytest.raises(PermissionDenied):
            update_numbering(
                actor=make_user(role, role), expected_revision=1, number_prefix="VD", reason="x"
            )


def test_a_stale_or_empty_prefix_change_is_refused(make_user):
    admin = make_user("adm", "admin")
    update_numbering(actor=admin, expected_revision=1, number_prefix="VD", reason="x")
    with pytest.raises(ValidationError, match="numbering changed"):
        update_numbering(actor=admin, expected_revision=1, number_prefix="LAB", reason="x")
    with pytest.raises(ValidationError, match="Change at least one"):
        update_numbering(actor=admin, expected_revision=2, number_prefix="vd", reason="x")
    with pytest.raises(ValidationError):
        update_numbering(actor=admin, expected_revision=2, number_prefix="", reason=" ")
    cleared = update_numbering(actor=admin, expected_revision=2, number_prefix="", reason="x")
    assert cleared.number_prefix == ""


# --- Reads for later items ----------------------------------------------------------------------


def test_accession_subjects_lists_the_animals_in_order(receive, rex, cow, farm):
    from accessions.selectors import accession_subjects

    accession = receive(animals=[cow.pk, rex.pk], owner=farm)
    subjects = list(accession_subjects(accession))
    assert [s.animal for s in subjects] == [cow, rex]
    assert all(isinstance(s, Subject) for s in subjects)
