"""Fixtures of the external identifier tests: staff of every role, an open accession of the
clinic's dog with one specimen, the farm's cow, and two systems of the laboratory's list.

EXTERNAL_IDS_TEST_CLOCK=HH:MM runs these tests with the clock (django.utils.timezone.now) set to
that UTC time and running on from there, to show that no test depends on the hour it runs (run them
at 01:30 and 23:30): today's when it has passed, the real time within the hour before it, otherwise
yesterday's (test_clock below says why)."""

import datetime
import os

import pytest
from django.contrib.auth.models import Group
from django.utils import timezone

from accounts.models import User
from animals.models import Animal, Breed, Species
from catalog.models import SpecimenType
from clients.models import Client
from external_ids.models import ExternalSystem

PASSWORD = "test-password-729!"
READERS = ("admin", "supervisor", "client_services", "technologist", "pathologist", "billing")
RECEIVERS = ("admin", "supervisor", "client_services")
NOT_RECEIVERS = ("technologist", "pathologist", "billing")
ANIMAL_KEEPERS = ("admin", "supervisor", "client_services", "technologist")
NOT_ANIMAL_KEEPERS = ("pathologist", "billing")
SYSTEM_KEEPERS = ("admin", "supervisor")
NOT_SYSTEM_KEEPERS = ("client_services", "technologist", "pathologist", "billing")


# The real clock, read before any test patches django.utils.timezone.now.
REAL_NOW = timezone.now


@pytest.fixture(autouse=True)
def test_clock(monkeypatch):
    wanted = os.environ.get("EXTERNAL_IDS_TEST_CLOCK")
    if not wanted:
        return
    hour, minute = (int(part) for part in wanted.split(":"))
    real = REAL_NOW  # the unpatched clock, also when this runs again inside a patched test
    started = real()
    base = started.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if base > started:
        # Never a time still to come, and never a day behind: PostgreSQL's now() is not patched,
        # and what compares the two clocks (a session ended by a limit, a kept copy's 24 hours)
        # needs the application's no later than the database's and well within a day of it.
        # Within the hour before the minute asked for, the clock is the real time (for 01:30 and
        # 23:30 the same side of the UTC and laboratory day boundaries); otherwise it is
        # yesterday's such time, less than 23 hours behind.
        if base - started <= datetime.timedelta(hours=1):
            base = started
        else:
            base -= datetime.timedelta(days=1)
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
    """A client services account: receives accessions, keeps animals."""
    return make_user("cs", "client_services")


@pytest.fixture
def tech(make_user):
    """A technologist: keeps animals, does not receive accessions."""
    return make_user("tech", "technologist")


@pytest.fixture
def sup(make_user):
    """A supervisor: keeps the list of systems."""
    return make_user("sup", "supervisor")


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
def dog(db):
    return Species.objects.create(code="DOG", common_name="Dog", group="canine")


@pytest.fixture
def cattle(db):
    return Species.objects.create(code="CATTLE", common_name="Cattle", group="bovine")


@pytest.fixture
def rex(clinic, dog):
    breed = Breed.objects.create(species=dog, name="Beagle")
    return Animal.objects.create(
        number="AN-000901",
        client=clinic,
        species=dog,
        breed=breed,
        name="Rex",
        sex="male_castrated",
        birth_date=datetime.date(2020, 1, 1),
    )


@pytest.fixture
def cow(farm, cattle):
    return Animal.objects.create(number="AN-000902", client=farm, species=cattle, sex="female")


@pytest.fixture
def today():
    from accessions.days import laboratory_today

    return laboratory_today()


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
def accession(receive, rex):
    return receive(animals=[rex])


@pytest.fixture
def serum(db):
    return SpecimenType.objects.create(
        code="SERUM", name="Serum", container="Red-top tube", coolant="cold_packs"
    )


@pytest.fixture
def specimen(accession, serum, cs):
    from accessions.specimens import add_specimen

    return add_specimen(
        actor=cs,
        accession_id=accession.pk,
        subject=accession.subjects.get().pk,
        specimen_type=serum.pk,
        type_shown=serum.name,
        coolant_state="cold",
        decision="accepted",
    )


@pytest.fixture
def visits(db):
    """A practice's visit numbers."""
    return ExternalSystem.objects.create(
        code="RVC-VISIT", name="Riverside Veterinary Clinic", scheme="Visit number"
    )


@pytest.fixture
def referral(db):
    """A referral laboratory's accession numbers."""
    return ExternalSystem.objects.create(
        code="REF-ACC", name="Example Referral Laboratory", scheme="Accession number"
    )


@pytest.fixture
def add(cs):
    """Add an identifier with the claim a form would carry (str(system))."""
    from external_ids.services import add_identifier

    def run(record, system, value, actor=None, kind=None):
        from external_ids.selectors import kind_of

        return add_identifier(
            actor=actor or cs,
            kind=kind or kind_of(record).value,
            record_id=record.pk,
            system=system.pk,
            value=value,
            system_shown=str(system),
        )

    return run
