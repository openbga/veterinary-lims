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


# The test catalog.


@pytest.fixture
def dog(db):
    from animals.models import Species, TaxonomicGroup

    return Species.objects.create(code="DOG", common_name="Dog", group=TaxonomicGroup.CANINE)


@pytest.fixture
def cat(db):
    from animals.models import Species, TaxonomicGroup

    return Species.objects.create(code="CAT", common_name="Cat", group=TaxonomicGroup.FELINE)


@pytest.fixture
def whole_blood(db):
    return SpecimenType.objects.create(
        code="WB-EDTA", name="Whole blood, EDTA", coolant=Coolant.COLD_PACKS
    )


@pytest.fixture
def pos_neg(keeper):
    from catalog.choice_lists import add_choice_value, create_choice_list

    choice_list = create_choice_list(actor=keeper, code="POS-NEG", name="Negative or positive")
    add_choice_value(actor=keeper, choice_list_id=choice_list.pk, code="NEG", label="Negative")
    add_choice_value(
        actor=keeper, choice_list_id=choice_list.pk, code="POS", label="Positive", abnormal=True
    )
    return choice_list


@pytest.fixture
def antibody_test(keeper, serology, serum, dog, mmol, pos_neg):
    """A dog-only serology test on serum with a numeric, a choice and a text component."""
    from catalog.lab_tests import add_component, create_test
    from catalog.models import ResultKind

    test = create_test(
        actor=keeper,
        code="AB-PANEL",
        name="Example antibody test",
        section=serology,
        species=[dog],
        specimen_types=[serum],
        turnaround="2 business days",
    )
    add_component(
        actor=keeper,
        test_id=test.pk,
        code="TITRE-IDX",
        name="Antibody index",
        kind=ResultKind.NUMERIC,
        unit=mmol,
        decimals=2,
    )
    add_component(
        actor=keeper,
        test_id=test.pk,
        code="RESULT",
        name="Interpretation",
        kind=ResultKind.CHOICE,
        choice_list=pos_neg,
    )
    add_component(actor=keeper, test_id=test.pk, code="NOTE", name="Comment", kind=ResultKind.TEXT)
    test.refresh_from_db()
    return test


@pytest.fixture
def interval_release_seed(monkeypatch):
    """Keep the seed compatible with the tables installed at the interval release."""
    from django.db import connection
    from django.db.migrations.recorder import MigrationRecorder

    from authorizations import seed as authorization_seed
    from core import seeding

    monkeypatch.setattr(
        seeding, "SEED_APPS", tuple(app for app in seeding.SEED_APPS if app != "turnaround")
    )
    seed_staff_grants = authorization_seed.seed_records

    def seed_authorizations(ctx):
        # The predecessor had no register. After restoring the latest schema,
        # reset_demo still seeds the current staff grants.
        if ("authorizations", "0001_initial") in MigrationRecorder(connection).applied_migrations():
            seed_staff_grants(ctx)

    monkeypatch.setattr(authorization_seed, "seed_records", seed_authorizations)
