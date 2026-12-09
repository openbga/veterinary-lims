import datetime as dt
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.models import Accession
from accessions.services import correct_accession
from animals.models import Animal
from animals.services import update_animal
from core.models import AuditEvent

from .test_views import correct_data, receive_data, receive_url, row

pytestmark = pytest.mark.django_db

START = dt.date(2026, 1, 10)
RECEIVED_AT = dt.datetime(2026, 1, 25, 16, tzinfo=dt.UTC)
DAY = dt.timedelta(days=1)


def move_date(actor, accession, collected_on):
    return correct_accession(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Verified collection date",
        collected_on=collected_on,
    )


@pytest.mark.parametrize("initial_offset", [-1, 0, 1], ids=["before", "onto", "after"])
def test_estimated_age_crosses_its_start_even_after_the_live_basis_changes(
    cs, receive, clinic, dog, initial_offset
):
    given_on = START + 7 * DAY
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000951",
        species=dog,
        estimated_age_value=Decimal("7"),
        estimated_age_unit="days",
        estimated_age_given_on=given_on,
    )
    result = receive(
        animals=[animal.pk], collected_on=START + initial_offset * DAY, received_at=RECEIVED_AT
    )
    subject = result.subjects.get()
    update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=animal.revision,
        reason="Registration supplied a birth date",
        birth_date=START + 5 * DAY,
        estimated_age_value=None,
        estimated_age_unit="",
        estimated_age_given_on=None,
        is_active=False,
    )

    expected = {
        -1: (None, False, ""),
        0: (Decimal("0"), True, "about 0 days"),
        1: (Decimal("1"), True, "about 1 day"),
    }
    for offset in (initial_offset, 1, -1, 0, 1, initial_offset):
        day = START + offset * DAY
        if day != result.collected_on:
            result = move_date(cs, result, day)
        subject.refresh_from_db()
        assert result.collected_on == day
        assert (subject.age_days, subject.age_estimated, subject.age_text) == expected[offset]
        assert (
            subject.birth_date,
            subject.estimated_age_value,
            subject.estimated_age_unit,
            subject.estimated_age_given_on,
        ) == (None, Decimal("7"), "days", given_on)


@pytest.mark.parametrize("edited_birth", [START - DAY, START + 3 * DAY], ids=["earlier", "later"])
def test_birth_date_validation_and_age_use_the_frozen_subject(cs, receive, rex, edited_birth):
    Animal.objects.filter(pk=rex.pk).update(birth_date=START)
    end = START + 3 * DAY
    result = receive(animals=[rex.pk], collected_on=end, received_at=RECEIVED_AT)
    subject = result.subjects.get()
    assert (subject.age_days, subject.age_estimated, subject.age_text) == (
        Decimal("3"),
        False,
        "3 days",
    )
    update_animal(
        actor=cs,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Updated registration",
        birth_date=edited_birth,
        is_active=False,
    )

    result = move_date(cs, result, START)
    subject.refresh_from_db()
    assert (subject.age_days, subject.age_estimated, subject.age_text) == (
        Decimal("0"),
        False,
        "0 days",
    )
    assert subject.birth_date == START

    with pytest.raises(ValidationError) as refused:
        move_date(cs, result, START - DAY)
    assert f"was born on {START.isoformat()}" in refused.value.message_dict["collected_on"][0]
    result.refresh_from_db()
    subject.refresh_from_db()
    assert (result.collected_on, result.revision, subject.age_days) == (START, 2, Decimal("0"))
    assert AuditEvent.objects.filter(action="accession.corrected").count() == 1

    result = move_date(cs, result, end)
    subject.refresh_from_db()
    assert (result.collected_on, subject.age_days, subject.age_text) == (
        end,
        Decimal("3"),
        "3 days",
    )


