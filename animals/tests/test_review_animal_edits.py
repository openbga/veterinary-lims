"""Decisions made from a previous rendering of an animal or identifier form."""

from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from animals.services import add_identifier, create_animal
from animals.tests.confirming import confirmed as confirming
from animals.tests.test_animal_views import edit_data
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def test_different_decimal_spelling_is_no_change(client, keeper, clinic, dog):
    animal = create_animal(
        actor=keeper,
        client_id=clinic.pk,
        species=dog,
        estimated_age_value=Decimal("2.00"),
        estimated_age_unit="weeks",
        estimated_age_given_on=date(2025, 6, 1),
    )
    client.force_login(keeper)
    data = edit_data(
        animal,
        estimated_age_value="2",
        estimated_age_given_on="2025-06-01",
        estimated_age_unit="weeks",
    )
    response = client.post(reverse("animal:edit", args=[animal.pk]), data)
    animal.refresh_from_db()
    assert (response.status_code, animal.revision) == (200, 1)
    assert "Change at least one detail" in response.content.decode()
    assert not AuditEvent.objects.filter(action="animal.updated").exists()


def test_duplicate_confirmation_applies_to_animals_the_person_saw(client, keeper, clinic, dog):
    original, target, additional = [
        create_animal(actor=keeper, client_id=clinic.pk, species=dog, name=name)
        for name in ["Original", "Target", "Additional"]
    ]
    add_identifier(actor=keeper, animal_id=original.pk, scheme="ear_tag", value="T 09")
    client.force_login(keeper)
    url = reverse("animal:identifier-add", args=[target.pk])
    data = {"scheme": "ear_tag", "value": "t09"}
    first = client.post(url, data)
    assert first.status_code == 200 and original.number in first.content.decode()
    assert additional.number not in first.content.decode()
    confirming(
        lambda **c: add_identifier(
            actor=keeper, animal_id=additional.pk, scheme="ear_tag", value="t 09", **c
        )
    )
    # Submit the form actually offered, including its hidden fields.
    form = first.context["form"]
    hidden = {field.name: field.value() for field in form.hidden_fields()}
    again = client.post(url, {**data, **hidden, "confirm_duplicates": "on"})
    confirmed = list(
        AuditEvent.objects.filter(
            action="animal_identifier.added",
            object_id__in=[str(pk) for pk in target.identifiers.values_list("pk", flat=True)],
        ).values_list("after__confirmed_duplicate_of", flat=True)
    )
    assert (again.status_code, confirmed) == (200, [])
    assert additional.number in again.content.decode()


def test_non_ascii_tag_letters_distinguish_patients(keeper, clinic, dog):
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    for value in ["Ø 17", "Æ 17"]:
        add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value=value)
    assert set(animal.identifiers.values_list("value", flat=True)) == {"Ø 17", "Æ 17"}


@pytest.mark.parametrize("mutation", ["animal edit", "identifier addition", "identifier status"])
def test_an_audit_write_failure_rolls_back_the_entire_mutation(
    keeper, clinic, dog, monkeypatch, mutation
):
    from animals import services
    from animals.models import Animal, AnimalIdentifier

    animal = create_animal(
        actor=keeper, client_id=clinic.pk, species=dog, identifiers=[("ear_tag", "R7")]
    )

    def state():
        return (
            list(Animal.objects.values()),
            list(AnimalIdentifier.objects.values()),
            list(AuditEvent.objects.values()),
        )

    before = state()

    def failing(**kwargs):
        raise RuntimeError("Synthetic audit failure")

    monkeypatch.setattr(services, "record_event", failing)
    with pytest.raises(RuntimeError, match="Synthetic audit failure"):
        if mutation == "animal edit":
            services.update_animal(
                actor=keeper,
                animal_id=animal.pk,
                name="Revised",
                expected_revision=1,
                reason="Correction",
            )
        elif mutation == "identifier addition":
            add_identifier(actor=keeper, animal_id=animal.pk, scheme="ear_tag", value="R8")
        else:
            services.update_identifier(
                actor=keeper,
                identifier_id=animal.identifiers.get().pk,
                expected_revision=1,
                reason="Retired",
                is_active=False,
            )
    assert state() == before


@pytest.mark.parametrize(
    "change",
    ["species retired", "breed retired", "client inactive", "type changed", "animal inactive"],
)
def test_form_open_before_catalog_or_patient_change_refuses_the_new_choice(
    client, keeper, clinic, dog, beagle, change
):
    from animals.models import Animal
    from animals.services import update_animal, update_breed, update_species
    from clients.models import OrganizationType
    from clients.services import update_client

    clinic.organization_type = OrganizationType.COMPANION_PRACTICE
    clinic.save()
    client.force_login(keeper)
    data = {
        "client": clinic.pk,
        "species": dog.pk,
        "breed": beagle.pk,
        "sex": "unknown",
        "owner_name": "Synthetic Owner",
    }
    if change == "animal inactive":
        animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
        url = reverse("animal:identifier-add", args=[animal.pk])
        data = {"scheme": "ear_tag", "value": "Retained-input-51"}
    else:
        url = reverse("animal:create")
    assert client.get(url).status_code == 200
    args = dict(actor=keeper, expected_revision=1, reason="Updated while form was open")
    if change == "species retired":
        update_species(species_id=dog.pk, is_active=False, **args)
    elif change == "breed retired":
        update_breed(breed_id=beagle.pk, is_active=False, **args)
    elif change == "client inactive":
        update_client(client_id=clinic.pk, is_active=False, **args)
    elif change == "type changed":
        update_client(client_id=clinic.pk, organization_type=OrganizationType.PRODUCER, **args)
    else:
        update_animal(animal_id=animal.pk, is_active=False, **args)
    before = AuditEvent.objects.count()
    response = client.post(url, data)
    assert response.status_code == 200
    assert response.context["form"].errors
    assert (data.get("owner_name") or data["value"]) in response.content.decode()
    assert Animal.objects.count() == int(change == "animal inactive")
    assert AuditEvent.objects.count() == before


def test_free_text_identifier_retains_the_submitted_spelling(client, keeper, clinic, dog):
    # Ruling AN-11: surrounding spaces are not part of an identifier, as with every text field;
    # the spaces inside it are kept exactly as written.
    animal = create_animal(actor=keeper, client_id=clinic.pk, species=dog)
    client.force_login(keeper)
    submitted = "  Pen  17 B "
    response = client.post(
        reverse("animal:identifier-add", args=[animal.pk]), {"scheme": "other", "value": submitted}
    )
    assert response.status_code == 302
    assert animal.identifiers.get().value == "Pen  17 B"
