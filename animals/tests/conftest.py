import pytest
from django.contrib.auth.models import Group

from accounts.models import User
from animals.models import Breed, Species
from clients.models import Client

PASSWORD = "test-password-729!"
READERS = ("admin", "supervisor", "client_services", "technologist", "pathologist", "billing")
KEEPERS = ("admin", "supervisor")
NOT_KEEPERS = ("client_services", "technologist", "pathologist", "billing")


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
def keeper(make_user):
    return make_user("keeper", "supervisor")


@pytest.fixture
def dog(db):
    return Species.objects.create(
        code="DOG", common_name="Dog", scientific_name="Canis lupus familiaris", group="canine"
    )


@pytest.fixture
def chicken(db):
    return Species.objects.create(
        code="CHICKEN", common_name="Chicken", group="avian", neutered_sex_values=False
    )


@pytest.fixture
def beagle(dog):
    return Breed.objects.create(species=dog, name="Beagle")


@pytest.fixture
def clinic(db):
    return Client.objects.create(name="Example Clinic", account_number="EXCLIN")
