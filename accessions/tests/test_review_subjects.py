import datetime
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from accessions.models import Accession, Subject
from accessions.services import (
    ANIMAL_NOT_OFFERED,
    COLLECTED_AFTER_RECEIPT,
    INACTIVE_ORGANIZATION,
    NO_CHANGE,
    OWNER_KEEPS_ANIMALS,
    correct_accession,
)
from animals.models import Animal
from animals.services import update_animal
from clients.models import Client
from core.models import AuditEvent

from .test_views import CHIP_SPACED, correct_data, minute, receive_data, receive_url, row

pytestmark = pytest.mark.django_db

COLLECTED_ON = datetime.date(2026, 1, 10)
RECEIVED_AT = datetime.datetime(2026, 1, 20, 16, 30, 47, 123456, tzinfo=datetime.UTC)


def test_collection_correction_moves_copied_ages_after_the_animals_change(
    cs, receive, rex, clinic, dog, cattle
):
    estimate = Animal.objects.create(
        client=clinic,
        number="AN-000953",
        species=dog,
        breed_text="Synthetic cross",
        sex="female",
        estimated_age_value=Decimal("2.40"),
        estimated_age_unit="months",
        estimated_age_given_on=datetime.date(2026, 1, 12),
    )
    accession = receive(
        animals=[estimate.pk, rex.pk, estimate.pk, rex.pk],
        collected_on=COLLECTED_ON,
        received_at=RECEIVED_AT,
    )
    subjects = accession.subjects.order_by("sequence")
    assert list(subjects.values_list("sequence", "animal_id")) == [(1, estimate.pk), (2, rex.pk)]
    assert list(subjects.values_list("age_days", "age_estimated", "age_text")) == [
        (Decimal("71.05"), True, "about 2 months"),
        (Decimal("2201"), False, "6 years"),
    ]

    update_animal(
        actor=cs,
        animal_id=estimate.pk,
        expected_revision=estimate.revision,
        reason="Revised estimate and breed",
        estimated_age_value=Decimal("9.00"),
        breed_text="Different cross",
        is_active=False,
    )
    update_animal(
        actor=cs,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Corrected animal registration",
        species=cattle,
        breed=None,
        sex="female",
        birth_date=datetime.date(2025, 1, 1),
    )
    corrected_date = datetime.date(2026, 1, 2)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Corrected collection date",
        collected_on=corrected_date,
    )

    copied_estimate, copied_birth_date = subjects
    assert copied_estimate.species_id == dog.pk
    assert (copied_estimate.breed_text, copied_estimate.sex) == ("Synthetic cross", "female")
    assert (copied_estimate.age_days, copied_estimate.age_estimated, copied_estimate.age_text) == (
        Decimal("63.05"),
        True,
        "about 2 months",
    )
    assert (copied_birth_date.species_id, copied_birth_date.breed_id, copied_birth_date.sex) == (
        dog.pk,
        rex.breed_id,
        "male_castrated",
    )
    assert (
        copied_birth_date.age_days,
        copied_birth_date.age_estimated,
        copied_birth_date.age_text,
    ) == (
        Decimal("2193"),
        False,
        "6 years",
    )
    receipt = AuditEvent.objects.get(action="accession.received")
    assert receipt.after["animals"] == [estimate.number, rex.number]
    assert receipt.after["collected_on"] == COLLECTED_ON.isoformat()
    correction = AuditEvent.objects.get(action="accession.corrected")
    assert correction.before["collected_on"] == COLLECTED_ON.isoformat()
    assert correction.after["collected_on"] == corrected_date.isoformat()
    assert correction.after["ages_moved_by_days"] == -8


def test_fractional_month_estimate_keeps_every_decimal_place(receive, clinic, dog):
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000954",
        species=dog,
        estimated_age_value=Decimal("3.21"),
        estimated_age_unit="months",
        estimated_age_given_on=COLLECTED_ON,
    )
    accession = receive(animals=[animal.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)

    subject = accession.subjects.get()
    assert subject.age_estimated and subject.age_text == "about 3 months"
    assert subject.age_days == Decimal("97.704375")


def test_collection_correction_can_restore_a_previously_copied_estimate(cs, receive, clinic, dog):
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000955",
        species=dog,
        estimated_age_value=Decimal("4"),
        estimated_age_unit="days",
        estimated_age_given_on=COLLECTED_ON,
    )
    accession = receive(animals=[animal.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    assert accession.subjects.get().age_days == Decimal("4")
    correction = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Earlier collection date from the submission form",
        collected_on=datetime.date(2026, 1, 5),
    )
    assert correction.subjects.get().age is None

    restored = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=correction.revision,
        reason="Confirmed collection date with the submitter",
        collected_on=datetime.date(2026, 1, 12),
    )
    subject = restored.subjects.get()
    assert (subject.age_days, subject.age_estimated, subject.age_text) == (
        Decimal("6"),
        True,
        "about 6 days",
    )


