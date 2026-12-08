from datetime import timedelta

import pytest
from django.contrib.auth.models import Group

from accounts.models import User
from terminology import services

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
def day():
    """The laboratory's today, as the services read it."""
    return services.today()


@pytest.fixture
def add_map(keeper, day):
    """Add a map through the service, with invented values unless given."""

    def add(**values):
        values = {
            "local_kind": "species",
            "local_code": "DOG",
            "system": "Example terms",
            "code": "EX-0001",
            "valid_from": day - timedelta(days=30),
            **values,
        }
        return services.create_map(actor=values.pop("actor", keeper), **values)

    return add
