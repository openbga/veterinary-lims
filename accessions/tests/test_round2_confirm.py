"""Duplicate notices during accession receipt, including what a refused attempt leaves behind."""

from collections import Counter

import pytest
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import SAME_IDENTIFIER, NewAnimalError
from animals.models import Animal, AnimalIdentifier, AnimalNumberCounter
from animals.services import DuplicateIdentifier
from core.models import AuditEvent

from .test_views import drawn_value, receive_data, receive_url, row

pytestmark = pytest.mark.django_db

TAG_A = "Synthetic Tag A12"
TAG_B = "Synthetic Tag B24"


def saved_state():
    return {
        model._meta.label_lower: list(model.objects.order_by("pk").values())
        for model in (
            Accession,
            AccessionCounter,
            AccessionSettings,
            Subject,
            Animal,
            AnimalIdentifier,
            AnimalNumberCounter,
            AuditEvent,
        )
    }


def new_animal(organization, species, name, tag):
    return {
        "client_id": organization.pk,
        "species": species,
        "name": name,
        "identifiers": [("tattoo", tag)] if tag else [],
    }


def receipt_form(actor, clinic, *animals):
    data = receive_data(actor, clinic, timezone.now(), client_reference="SYN-RECEIPT")
    data["animal-TOTAL_FORMS"] = str(len(animals))
    for index, animal in enumerate(animals):
        if animal is None:
            data.update(row(index, sex="unknown"))
            continue
        data.update(
            row(
                index,
                client=animal["client_id"],
                species=animal["species"].pk,
                sex="unknown",
                name=animal["name"],
            )
        )
        if animal["identifiers"]:
            scheme, value = animal["identifiers"][0]
            data.update(row(index, identifier_scheme=scheme, identifier_value=value))
    return data


def web_notice(response, index, holders):
    assert response.status_code == 200
    assert not response.context["form"].errors
    assert not any(form.errors for form in response.context["formset"])
    assert drawn_value(response, "confirm_duplicates_offered") == "1"
    assert response.context["form"]["confirm_duplicates"].value() is False
    assert response.context["form"]["client_reference"].value() == "SYN-RECEIPT"
    assert {animal.pk for entry in response.context["holders"] for animal in entry["animals"]} == {
        animal.pk for animal in holders
    }
    token = drawn_value(response, f"animal-{index}-confirmation")
    assert token
    return token


def confirmed(data, **tokens):
    return {**data, **tokens, "confirm_duplicates_offered": "1", "confirm_duplicates": "on"}


def assert_receipt(accession, actor, names, identifiers):
    animals = [subject.animal for subject in accession.subjects.order_by("sequence")]
    assert [animal.name for animal in animals] == names
    for animal, tag in zip(animals, identifiers, strict=True):
        assert list(animal.identifiers.values_list("value", flat=True)) == ([tag] if tag else [])
    assert AccessionCounter.objects.get().last == accession.sequence == 1
    assert AnimalNumberCounter.objects.get().last == len(animals)
    assert [int(animal.number.removeprefix("AN-")) for animal in animals] == list(
        range(1, len(animals) + 1)
    )
    events = AuditEvent.objects.filter(actor=actor)
    assert Counter(events.values_list("action", flat=True)) == {
        "animal.created": len(animals),
        "animal_identifier.added": sum(tag is not None for tag in identifiers),
        "accession.received": 1,
    }
    event = events.get(action="accession.received")
    assert event.object_id == str(accession.pk)
    assert event.after["animals"] == [animal.number for animal in animals]


def test_service_one_notice_keeps_both_counters_until_confirmed(cs, receive, clinic, dog, rex):
    rex.identifiers.create(scheme="tattoo", value=TAG_A)
    animal = new_animal(clinic, dog, "Synthetic patient", TAG_A)
    before = saved_state()
    with pytest.raises(DuplicateIdentifier) as notice:
        receive(new_animals=[animal])
    assert notice.value.index == 0 and notice.value.confirmation
    assert notice.value.holders == {("tattoo", TAG_A): [rex]}
    assert saved_state() == before

    animal["confirmation"] = notice.value.confirmation
    with pytest.raises(DuplicateIdentifier):
        receive(new_animals=[animal])
    assert saved_state() == before

    accession = receive(new_animals=[animal], confirm_duplicates=True)
    assert accession.subjects.get().animal.identifiers.get().value == TAG_A
    assert_receipt(accession, cs, ["Synthetic patient"], [TAG_A])


