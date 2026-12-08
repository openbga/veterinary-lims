import datetime

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from accounts.models import User
from animals.models import Animal, Breed, Species
from clients.models import Client, ClientContact, ClientSite

PASSWORD = "test-password-729!"
READERS = ("admin", "supervisor", "client_services", "technologist", "pathologist", "billing")
RECEIVERS = ("admin", "supervisor", "client_services")
NOT_RECEIVERS = ("technologist", "pathologist", "billing")


@pytest.fixture(autouse=True)
def plain_static_storage(settings):
    """Render real templates without a collectstatic manifest."""
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }


@pytest.fixture
def make_user(db):
    def make(name, *roles, **extra):
        user = User.objects.create_user(name, f"{name}@example.invalid", PASSWORD, **extra)
        for role in roles:
            user.groups.add(Group.objects.get_or_create(name=role)[0])
        return user

    return make


@pytest.fixture
def cs(make_user):
    """A client services account: receives accessions."""
    return make_user("cs", "client_services")


@pytest.fixture
def dog(db):
    return Species.objects.create(code="DOG", common_name="Dog", group="canine")


@pytest.fixture
def cattle(db):
    return Species.objects.create(code="CATTLE", common_name="Cattle", group="bovine")


@pytest.fixture
def beagle(dog):
    return Breed.objects.create(species=dog, name="Beagle")


@pytest.fixture
def clinic(db):
    return Client.objects.create(
        name="Example Clinic", account_number="EXCLIN", organization_type="companion_practice"
    )


@pytest.fixture
def farm(db):
    return Client.objects.create(
        name="Example Farm", account_number="EXFARM", organization_type="producer"
    )


@pytest.fixture
def other(db):
    return Client.objects.create(name="Example Other Clinic", account_number="EXOTHER")


@pytest.fixture
def site(clinic):
    return ClientSite.objects.create(client=clinic, code="MAIN", name="Main clinic", kind="clinic")


@pytest.fixture
def vet(clinic):
    return ClientContact.objects.create(
        client=clinic, name="Synthetic Veterinarian", email="vet@clinic.example.invalid"
    )


@pytest.fixture
def rex(clinic, dog, beagle):
    return Animal.objects.create(
        number="AN-000901",
        client=clinic,
        species=dog,
        breed=beagle,
        name="Rex",
        sex="male_castrated",
        birth_date=datetime.date(2020, 1, 1),
    )


@pytest.fixture
def cow(farm, cattle):
    return Animal.objects.create(number="AN-000902", client=farm, species=cattle, sex="female")


@pytest.fixture
def today():
    return timezone.localdate()


@pytest.fixture
def receive(cs, clinic, today):
    """Receive an accession from the clinic with these details (defaults: today, courier)."""
    from accessions.services import receive_accession

    def run(actor=None, submitter=None, **details):
        details.setdefault("collected_on", today)
        details.setdefault("route", "courier")
        return receive_accession(
            actor=actor or cs, submitter_id=(submitter or clinic).pk, **details
        )

    return run