def test_rejected_birth_date_correction_leaves_other_subjects_unchanged(
    cs, receive, rex, clinic, dog
):
    Animal.objects.filter(pk=rex.pk).update(birth_date=START)
    estimated = Animal.objects.create(
        client=clinic,
        number="AN-000952",
        species=dog,
        estimated_age_value=Decimal("3.21"),
        estimated_age_unit="months",
        estimated_age_given_on=START,
    )
    result = receive(animals=[estimated.pk, rex.pk], collected_on=START, received_at=RECEIVED_AT)
    subjects = result.subjects.order_by("sequence")
    with pytest.raises(ValidationError, match=rex.number):
        move_date(cs, result, START - DAY)

    result.refresh_from_db()
    assert (result.collected_on, result.revision) == (START, 1)
    assert list(subjects.values_list("animal_id", "age_days")) == [
        (estimated.pk, Decimal("97.704375")),
        (rex.pk, Decimal("0")),
    ]
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_missing_age_at_receipt_stays_missing_after_a_live_birth_date_is_added(
    cs, receive, clinic, dog
):
    animal = Animal.objects.create(client=clinic, number="AN-000953", species=dog)
    result = receive(animals=[animal.pk], collected_on=START, received_at=RECEIVED_AT)
    assert result.subjects.get().age is None
    update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=animal.revision,
        reason="Birth date became available",
        birth_date=START + 4 * DAY,
    )

    result = move_date(cs, result, START + DAY)
    subject = result.subjects.get()
    assert subject.birth_date is None and subject.estimated_age_value is None
    assert (subject.age_days, subject.age_estimated, subject.age_text) == (None, False, "")


@pytest.mark.parametrize(
    ("value", "unit", "days"),
    [
        ("0.01", "days", "0.01"),
        ("0.01", "weeks", "0.07"),
        ("0.01", "months", "0.304375"),
        ("0.01", "years", "3.6525"),
        ("9999.99", "months", "304374.695625"),
    ],
)
def test_age_precision_survives_a_round_trip_through_corrected_dates(
    cs, receive, clinic, dog, value, unit, days
):
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000954",
        species=dog,
        estimated_age_value=Decimal(value),
        estimated_age_unit=unit,
        estimated_age_given_on=START,
    )
    result = receive(animals=[animal.pk], collected_on=START + DAY, received_at=RECEIVED_AT)
    subject = result.subjects.get()
    for offset in (1, 3, 0, 1):
        day = START + offset * DAY
        if day != result.collected_on:
            result = move_date(cs, result, day)
        subject.refresh_from_db()
        assert (subject.age_days, subject.age_estimated) == (Decimal(days) + offset, True)
        assert (
            subject.estimated_age_value,
            subject.estimated_age_unit,
            subject.estimated_age_given_on,
        ) == (Decimal(value), unit, START)


def test_inline_receipt_and_correction_pages_use_both_age_bases(client, cs, clinic, dog):
    client.force_login(cs)
    received = client.post(
        receive_url(clinic),
        receive_data(
            cs,
            clinic,
            RECEIVED_AT,
            collected_on=START.isoformat(),
            owner_name="Jordan Synthetic",
            **{"animal-TOTAL_FORMS": "2"},
            **row(0, name="Ash", species=dog.pk, sex="female", birth_date=START.isoformat()),
            **row(
                1,
                name="Birch",
                species=dog.pk,
                sex="male",
                estimated_age_value="0.01",
                estimated_age_unit="months",
                estimated_age_given_on=(START + 2 * DAY).isoformat(),
                owner_name="Other Synthetic Name",
            ),
        ),
    )
    assert received.status_code == 302
    accession = Accession.objects.get()
    birth, estimate = accession.subjects.select_related("animal").order_by("sequence")
    assert birth.birth_date == START and birth.age_days == Decimal("0")
    assert estimate.age_days == Decimal("0.304375") and estimate.age_estimated
    assert estimate.estimated_age_given_on == estimate.animal.estimated_age_given_on == START
    assert birth.animal.owner_name == estimate.animal.owner_name == "Jordan Synthetic"

    response = client.post(
        reverse("accessions:correct", args=[accession.pk]),
        correct_data(accession, collected_on=(START + DAY).isoformat()),
        follow=True,
    )
    assert response.redirect_chain == [(received["Location"], 302)]
    subjects = response.context["subjects"]
    assert [(subject.age_days, subject.age_text) for subject in subjects] == [
        (Decimal("1"), "1 day"),
        (Decimal("1.304375"), "about 1 day"),
    ]
    assert (
        response.context["history"][-1]["detail"]
        == "Each animal's age at collection moved by 1 day."
    )
