import datetime
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from animals import services
from animals.models import Animal, AnimalIdentifier


@pytest.fixture
def staff(make_user):
    return make_user("cs", "client_services")


def test_create_and_numbers(staff, clinic, dog, beagle):
    clinic.organization_type = "companion_practice"
    clinic.save()
    a = services.create_animal(
        actor=staff,
        client_id=clinic.pk,
        name="Rex",
        species=dog,
        breed=beagle,
        sex="male",
        birth_date=datetime.date(2020, 1, 1),
        owner_name="Alex Sample",
        identifiers=[("microchip", "985 112 003 456 789"), ("ain", "840003456789012")],
    )
    b = services.create_animal(actor=staff, client_id=clinic.pk, species=dog, sex="unknown")
    assert (a.number, b.number) == ("AN-000001", "AN-000002")
    assert a.identifiers.count() == 2
    assert AnimalIdentifier.objects.get(scheme="microchip").value_key == "985112003456789"
    with pytest.raises(services.DuplicateIdentifier):
        services.add_identifier(
            actor=staff, animal_id=b.pk, scheme="microchip", value="985112003456789"
        )
    services.add_identifier(
        actor=staff,
        animal_id=b.pk,
        scheme="microchip",
        value="985112003456789",
        confirm_duplicates=True,
    )
    with pytest.raises(ValidationError):
        services.add_identifier(actor=staff, animal_id=b.pk, scheme="ain", value="84000345678901")
    updated = services.update_animal(
        actor=staff,
        animal_id=a.pk,
        expected_revision=1,
        reason="typo",
        name="Rexy",
        birth_date=None,
        estimated_age_value=Decimal("3"),
        estimated_age_unit="years",
        estimated_age_given_on=datetime.date(2024, 1, 1),
    )
    assert updated.revision == 2
    assert updated.age_at(datetime.date(2025, 1, 1)).describe() == "about 4 years"
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as c:
        c.execute("DELETE FROM animals_animal WHERE id=%s", [a.pk])
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as c:
        c.execute("UPDATE animals_animalidentifier SET value='1' WHERE scheme='tattoo' OR true")
    assert Animal.objects.count() == 2


def test_pages_render(client, staff, clinic, dog, beagle):
    a = services.create_animal(
        actor=staff,
        client_id=clinic.pk,
        name="Rex",
        species=dog,
        breed=beagle,
        sex="male",
        identifiers=[("microchip", "985112003456789")],
    )
    ident = a.identifiers.get()
    client.force_login(staff)
    for url in [
        "/animals/",
        "/animals/?q=985 112",
        "/animals/new/",
        f"/animals/new/?client={clinic.pk}",
        f"/animals/{a.pk}/",
        f"/animals/{a.pk}/edit/",
        f"/animals/{a.pk}/identifiers/new/",
        f"/animals/{a.pk}/identifiers/{ident.pk}/",
        f"/clients/{clinic.pk}/",
    ]:
        r = client.get(url)
        assert r.status_code == 200, url
    assert b"AN-000001" in client.get("/animals/?q=985 112").content
    r = client.post(
        "/animals/new/",
        {
            "client": clinic.pk,
            "species": dog.pk,
            "sex": "female",
            "name": "Bea",
            "identifier_scheme": "microchip",
            "identifier_value": "985 112 003 456 789",
        },
    )
    assert r.status_code == 200 and b"save anyway" in r.content, r.content.decode()[-3000:]
    data = {
        "client": clinic.pk,
        "species": dog.pk,
        "sex": "female",
        "name": "Bea",
        "identifier_scheme": "microchip",
        "identifier_value": "985 112 003 456 789",
        "confirm_duplicates_offered": "1",
        "confirm_duplicates": "on",
    }
    r = client.post("/animals/new/", data)
    assert r.status_code == 302, r.content.decode()[-3000:]
    b = Animal.objects.get(name="Bea")
    r = client.post(
        f"/animals/{b.pk}/edit/",
        {
            "species": dog.pk,
            "sex": "female_spayed",
            "name": "Bea",
            "expected_revision": 1,
            "reason": "spayed",
            "is_active": "on",
        },
    )
    assert r.status_code == 302, r.content.decode()[-3000:]
    r = client.get(f"/animals/{b.pk}/")
    assert b"Spayed female" in r.content and b"Confirmed as a different animal" in r.content
