import datetime
import os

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
def test_clock(monkeypatch):
    """ACCESSIONS_TEST_CLOCK=HH:MM runs these tests with the clock (django.utils.timezone.now) set
    to that UTC time today and running on from there, to show that no test depends on the hour
    it runs (review R2-09). A test that pins its own clock replaces this one."""
    wanted = os.environ.get("ACCESSIONS_TEST_CLOCK")
    if not wanted:
        return
    hour, minute = (int(part) for part in wanted.split(":"))
    real = timezone.now
    started = real()
    base = started.replace(hour=hour, minute=minute, second=0, microsecond=0)
    monkeypatch.setattr(timezone, "now", lambda: base + (real() - started))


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


@pytest.fixture
def seed_without_dashboards(monkeypatch):
    """The demonstration seed as earlier items wrote their tests against it: without the
    dashboards item's examples (accessions.dashboard.seed), which tests/test_dashboard_figures.py
    and accessions/tests/test_dashboard_seed.py cover, or the Billing dashboard's rejected
    submissions and issued documents (billing.seed), which billing/tests cover."""
    from core import seeding

    monkeypatch.setattr(
        seeding, "SEED_APPS", tuple(a for a in seeding.SEED_APPS if a != "accessions.dashboard")
    )
    monkeypatch.setattr("billing.seed.seed_records", lambda ctx: None)


# The rules on an order's status: the review item's (results migration 0004) and the amended
# reports item's (reports migration 0004, which replaces the first and adds the others).
ORDER_STATUS_TRIGGERS = (
    "results_order_review_state",
    "reports_review_at_insert",
    "reports_reopen_order",
    "reports_restore_order",
    "reports_correction_required",
)


@pytest.fixture
def without_review_rules(db):
    """Ruled (26): accessions, turnaround and notification records tests write an order's status
    directly (reviewed among the others), as written before independent review and amendments.
    They run without the review and amendment rules on an order's status (ORDER_STATUS_TRIGGERS).
    Every other table and rule stays, so later items' guards still hold; the test's transaction
    rolls the change back."""
    from django.db import connection

    with connection.cursor() as cursor:
        for trigger in ORDER_STATUS_TRIGGERS:
            cursor.execute(f"ALTER TABLE accessions_orderedtest DISABLE TRIGGER {trigger}")