def test_collection_correction_can_make_an_initially_unavailable_estimate_known(
    cs, receive, clinic, dog
):
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000956",
        species=dog,
        estimated_age_value=Decimal("4"),
        estimated_age_unit="days",
        estimated_age_given_on=datetime.date(2026, 1, 15),
    )
    accession = receive(animals=[animal.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    assert accession.subjects.get().age is None

    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Confirmed collection date with the submitter",
        collected_on=datetime.date(2026, 1, 12),
    )
    subject = corrected.subjects.get()
    assert (subject.age_days, subject.age_estimated, subject.age_text) == (
        Decimal("1"),
        True,
        "about 1 day",
    )


def test_collection_correction_checks_the_birth_date_copied_at_receipt(cs, receive, rex):
    accession = receive(animals=[rex.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    update_animal(
        actor=cs,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Updated date of birth on the animal record",
        birth_date=datetime.date(2026, 1, 8),
    )

    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Confirmed collection date with the submitter",
        collected_on=datetime.date(2026, 1, 5),
    )
    assert corrected.subjects.get().age_days == Decimal("2196")


def test_an_earlier_live_birth_date_does_not_allow_collection_before_the_copied_birth_date(
    cs, receive, rex
):
    accession = receive(animals=[rex.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    update_animal(
        actor=cs,
        animal_id=rex.pk,
        expected_revision=rex.revision,
        reason="Updated date of birth on the animal record",
        birth_date=datetime.date(2019, 1, 1),
    )

    with pytest.raises(ValidationError) as refused:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Reviewed collection date",
            collected_on=datetime.date(2019, 12, 31),
        )
    assert "born on 2020-01-01" in refused.value.message_dict["collected_on"][0]
    accession.refresh_from_db()
    assert (accession.collected_on, accession.revision) == (COLLECTED_ON, 1)
    assert accession.subjects.get().age_days == Decimal("2201")
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_inline_animal_uses_the_collection_date_and_accession_owner_name(
    client, cs, clinic, farm, dog
):
    client.force_login(cs)
    data = receive_data(
        cs,
        clinic,
        RECEIVED_AT,
        collected_on=COLLECTED_ON.isoformat(),
        owner_name="Morgan Synthetic",
        **{"animal-TOTAL_FORMS": "1"},
        **row(
            0,
            name="Juniper",
            species=dog.pk,
            sex="female",
            estimated_age_value="2.40",
            estimated_age_unit="months",
            identifier_scheme="microchip",
            identifier_value=CHIP_SPACED,
            client=farm.pk,
            owner_name="Unlisted Name",
            estimated_age_given_on="2026-01-15",
            markings="Unlisted markings",
        ),
    )
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 302

    subject = Subject.objects.select_related("animal").get()
    animal = subject.animal
    assert (animal.client_id, animal.owner_name, animal.markings) == (
        clinic.pk,
        "Morgan Synthetic",
        "",
    )
    assert animal.estimated_age_given_on == COLLECTED_ON
    assert (subject.age_days, subject.age_estimated, subject.age_text) == (
        Decimal("73.05"),
        True,
        "about 2 months",
    )
    assert animal.identifiers.values_list("scheme", "value").get() == ("microchip", CHIP_SPACED)


def test_owner_inactive_since_selection_is_refused_by_form_and_receipt_service(
    client, cs, receive, clinic, farm, cow
):
    client.force_login(cs)
    url = receive_url(clinic, owner=farm.pk)
    assert client.get(url).context["form"].fields["animals"].queryset.filter(pk=cow.pk).exists()
    Client.objects.filter(pk=farm.pk).update(is_active=False)

    response = client.post(url, receive_data(cs, clinic, RECEIVED_AT, animals=[cow.pk]))
    assert response.status_code == 200
    assert "owner" in response.context["form"].errors
    with pytest.raises(ValidationError) as refused:
        receive(animals=[cow.pk], owner=farm)
    assert refused.value.message_dict == {"owner": [INACTIVE_ORGANIZATION]}
    assert not Accession.objects.exists()
    assert not AuditEvent.objects.filter(action="accession.received").exists()


def test_correction_keeps_an_inactive_owner_but_cannot_replace_it_with_attached_animals(
    client, cs, receive, rex, cow, farm, other
):
    accession = receive(animals=[rex.pk, cow.pk], owner=farm)
    Client.objects.filter(pk=farm.pk).update(is_active=False)
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])

    changed = client.post(url, correct_data(accession, owner=other.pk, animals=[rex.pk]))
    assert changed.status_code == 200
    assert changed.context["form"].errors["owner"] == [OWNER_KEEPS_ANIMALS]
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()
    accession.refresh_from_db()
    assert (accession.owner_id, accession.revision) == (farm.pk, 1)

    kept = client.post(url, correct_data(accession, client_reference="SYN-CORRECTION"))
    assert kept.status_code == 302
    accession.refresh_from_db()
    assert (accession.owner_id, accession.revision) == (farm.pk, 2)
    assert list(accession.subjects.order_by("sequence").values_list("animal_id", flat=True)) == [
        rex.pk,
        cow.pk,
    ]


@pytest.mark.parametrize("inactive", [False, True], ids=["outside-scope", "inactive"])
def test_receipt_form_and_service_reject_an_unoffered_animal(
    client, cs, receive, clinic, farm, cow, inactive
):
    owner = farm if inactive else None
    if inactive:
        Animal.objects.filter(pk=cow.pk).update(is_active=False)
    client.force_login(cs)
    url = receive_url(clinic, **({"owner": farm.pk} if owner else {}))
    response = client.post(url, receive_data(cs, clinic, RECEIVED_AT, animals=[cow.pk]))
    assert response.status_code == 200
    assert "animals" in response.context["form"].errors
    with pytest.raises(ValidationError) as refused:
        receive(animals=[cow.pk], owner=owner)
    assert refused.value.message_dict == {"animals": [ANIMAL_NOT_OFFERED]}
    assert not Accession.objects.exists()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("collected_on", "2026-02-30"),
        ("received_at", "2026-01-20T25:00"),
        ("collected_on", "2026-01-21"),
    ],
)
def test_correction_rejects_invalid_or_out_of_order_dates(client, cs, receive, rex, field, value):
    accession = receive(animals=[rex.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    client.force_login(cs)
    response = client.post(
        reverse("accessions:correct", args=[accession.pk]),
        correct_data(accession, **{field: value}),
    )
    assert response.status_code == 200
    errors = response.context["form"].errors
    assert field in errors
    if value == "2026-01-21":
        assert errors[field] == [COLLECTED_AFTER_RECEIPT]
    accession.refresh_from_db()
    assert (accession.collected_on, accession.received_at, accession.revision) == (
        COLLECTED_ON,
        RECEIVED_AT,
        1,
    )
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_future_correction_dates_are_refused_by_service(cs, receive, rex, today):
    accession = receive(animals=[rex.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    tomorrow = today + datetime.timedelta(days=1)
    with pytest.raises(ValidationError) as refused:
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Check dates",
            collected_on=tomorrow,
            received_at=RECEIVED_AT + (tomorrow - COLLECTED_ON),
        )
    assert set(refused.value.message_dict) == {"collected_on", "received_at"}
    accession.refresh_from_db()
    assert accession.revision == 1
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


def test_minute_precision_correction_preserves_seconds_and_ignores_unexpected_fields(
    client, cs, receive, rex, cow, other
):
    accession = receive(animals=[rex.pk], collected_on=COLLECTED_ON, received_at=RECEIVED_AT)
    client.force_login(cs)
    url = reverse("accessions:correct", args=[accession.pk])
    form = client.get(url).context["form"]
    assert f'value="{minute(RECEIVED_AT)}"' in str(form["received_at"])
    unexpected = {"number": "26-999999", "submitter": other.pk, "animals": [cow.pk]}

    no_op = client.post(url, correct_data(accession, **unexpected))
    assert no_op.status_code == 200
    bound_form = no_op.context["form"]
    assert bound_form.is_bound
    assert f'value="{minute(RECEIVED_AT)}"' in str(bound_form["received_at"])
    assert bound_form.cleaned_data["received_at"] == RECEIVED_AT
    assert bound_form.non_field_errors() == [NO_CHANGE]
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()

    changed = client.post(url, correct_data(accession, **unexpected, client_reference="SYN-NEW"))
    assert changed.status_code == 302
    saved = Accession.objects.get(pk=accession.pk)
    assert (saved.client_reference, saved.revision) == ("SYN-NEW", 2)
    assert (saved.number, saved.submitter_id, saved.received_at) == (
        accession.number,
        accession.submitter_id,
        RECEIVED_AT,
    )
    assert saved.subjects.get().animal_id == rex.pk
    audit = AuditEvent.objects.get(action="accession.corrected")
    assert audit.before["received_at"] == audit.after["received_at"]


def test_service_only_corrects_supported_fields(cs, receive, rex, cow, other):
    accession = receive(animals=[rex.pk])
    corrected = correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Corrected the route",
        route="mail",
        animals=[cow.pk],
        submitter=other,
        number="26-999999",
    )
    assert (corrected.route, corrected.revision) == ("mail", 2)
    assert (corrected.submitter_id, corrected.number) == (accession.submitter_id, accession.number)
    assert corrected.subjects.get().animal_id == rex.pk
