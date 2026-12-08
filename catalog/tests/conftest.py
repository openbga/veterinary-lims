import pytest
from django.contrib.auth.models import Group

from accounts.models import User
from catalog.models import Coolant, Section, SpecimenType, Unit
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
    return make_user("keeper", "supervisor", first_name="Kim", last_name="Keeper")


@pytest.fixture
def serology(db):
    return Section.objects.create(code="SEROLOGY", name="Serology")


@pytest.fixture
def serum(db):
    return SpecimenType.objects.create(
        code="SERUM", name="Serum", container="Red-top tube", coolant=Coolant.COLD_PACKS
    )


@pytest.fixture
def mmol(db):
    return Unit.objects.create(code="MMOL-L", symbol="mmol/L", description="Millimoles per litre")


@pytest.fixture
def clinic(db):
    return Client.objects.create(name="Example Clinic", account_number="EXCLIN")
