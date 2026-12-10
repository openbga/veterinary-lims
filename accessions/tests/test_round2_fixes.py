"""Cases next to the second review's findings: changes refused at an isolation stricter than READ
COMMITTED (R2-01), arguments naming a record of another kind (R2-04) and receipt times in a
repeated or skipped clock hour (R2-06)."""

import datetime as dt
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accessions.models import Accession, AccessionSettings, Subject
from accessions.services import (
    STRICTER_ISOLATION,
    cancel_accession,
    correct_accession,
    receive_accession,
    update_numbering,
)
from animals.models import Animal
from clients.models import ClientContact, ClientSite
from core.models import AuditEvent

from .test_views import drawn_value, receive_data, receive_url

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")

STRICT = ["REPEATABLE READ", "SERIALIZABLE"]


def utc(*args):
    return dt.datetime(*args, tzinfo=dt.UTC)


def isolated(level):
    """Open a transaction at `level` (the caller's `with transaction.atomic()`)."""
    with connection.cursor() as cursor:
        cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")


def counts():
    return (
        Accession.objects.count(),
        Subject.objects.count(),
        Animal.objects.count(),
        AccessionSettings.objects.exclude(number_prefix="").count(),
        AuditEvent.objects.count(),
    )


# --- R2-01: every writing service, and the database rules, refuse a stricter isolation ---------


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("level", STRICT)
@pytest.mark.parametrize("service", ["receive", "correct", "cancel", "numbering"])
def test_every_writing_service_refuses_a_stricter_isolation_and_writes_nothing(
    level, service, cs, make_user, receive, rex, dog, clinic
):
    row = receive(animals=[rex.pk])
    admin = make_user("adm", "admin")
    before = counts()
    calls = {
        "receive": lambda: receive(
            animals=[rex.pk], new_animals=[{"client_id": clinic.pk, "species": dog}]
        ),
        "correct": lambda: correct_accession(
            actor=cs, accession_id=row.pk, expected_revision=1, reason="x", route="mail"
        ),
        "cancel": lambda: cancel_accession(
            actor=cs, accession_id=row.pk, expected_revision=1, reason="x"
        ),
        "numbering": lambda: update_numbering(
            actor=admin, expected_revision=1, number_prefix="VD", reason="x"
        ),
    }
    with pytest.raises(ValidationError, match="READ COMMITTED"), transaction.atomic():
        isolated(level)
        calls[service]()
    assert counts() == before
    row.refresh_from_db()
    assert (row.revision, row.status, row.route) == (1, "received", "courier")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("level", STRICT)
def test_the_database_refuses_a_subject_or_an_owner_change_at_a_stricter_isolation(
    level, receive, rex, cow, farm
):
    row = receive(animals=[rex.pk], owner=farm)
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        isolated(level)
        Subject.objects.create(
            accession=row, sequence=2, animal=cow, species=cow.species, sex=cow.sex
        )
    with pytest.raises(IntegrityError, match="READ COMMITTED"), transaction.atomic():
        isolated(level)
        Accession.objects.filter(pk=row.pk).update(owner=None)
    # Other changes of the accession are not decided from its subjects: they go on.
    with transaction.atomic():
        isolated(level)
        Accession.objects.filter(pk=row.pk).update(client_reference="Typed at the desk")
    assert Subject.objects.count() == 1


@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
@pytest.mark.django_db(transaction=True)
def test_ordinary_work_at_read_committed_goes_on_seed_and_reset_included(monkeypatch):
    assert STRICTER_ISOLATION  # the message names the rule
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("ALLOW_DEMO_RESET", "true")
    call_command("seed_demo", verbosity=0, stdout=StringIO())
    assert Accession.objects.count() == 6
    call_command("reset_demo", interactive=False, verbosity=0, stdout=StringIO())
    assert Accession.objects.count() == 6


# --- R2-04: an argument naming a record of another kind -----------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["submitter_site", "veterinarian", "owner", "bill_to"])
def test_a_detail_naming_a_record_of_another_kind_is_refused(receive, rex, clinic, site, field):
    wrong = rex if field != "submitter_site" else clinic  # an instance of another model
    with pytest.raises(ValidationError) as refused:
        receive(animals=[rex.pk], **{field: wrong})
    assert field in refused.value.message_dict
    assert not Accession.objects.exists()


@pytest.mark.django_db
def test_a_correction_naming_records_of_another_kind_changes_nothing(cs, receive, rex, clinic, vet):
    row = receive(animals=[rex.pk])
    for changes in (
        {"received_by": clinic},
        {"veterinarian": ClientSite.objects.create(client=clinic, name="Desk")},
        {"bill_to": vet},
    ):
        with pytest.raises(ValidationError):
            correct_accession(
                actor=cs, accession_id=row.pk, expected_revision=1, reason="x", **changes
            )
    row.refresh_from_db()
    assert row.revision == 1
    assert not AuditEvent.objects.filter(action="accession.corrected").exists()


@pytest.mark.django_db
def test_a_new_animal_whose_organization_is_given_as_another_record_is_refused(
    receive, rex, dog, cs
):
    contact = ClientContact.objects.create(client=rex.client, name="Synthetic Desk", phone="1")
    for wrong in (rex, contact, cs):
        with pytest.raises(ValidationError):
            receive(new_animals=[{"client_id": wrong, "species": dog}])
    assert not Accession.objects.exists() and Animal.objects.count() == 1