def test_web_multiple_notices_survive_a_blank_row_and_refuse_mixed_up_rows(
    client, cs, clinic, dog, rex
):
    rex.identifiers.create(scheme="tattoo", value=TAG_A)
    other_holder = Animal.objects.create(number="AN-000904", client=clinic, species=dog)
    other_holder.identifiers.create(scheme="tattoo", value=TAG_B)
    target = receive_url(clinic)
    data = receipt_form(
        cs,
        clinic,
        new_animal(clinic, dog, "No duplicate", None),
        None,
        new_animal(clinic, dog, "First duplicate", TAG_A),
        new_animal(clinic, dog, "Second duplicate", TAG_B),
    )
    client.force_login(cs)
    before = saved_state()

    first_notice = client.post(target, data)
    first = web_notice(first_notice, 2, [rex])
    assert not drawn_value(first_notice, "animal-1-confirmation")
    assert saved_state() == before

    second_notice = client.post(target, confirmed(data, **{"animal-2-confirmation": first}))
    second = web_notice(second_notice, 3, [other_holder])
    assert drawn_value(second_notice, "animal-2-confirmation") == first
    assert saved_state() == before

    mixed_up = client.post(
        target, confirmed(data, **{"animal-2-confirmation": second, "animal-3-confirmation": first})
    )
    first = web_notice(mixed_up, 2, [rex])
    assert saved_state() == before

    saved = client.post(
        target, confirmed(data, **{"animal-2-confirmation": first, "animal-3-confirmation": second})
    )
    accession = Accession.objects.get()
    assert saved.status_code == 302 and saved["Location"] == reverse(
        "accessions:detail", args=[accession.pk]
    )
    assert_receipt(
        accession, cs, ["No duplicate", "First duplicate", "Second duplicate"], [None, TAG_A, TAG_B]
    )


@pytest.mark.parametrize("boundary", ["web", "service"])
def test_two_new_rows_cannot_share_the_same_normalized_identifier(
    boundary, client, receive, cs, clinic, dog
):
    animals = [
        new_animal(clinic, dog, "First patient", TAG_A),
        new_animal(clinic, dog, "Second patient", "synthetic-tag-a12"),
    ]
    client.force_login(cs)
    before = saved_state()
    if boundary == "web":
        response = client.post(receive_url(clinic), receipt_form(cs, clinic, *animals))
        assert response.status_code == 200
        assert not response.context["holders"]
        assert response.context["formset"].forms[1].errors["identifier_value"] == [SAME_IDENTIFIER]
        assert not drawn_value(response, "confirm_duplicates_offered")
    else:
        with pytest.raises(NewAnimalError) as refused:
            receive(new_animals=animals)
        assert refused.value.index == 1
        assert refused.value.message_dict == {"identifier_value": [SAME_IDENTIFIER]}
    assert saved_state() == before


@pytest.mark.parametrize("mixup", ["account", "receipt"])
def test_web_confirmation_from_a_different_notice_leaves_the_receipt_unsaved(
    mixup, client, make_user, cs, rex, dog, clinic, other
):
    rex.identifiers.create(scheme="tattoo", value=TAG_A)
    client.force_login(cs)
    data = receipt_form(cs, clinic, new_animal(clinic, dog, "First receipt", TAG_A))
    first = web_notice(client.post(receive_url(clinic), data), 0, [rex])
    if mixup == "account":
        actor = make_user("second-receiver", "supervisor")
        client.force_login(actor)
        organization, holder = clinic, rex
    else:
        second_holder = Animal.objects.create(number="AN-000904", client=other, species=dog)
        second_holder.identifiers.create(scheme="tattoo", value=TAG_A)
        actor, organization, holder = cs, other, second_holder

    target = receive_url(organization)
    data = receipt_form(actor, organization, new_animal(organization, dog, "Second receipt", TAG_A))
    before = saved_state()
    refused = client.post(target, confirmed(data, **{"animal-0-confirmation": first}))
    fresh = web_notice(refused, 0, [holder])
    assert fresh != first
    assert saved_state() == before

    saved = client.post(target, confirmed(data, **{"animal-0-confirmation": fresh}))
    assert saved.status_code == 302
    accession = Accession.objects.get()
    assert accession.submitter_id == organization.pk and accession.created_by_id == actor.pk
    assert_receipt(accession, actor, ["Second receipt"], [TAG_A])


@pytest.mark.parametrize("boundary", ["web", "service"])
def test_changed_holders_require_a_fresh_notice_before_saving(
    boundary, client, receive, cs, clinic, dog, rex
):
    rex.identifiers.create(scheme="tattoo", value=TAG_A)
    animal = new_animal(clinic, dog, "New patient", TAG_A)
    target = receive_url(clinic)
    data = receipt_form(cs, clinic, animal)
    client.force_login(cs)
    if boundary == "web":
        token = web_notice(client.post(target, data), 0, [rex])
    else:
        with pytest.raises(DuplicateIdentifier) as notice:
            receive(new_animals=[animal])
        token = notice.value.confirmation

    added = Animal.objects.create(number="AN-000904", client=clinic, species=dog)
    added.identifiers.create(scheme="tattoo", value=TAG_A)
    before = saved_state()
    if boundary == "web":
        refused = client.post(target, confirmed(data, **{"animal-0-confirmation": token}))
        fresh = web_notice(refused, 0, [rex, added])
    else:
        with pytest.raises(DuplicateIdentifier) as current:
            receive(new_animals=[{**animal, "confirmation": token}], confirm_duplicates=True)
        fresh = current.value.confirmation
        assert current.value.index == 0
        assert set(current.value.holders["tattoo", TAG_A]) == {rex, added}
    assert fresh and fresh != token
    assert saved_state() == before

    if boundary == "web":
        response = client.post(target, confirmed(data, **{"animal-0-confirmation": fresh}))
        assert response.status_code == 302
        accession = Accession.objects.get()
    else:
        accession = receive(
            new_animals=[{**animal, "confirmation": fresh}], confirm_duplicates=True
        )
    assert_receipt(accession, cs, ["New patient"], [TAG_A])