@pytest.mark.django_db
def test_records_of_the_right_kind_and_their_ids_are_both_accepted(receive, rex, clinic, site, vet):
    by_record = receive(animals=[rex], submitter_site=site, veterinarian=vet, bill_to=clinic)
    by_id = receive(
        animals=[rex.pk], submitter_site=site.pk, veterinarian=vet.pk, bill_to=clinic.pk
    )
    for row in (by_record, by_id):
        assert (row.submitter_site, row.veterinarian, row.bill_to) == (site, vet, clinic)


# --- R2-06: a receipt time in a repeated or skipped hour ----------------------------------------


def typed(user, clinic, animal, now, received_at, received_default=None):
    """A receipt post of `animal` with this receipt time typed (and the default the page
    showed)."""
    data = receive_data(user, clinic, now, animals=[animal.pk])
    data["received_at"] = received_at
    if received_default is not None:
        data["received_default"] = received_default
    return data


@pytest.mark.django_db
def test_the_default_shown_in_the_first_repeated_hour_keeps_its_instant_later(
    client, cs, clinic, rex, settings, monkeypatch
):
    settings.TIME_ZONE = "America/New_York"
    client.force_login(cs)
    first = utc(2026, 11, 1, 5, 30)  # the first 01:30 (EDT)
    monkeypatch.setattr(timezone, "now", lambda: first)
    form = client.get(receive_url(clinic))
    shown = drawn_value(form, "received_default")
    assert dt.datetime.fromisoformat(shown) == first
    # Posted during the second 01:30: the time as shown keeps the instant the page showed.
    monkeypatch.setattr(timezone, "now", lambda: utc(2026, 11, 1, 6, 40))
    data = receive_data(cs, clinic, first, animals=[rex.pk], received_default=shown)
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 302, response.context["form"].errors.as_data()
    assert Accession.objects.get().received_at == first


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # In the first 01:xx the second 01:15 is nearer but has not come: the first.
        (utc(2026, 11, 1, 5, 50), utc(2026, 11, 1, 5, 15)),
        (utc(2026, 11, 1, 6, 50), utc(2026, 11, 1, 6, 15)),  # in the second: the second
        (utc(2026, 11, 2, 12, 0), utc(2026, 11, 1, 6, 15)),  # a day later: the later one
    ],
)
def test_a_typed_repeated_time_takes_the_occurrence_nearer_to_now(
    client, cs, clinic, rex, settings, monkeypatch, now, expected
):
    settings.TIME_ZONE = "America/New_York"
    monkeypatch.setattr(timezone, "now", lambda: now)
    client.force_login(cs)
    data = typed(cs, clinic, rex, now, "2026-11-01T01:15")
    data["collected_on"] = "2026-11-01"
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 302, response.context["form"].errors.as_data()
    assert Accession.objects.get().received_at == expected


@pytest.mark.django_db
def test_a_time_in_the_skipped_hour_is_refused_and_a_forged_default_is_not_trusted(
    client, cs, clinic, rex, settings, monkeypatch
):
    settings.TIME_ZONE = "America/New_York"
    now = utc(2026, 3, 9, 12)
    monkeypatch.setattr(timezone, "now", lambda: now)
    client.force_login(cs)
    data = typed(cs, clinic, rex, now, "2026-03-08T02:30")
    data["collected_on"] = "2026-03-08"
    response = client.post(receive_url(clinic), data)
    assert response.status_code == 200 and "received_at" in response.context["form"].errors
    # A default naming another time than the one posted is ignored: the typed time is taken.
    data = typed(cs, clinic, rex, now, "2026-03-09T07:00", utc(2026, 3, 9, 1).isoformat())
    assert client.post(receive_url(clinic), data).status_code == 302
    assert Accession.objects.get().received_at == utc(2026, 3, 9, 11)
    # A default in the future is refused by the service like any time not yet come.
    data = typed(cs, clinic, rex, now, "2026-03-10T07:00", utc(2026, 3, 10, 11).isoformat())
    assert client.post(receive_url(clinic), data).status_code == 200
    assert Accession.objects.count() == 1


# --- Lock order after the animals item's last change --------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_receipts_with_and_without_identified_new_animals_at_once_never_deadlock(make_user):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from animals.models import Species
    from clients.models import Client

    from .test_database import other_thread

    actors = [make_user(f"cs{n}", "client_services") for n in range(4)]
    clinic = Client.objects.create(name="Example Clinic", organization_type="companion_practice")
    dog = Species.objects.create(code="DOG", common_name="Dog", group="canine")
    today = timezone.localdate()
    start = threading.Barrier(4)

    def worker(n):
        start.wait(15)
        for i in range(5):
            # create_animal takes the organization's identifier lock with or without
            # identifiers: half the receipts' new animals carry one, half do not.
            identifiers = [("ear_tag", f"W{n}-{i}")] if (n + i) % 2 else []
            receive_accession(
                actor=actors[n],
                submitter_id=clinic.pk,
                new_animals=[{"client_id": clinic.pk, "species": dog, "identifiers": identifiers}],
                collected_on=today,
                route="courier",
            )

    with ThreadPoolExecutor(4) as pool:
        for future in [other_thread(pool, lambda n=n: worker(n)) for n in range(4)]:
            future.result(90)
    assert Accession.objects.count() == 20 and Animal.objects.count() == 20
