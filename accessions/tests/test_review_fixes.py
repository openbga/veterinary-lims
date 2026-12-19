"""Cases next to the ones the independent review reported (2026-12-08), one group per finding,
and the rules decided earlier in the run: fixed primary keys, guarded reverse migrations and
typed service arguments."""

import datetime as dt
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone

from accessions.models import Accession, AccessionCounter, AccessionSettings, Subject
from accessions.services import (
    cancel_accession,
    correct_accession,
    receive_accession,
    update_numbering,
)
from animals.models import Animal
from animals.services import update_animal
from core.models import AuditEvent

from .test_database import insert, other_thread
from .test_views import correct_data

# Earlier items' seed tests count the seed as they wrote it, without the dashboards examples.
pytestmark = pytest.mark.usefixtures("seed_without_dashboards")

UTC = dt.UTC


def utc(*args):
    return dt.datetime(*args, tzinfo=UTC)


def sql(statement, params=()):
    with connection.cursor() as cursor:
        cursor.execute(statement, params)


def refused(statement, params=(), match=None):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        sql(statement, params)


# --- H02 (b): a subject and an owner correction never both commit -------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_subject_added_while_the_owner_is_corrected_waits_and_reads_the_new_owner(
    cs, receive, rex, cow, farm
):
    row = receive(animals=[rex.pk], owner=farm)
    corrected, release = threading.Event(), threading.Event()

    def correction():
        with transaction.atomic():
            correct_accession(
                actor=cs, accession_id=row.pk, expected_revision=1, reason="No owner", owner=None
            )
            corrected.set()
            release.wait(15)

    def append():
        corrected.wait(15)
        threading.Timer(0.5, release.set).start()
        with transaction.atomic():
            Subject.objects.create(
                accession_id=row.pk, sequence=2, animal=cow, species=cow.species, sex=cow.sex
            )

    with ThreadPoolExecutor(2) as pool:
        first = other_thread(pool, correction)
        second = other_thread(pool, append)
        first.result(30)
        with pytest.raises(IntegrityError, match="submitter's or the owner's"):
            second.result(30)
    assert list(Subject.objects.values_list("animal_id", flat=True)) == [rex.pk]


# --- M01: the laboratory's day, whatever zone the thread has active -----------------------------


@pytest.mark.django_db
def test_collection_on_the_laboratory_day_of_receipt_is_accepted_in_a_utc_worker(
    settings, receive, rex
):
    settings.TIME_ZONE = "America/Los_Angeles"
    late_evening = utc(2025, 1, 1, 7)  # 23:00 on 31 December in Los Angeles
    with timezone.override("UTC"):
        row = receive(
            animals=[rex.pk], collected_on=dt.date(2024, 12, 31), received_at=late_evening
        )
        assert row.number == "24-000001"
        with pytest.raises(ValidationError) as refused_:
            receive(animals=[rex.pk], collected_on=dt.date(2025, 1, 1), received_at=late_evening)
    assert "collected_on" in refused_.value.message_dict


@pytest.mark.django_db
def test_a_collection_day_not_yet_come_in_the_laboratory_is_refused_in_a_far_ahead_worker(
    settings, receive, rex
):
    from accessions.days import laboratory_today

    settings.TIME_ZONE = "America/Los_Angeles"
    lab_today = laboratory_today()
    with timezone.override("Pacific/Kiritimati"):  # UTC+14: already tomorrow there
        with pytest.raises(ValidationError) as refused_:
            receive(animals=[rex.pk], collected_on=lab_today + dt.timedelta(days=1))
    assert "collected_on" in refused_.value.message_dict


# --- M02: the account named as receiver is held until commit ------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_correction_naming_a_receiver_holds_that_persons_role(cs, make_user, receive, rex):
    row = receive(animals=[rex.pk])
    receiver = make_user("later-receiver", "technologist")
    group = Group.objects.get(name="technologist")

    def take_role_away():
        with transaction.atomic():
            sql("SET LOCAL lock_timeout = '500ms'")
            receiver.groups.remove(group)

    with ThreadPoolExecutor(1) as pool, transaction.atomic():
        correct_accession(
            actor=cs, accession_id=row.pk, expected_revision=1, reason="x", received_by=receiver
        )
        with pytest.raises(OperationalError, match="lock timeout"):
            other_thread(pool, take_role_away).result(10)


@pytest.mark.django_db
def test_a_receiver_without_a_role_or_inactive_is_refused_on_receipt_and_correction(
    cs, make_user, receive, rex
):
    row = receive(animals=[rex.pk])
    gone = make_user("gone", "client_services", is_active=False)
    for person in (make_user("nobody"), gone):
        with pytest.raises(ValidationError) as refused_:
            receive(animals=[rex.pk], received_by=person)
        assert "received_by" in refused_.value.message_dict
        with pytest.raises(ValidationError) as refused_:
            correct_accession(
                actor=cs, accession_id=row.pk, expected_revision=1, reason="x", received_by=person
            )
        assert "received_by" in refused_.value.message_dict


# --- M04: the copied species is the animal's ----------------------------------------------------


@pytest.mark.django_db
def test_a_subject_with_its_animals_species_is_accepted_and_another_refused(
    cs, farm, cow, cattle, dog
):
    insert("24-000001", 2024, 1, farm, cs)
    row = Accession.objects.get(number="24-000001")
    with pytest.raises(IntegrityError, match="species"), transaction.atomic():
        Subject.objects.create(accession=row, sequence=1, animal=cow, species=dog, sex=cow.sex)
    Subject.objects.create(accession=row, sequence=1, animal=cow, species=cattle, sex=cow.sex)


# --- M06: exact day counts ----------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("value", "unit", "days"),
    [
        ("3.21", "months", "97.704375"),
        ("0.01", "months", "0.304375"),
        ("1.25", "years", "456.5625"),
        ("0.33", "weeks", "2.31"),
        ("9999.99", "years", "3652496.3475"),
    ],
)
def test_every_estimate_of_two_decimal_places_is_kept_exactly(
    receive, clinic, dog, value, unit, days
):
    collected = dt.date(2026, 1, 10)
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000970",
        species=dog,
        estimated_age_value=Decimal(value),
        estimated_age_unit=unit,
        estimated_age_given_on=collected,
    )
    row = receive(animals=[animal.pk], collected_on=collected, received_at=utc(2026, 1, 11, 12))
    subject = Subject.objects.get(accession=row)
    assert subject.age_days == Decimal(days)
    assert (subject.estimated_age_value, subject.estimated_age_unit) == (Decimal(value), unit)


# --- M07, M08: the age is always worked from the basis copied at receipt -------------------------


@pytest.mark.django_db
def test_a_correction_uses_the_estimate_copied_at_receipt_not_the_animals_later_one(
    cs, receive, clinic, dog
):
    animal = Animal.objects.create(
        client=clinic,
        number="AN-000971",
        species=dog,
        estimated_age_value=Decimal("2"),
        estimated_age_unit="years",
        estimated_age_given_on=dt.date(2026, 1, 1),
    )
    row = receive(
        animals=[animal.pk], collected_on=dt.date(2026, 1, 1), received_at=utc(2026, 1, 2, 12)
    )
    update_animal(
        actor=cs,
        animal_id=animal.pk,
        expected_revision=1,
        reason="Revised estimate",
        estimated_age_value=Decimal("9"),
    )
    correct_accession(
        actor=cs,
        accession_id=row.pk,
        expected_revision=1,
        reason="Collection date",
        collected_on=dt.date(2026, 1, 2),
    )
    subject = Subject.objects.get(accession=row)
    assert subject.age_days == Decimal("731.5") and subject.age_text == "about 2 years"
    assert subject.estimated_age_value == Decimal("2")


@pytest.mark.django_db
def test_a_correction_onto_the_day_of_birth_gives_age_zero_and_a_day_earlier_is_refused(
    cs, receive, rex
):
    row = receive(
        animals=[rex.pk], collected_on=dt.date(2026, 1, 10), received_at=utc(2026, 1, 20, 12)
    )
    corrected = correct_accession(
        actor=cs,
        accession_id=row.pk,
        expected_revision=1,
        reason="x",
        collected_on=dt.date(2020, 1, 1),
    )
    assert corrected.subjects.get().age_text == "0 days"
    with pytest.raises(ValidationError, match="born on 2020-01-01"):
        correct_accession(
            actor=cs,
            accession_id=row.pk,
            expected_revision=2,
            reason="x",
            collected_on=dt.date(2019, 12, 31),
        )


@pytest.mark.django_db
def test_the_age_basis_copied_at_receipt_never_changes_in_the_database(receive, rex):
    row = receive(animals=[rex.pk])
    for change in (
        "birth_date = NULL",
        "estimated_age_value = 3",
        "estimated_age_given_on = current_date",
    ):
        refused(
            f"UPDATE accessions_subject SET {change} WHERE accession_id = %s",
            [row.pk],
            match="copy taken at receipt",
        )


# --- M09: a new animal of the receipt takes the submission's owner name and day -----------------


@pytest.mark.django_db
def test_a_producers_new_animal_has_no_owner_name_whatever_the_caller_gives(receive, farm, cattle):
    row = receive(
        submitter=farm,
        owner_name="",
        new_animals=[
            {
                "client_id": farm.pk,
                "species": cattle,
                "owner_name": "Someone Fixture",
                "estimated_age_given_on": dt.date(2020, 1, 1),
            }
        ],
    )
    animal = row.subjects.get().animal
    assert animal.owner_name == "" and animal.estimated_age_given_on is None


# --- M10, L02: cancelling ------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("extra", ["history = 'x'", "priority = 'stat'", "route = 'mail'"])
def test_a_cancelling_update_that_changes_a_detail_is_refused(receive, rex, cs, extra):
    row = receive(animals=[rex.pk])
    refused(
        "UPDATE accessions_accession SET status = 'cancelled', cancelled_at = now(), "
        f"cancelled_by_id = %s, cancel_reason = 'Twice', {extra} WHERE id = %s",
        [cs.pk, row.pk],
        match="nothing but its cancellation",
    )


@pytest.mark.django_db
def test_a_cancelling_update_with_its_fields_and_revision_only_is_accepted(receive, rex, cs):
    row = receive(animals=[rex.pk])
    sql(
        "UPDATE accessions_accession SET status = 'cancelled', cancelled_at = now(), "
        "cancelled_by_id = %s, cancel_reason = 'Twice', revision = revision + 1 WHERE id = %s",
        [cs.pk, row.pk],
    )
    row.refresh_from_db()
    assert row.status == "cancelled" and row.revision == 2


@pytest.mark.django_db
@pytest.mark.parametrize("blank", ["", " ", "\t\n "])
def test_the_database_refuses_a_blank_cancellation_reason(receive, rex, cs, blank):
    row = receive(animals=[rex.pk])
    refused(
        "UPDATE accessions_accession SET status = 'cancelled', cancelled_at = now(), "
        "cancelled_by_id = %s, cancel_reason = %s WHERE id = %s",
        [cs.pk, blank, row.pk],
    )


# --- M11: the demonstration at any hour ---------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("zone", "moment"),
    [
        ("America/New_York", utc(2026, 12, 8, 8, 0)),  # the hosted reset: 03:00 in New York
        ("America/Los_Angeles", utc(2026, 12, 8, 8, 1)),  # 00:01
        ("Pacific/Auckland", utc(2026, 12, 8, 10, 59)),  # 23:59
        ("UTC", utc(2027, 1, 1, 0, 0)),  # New Year's first minute
    ],
)
@pytest.mark.usefixtures("seed_before_reports")  # Ruled (26): reports
def test_the_demonstration_seeds_at_any_hour_in_any_zone(monkeypatch, settings, zone, moment):
    settings.TIME_ZONE = zone
    monkeypatch.setenv("DEMO_PASSWORD", "synthetic-test-password-only")
    monkeypatch.delenv("DEMO_ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr(timezone, "now", lambda: moment)
    call_command("seed_demo", verbosity=0)
    assert Accession.objects.count() == 6
    assert not Accession.objects.filter(received_at__gt=moment).exists()
    lab_today = moment.astimezone(timezone.get_default_timezone()).date()
    assert not Accession.objects.filter(collected_on__gt=lab_today).exists()
    assert not Animal.objects.filter(estimated_age_given_on__gt=lab_today).exists()


# --- M12: an unchanged receipt time keeps the stored instant ------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "moment",
    [
        utc(2025, 11, 2, 5, 30, 41, 250000),  # the first 01:30 in New York (EDT)
        utc(2025, 11, 2, 6, 30, 41, 250000),  # the second 01:30 (EST)
        utc(2025, 6, 15, 13, 5, 59, 999999),  # an ordinary day, the last microsecond of a minute
    ],
)
def test_a_receipt_time_left_as_drawn_keeps_its_instant(client, cs, rex, receive, settings, moment):
    settings.TIME_ZONE = "America/New_York"
    row = receive(animals=[rex.pk], collected_on=moment.date(), received_at=moment)
    client.force_login(cs)
    shown = timezone.localtime(moment).strftime("%Y-%m-%dT%H:%M")
    response = client.post(
        reverse("accessions:correct", args=[row.pk]),
        correct_data(row, received_at=shown, client_reference="Changed"),
    )
    assert response.status_code == 302, response.context["form"].errors.as_data()
    row.refresh_from_db()
    assert row.received_at == moment and row.client_reference == "Changed"


@pytest.mark.django_db
def test_a_receipt_time_edited_to_another_minute_is_taken(client, cs, rex, receive, settings):
    settings.TIME_ZONE = "America/New_York"
    moment = utc(2025, 6, 15, 13, 5, 41)
    row = receive(animals=[rex.pk], collected_on=moment.date(), received_at=moment)
    client.force_login(cs)
    response = client.post(
        reverse("accessions:correct", args=[row.pk]),
        correct_data(row, received_at="2025-06-15T09:06"),
    )
    assert response.status_code == 302
    row.refresh_from_db()
    assert row.received_at == utc(2025, 6, 15, 13, 6)


# --- M13, L03: who may be named as receiver -----------------------------------------------------


@pytest.mark.django_db
def test_a_receiver_who_lost_their_role_stays_on_an_unrelated_correction(
    client, cs, make_user, rex, receive
):
    receiver = make_user("former-receiver", "client_services")
    row = receive(animals=[rex.pk], received_by=receiver)
    receiver.groups.clear()
    client.force_login(cs)
    response = client.post(
        reverse("accessions:correct", args=[row.pk]),
        correct_data(row, client_reference="Revised"),
    )
    assert response.status_code == 302
    row.refresh_from_db()
    assert row.received_by == receiver


@pytest.mark.django_db
def test_the_receiver_choice_offers_only_people_with_a_role(client, cs, clinic, make_user):
    offered = {
        "with-role": make_user("with-role", "billing"),
        "inactive": make_user("inactive-one", "billing", is_active=False),
        "portal": make_user("portal-one", client=clinic),
        "no-role": make_user("no-role-one"),
    }
    client.force_login(cs)
    response = client.get(reverse("accessions:receive") + f"?submitter={clinic.pk}")
    field = response.context["form"].fields["received_by"]
    assert {name for name, user in offered.items() if field.queryset.filter(pk=user.pk)} == {
        "with-role"
    }
    assert 'data-vr-lookup="/lookups/role-holders/"' in response.content.decode()


# --- M14: a refused stale submission keeps what was typed ---------------------------------------


@pytest.mark.django_db
def test_an_owner_deactivated_meanwhile_is_named_and_the_input_kept(client, cs, clinic, farm, cow):
    from .test_views import receive_data, receive_url

    client.force_login(cs)
    url = receive_url(clinic, owner=farm.pk)
    data = receive_data(cs, clinic, timezone.now(), client_reference="Keep-me", animals=[cow.pk])
    type(farm).objects.filter(pk=farm.pk).update(is_active=False)
    response = client.post(url, data)
    assert response.status_code == 200
    assert "owner" in response.context["form"].errors
    assert "Keep-me" in response.content.decode()
    assert "Owner or producer organization: Choose an active organization." in (
        response.content.decode()
    )


# --- L01: the first prefix change waits too -----------------------------------------------------


@pytest.mark.django_db
def test_the_settings_row_is_made_by_the_first_receipt_without_a_prefix(make_user, receive, rex):
    assert not AccessionSettings.objects.exists()
    receive(animals=[rex.pk])
    assert list(AccessionSettings.objects.values_list("number_prefix", "revision")) == [("", 1)]
    update_numbering(
        actor=make_user("adm", "admin"), expected_revision=1, number_prefix="VD", reason="x"
    )
    assert receive(animals=[rex.pk]).number.startswith("VD")


# --- L04: the history tells two instants apart --------------------------------------------------


@pytest.mark.django_db
def test_the_history_shows_the_zone_only_when_two_times_read_the_same(
    client, cs, rex, receive, settings
):
    settings.TIME_ZONE = "America/New_York"
    row = receive(
        animals=[rex.pk], collected_on=dt.date(2025, 6, 15), received_at=utc(2025, 6, 15, 13)
    )
    correct_accession(
        actor=cs,
        accession_id=row.pk,
        expected_revision=1,
        reason="x",
        received_at=utc(2025, 6, 15, 14),
    )
    client.force_login(cs)
    history = client.get(reverse("accessions:detail", args=[row.pk])).context["history"]
    assert ("Received", "2025-06-15 09:00", "2025-06-15 10:00") in history[-1]["changes"]


# --- L05: the history keeps every digit of the receipt time -------------------------------------


@pytest.mark.django_db
def test_a_correction_keeps_both_receipt_times_to_the_microsecond(cs, receive, rex):
    first = utc(2025, 3, 12, 18, 33, 1, 987654)
    second = utc(2025, 3, 12, 18, 48, 2, 123456)
    row = receive(animals=[rex.pk], collected_on=first.date(), received_at=first)
    correct_accession(
        actor=cs, accession_id=row.pk, expected_revision=1, reason="x", received_at=second
    )
    event = AuditEvent.objects.get(action="accession.corrected")
    assert dt.datetime.fromisoformat(event.before["received_at"]) == first
    assert dt.datetime.fromisoformat(event.after["received_at"]) == second


@pytest.mark.django_db
def test_a_correction_of_microseconds_only_is_a_change(cs, receive, rex):
    first = utc(2025, 3, 12, 18, 33, 1, 987654)
    row = receive(animals=[rex.pk], collected_on=first.date(), received_at=first)
    corrected = correct_accession(
        actor=cs,
        accession_id=row.pk,
        expected_revision=1,
        reason="x",
        received_at=first.replace(microsecond=987655),
    )
    assert corrected.revision == 2


# --- Q01: the number is exactly what the formatter writes ---------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("number", "year", "sequence", "accepted"),
    [
        ("24-000001", 2024, 1, True),
        ("VD24-000001", 2024, 1, True),
        ("24-1000000", 2024, 1000000, True),
        ("24-0000001", 2024, 1, False),
        ("VD24-0000001", 2024, 1, False),
        ("24-01000000", 2024, 1000000, False),
        ("2024-000001", 2024, 1, False),
    ],
)
def test_only_the_canonical_number_is_accepted(cs, clinic, number, year, sequence, accepted):
    if accepted:
        insert(number, year, sequence, clinic, cs)
        assert Accession.objects.filter(number=number).exists()
    else:
        with pytest.raises(IntegrityError), transaction.atomic():
            insert(number, year, sequence, clinic, cs)


# --- Rule 1: primary keys never change ----------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "table",
    [
        "accessions_accession",
        "accessions_subject",
        "accessions_accessionsettings",
        "accessions_accessioncounter",
    ],
)
def test_a_rows_primary_key_never_changes(receive, rex, table):
    receive(animals=[rex.pk])
    refused(f"UPDATE {table} SET id = id + 1000")


# --- Rule 3: typed arguments --------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("flag", [1, "yes", "False", [True]])
def test_a_flag_that_is_not_a_bool_is_refused(receive, rex, flag):
    with pytest.raises(ValidationError) as refused_:
        receive(animals=[rex.pk], confirm_duplicates=flag)
    assert "confirm_duplicates" in refused_.value.message_dict
    assert not Accession.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("revision", ["1", True, 1.0, None])
def test_a_revision_that_is_not_a_whole_number_is_refused(cs, make_user, receive, rex, revision):
    row = receive(animals=[rex.pk])
    admin = make_user("adm", "admin")
    calls = (
        lambda: correct_accession(
            actor=cs, accession_id=row.pk, expected_revision=revision, reason="x", route="mail"
        ),
        lambda: cancel_accession(
            actor=cs, accession_id=row.pk, expected_revision=revision, reason="x"
        ),
        lambda: update_numbering(
            actor=admin, expected_revision=revision, number_prefix="VD", reason="x"
        ),
    )
    for call in calls:
        with pytest.raises(ValidationError) as refused_:
            call()
        assert "expected_revision" in refused_.value.message_dict
    row.refresh_from_db()
    assert row.revision == 1


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["5", True, 5.0])
def test_ids_that_are_not_whole_numbers_are_refused(cs, rex, today, bad):
    with pytest.raises(ValidationError):
        receive_accession(
            actor=cs, submitter_id=bad, animals=[rex.pk], collected_on=today, route="courier"
        )
    with pytest.raises(ValidationError):
        receive_accession(
            actor=cs,
            submitter_id=rex.client_id,
            animals=[bad],
            collected_on=today,
            route="courier",
        )


@pytest.mark.django_db
def test_iterables_are_read_once(receive, rex, dog):
    animals = (pk for pk in [rex.pk])
    rows = ({"client_id": rex.client_id, "species": dog, "name": name} for name in ["Once"])
    row = receive(animals=animals, new_animals=rows)
    assert [s.animal.name for s in row.subjects.order_by("sequence")] == ["Rex", "Once"]


# --- Rule 2: reversing the migrations -----------------------------------------------------------


def _executor():
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    return executor


def _migrate(target):
    executor = _executor()
    executor.migrate([("accessions", target)])


def _tables():
    with connection.cursor() as cursor:
        return {
            name
            for name in connection.introspection.table_names(cursor)
            if name.startswith("accessions_")
        }


LATEST = "0002_accession_database_rules"


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_reverses_and_migrates_again_cleanly():
    _migrate(None)
    assert _tables() == set()
    _migrate(LATEST)
    assert "accessions_accession" in _tables()


@pytest.mark.django_db(transaction=True)
def test_reversing_waits_for_an_open_writer_and_is_refused_once_it_commits(cs, rex, today):
    started, release = threading.Event(), threading.Event()

    def writer():
        with transaction.atomic():
            receive_accession(
                actor=cs,
                submitter_id=rex.client_id,
                animals=[rex.pk],
                collected_on=today,
                route="courier",
            )
            started.set()
            release.wait(15)

    def reverse_all():
        started.wait(15)
        threading.Timer(0.7, release.set).start()  # commits while the reverse waits on its lock
        _migrate(None)

    with ThreadPoolExecutor(2) as pool:
        first = other_thread(pool, writer)
        second = other_thread(pool, reverse_all)
        first.result(30)
        # Reversing every accession migration first unapplies each later item that builds on them;
        # on a busy machine that takes longer than half a minute before the guard refuses.
        with pytest.raises(IntegrityError, match="not reversed while they are kept"):
            second.result(120)
    assert "accessions_accession" in _tables()
    assert Accession.objects.count() == 1 and AccessionCounter.objects.get().last == 1


@pytest.mark.django_db(transaction=True)
def test_reversing_is_refused_while_only_the_history_of_accessions_is_kept(cs):
    AuditEvent.objects.create(
        actor=cs, action="accession.received", object_type="accessions.accession", object_id="1"
    )
    with pytest.raises(IntegrityError, match="not reversed while they are kept"):
        _migrate(None)
    assert "accessions_accession" in _tables()


# --- The receipt page draws its hidden fields (the duplicate confirmation's marker) -------------


@pytest.mark.django_db
def test_the_duplicate_notice_page_carries_the_marker_that_keeps_save_anyway_offered(
    client, cs, clinic, rex, dog
):
    from .test_views import receive_data, receive_url, row

    rex.identifiers.create(scheme="microchip", value="985112003456789")
    client.force_login(cs)
    data = receive_data(
        cs,
        clinic,
        timezone.now(),
        **{"animal-TOTAL_FORMS": "1"},
        **row(
            0,
            client=clinic.pk,
            species=dog.pk,
            sex="female",
            identifier_scheme="microchip",
            identifier_value="985112003456789",
        ),
    )
    response = client.post(receive_url(clinic), data)
    page = response.content.decode()
    assert response.status_code == 200 and 'name="confirm_duplicates_offered"' in page
    assert 'name="confirm_duplicates"' in page
    from .test_views import drawn_value

    confirmed = client.post(
        receive_url(clinic),
        {
            **data,
            "confirm_duplicates": "on",
            "confirm_duplicates_offered": drawn_value(response, "confirm_duplicates_offered"),
            "animal-0-confirmation": drawn_value(response, "animal-0-confirmation"),
        },
    )
    assert confirmed.status_code == 302 and Accession.objects.count() == 1


# --- Unapplying across the animals and accessions apps ------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_unapplying_animals_takes_accessions_down_in_order_and_restores(make_user):
    executor = _executor()
    plan = [
        (migration.app_label, migration.name)
        for migration, backwards in executor.migration_plan([("animals", "0002_database_rules")])
        if backwards
    ]
    assert plan == [
        # The susceptibility item's merge with the group count corrections.
        ("reports", "0023_merge_0021_group_count_corrections_0022_susceptibility"),
        ("reports", "0021_group_count_corrections"),  # the group count corrections it allows
        ("accessions", "0062_merge_0054_pool_records_0061_merge"),  # joins the pool records item
        ("accessions", "0061_merge_0053_many_animals_0060_merge"),  # joins the many-animals item
        ("accessions", "0060_merge_0052_group_subjects_0059_merge"),  # joins the groups item
        ("accessions", "0054_pool_records"),
        ("accessions", "0053_many_animals"),
        ("accessions", "0052_group_subjects"),
        ("animals", "0006_animal_groups"),
        ("animals", "0005_species_and_breed_keep_their_ids"),
        ("labels", "0002_label_database_rules"),  # the specimen labels item
        ("labels", "0001_label_size_and_prints"),
        ("external_ids", "0001_external_identifiers"),  # external identifiers item
        ("runs", "0002_run_controls_and_acceptance"),  # run controls and acceptance
        ("imports", "0001_result_file_import"),  # the result file import stands on the runs
        ("holds", "0002_run_holds"),  # run holds stand on the runs
        ("runs", "0001_runs_and_plate_layouts"),  # the runs item stands on the orders
        ("turnaround", "0002_dated_demonstration"),  # the monthly indicators item
        ("turnaround", "0001_initial"),
        # The antimicrobial susceptibility item, merged with the pathology assignments.
        ("results", "0014_merge_0012_pathology_assignments_0013_susceptibility"),
        ("reports", "0022_susceptibility"),
        ("results", "0013_susceptibility"),
        ("results", "0012_pathology_assignments"),
        ("reports", "0020_merge_0006_report_recipients_0019_merge"),
        ("reports", "0019_merge_0009_necropsy_cases_0018_merge"),  # joins the necropsy cases
        ("reports", "0009_necropsy_cases"),
        ("results", "0011_necropsy_cases"),
        ("reports", "0018_merge_0008_order_images_0017_merge"),  # joins the order images
        ("referrals", "0001_referral_laboratories"),  # after the reports wrappers it extends
        ("reports", "0008_order_images"),
        ("results", "0010_order_images"),
        ("reports", "0017_merge_0007_narrative_0016_merge"),  # joins the narrative sign-out
        ("reports", "0007_narrative"),
        ("results", "0009_narrative"),
        ("reports", "0016_merge_0006_culture_findings_0015_merge"),  # joins the culture findings
        ("reports", "0006_culture_findings"),
        ("results", "0008_culture_findings"),
        ("results", "0007_critical_results"),
        ("reports", "0005_amendment_inputs"),
        ("results", "0006_calculated_results"),
        ("results", "0005_titre_results"),
        ("reports", "0015_merge_0005_add_on_tests_0014_merge"),  # joins the add-ons
        ("reports", "0014_merge_0004_amended_reports_0013_merge"),  # joins amendments to them
        ("holds", "0001_result_holds"),
        ("reports", "0006_report_recipients"),
        ("billing", "0002_invoices"),
        ("billing", "0001_price_lists_and_charges"),  # the price lists item
        ("reports", "0005_add_on_tests"),
        ("reports", "0004_amended_reports"),
        ("retention", "0002_cancelled_records"),
        ("retention", "0001_records"),
        ("reports", "0013_merge_0003_report_notices_0012_official_forms"),  # merges the two leaves
        ("reports", "0012_official_forms"),
        ("reports", "0003_report_notices"),
        ("exports", "0001_initial"),  # the export outbox depends on released versions
        ("reports", "0002_report_rules"),  # Ruled (26): the release reports item
        ("reports", "0001_reports"),
        ("conditions", "0002_cancelled_accessions"),
        ("conditions", "0001_notification_records"),
        ("results", "0004_review_database_rules"),  # the independent review item
        ("results", "0003_review_and_completion"),
        ("results", "0002_result_database_rules"),  # the enter results item
        ("results", "0001_results"),
        ("submissions", "0001_initial"),
        ("custody", "0001_legal_cases"),  # Ruled (34): before its parent accessions 0051.
        ("accessions", "0059_merge_0053_add_on_tests_0058_merge"),
        ("accessions", "0058_merge_0052_amended_reports_0057_official_forms"),
        ("accessions", "0057_official_forms"),
        ("accessions", "0053_add_on_tests"),
        ("accessions", "0052_amended_reports"),
        (
            "accessions",
            "0051_specimen_decided_at_index",
        ),  # Ruled (26): the supervisor dashboard item
        ("accessions", "0050_report_statuses"),  # Ruled (26): the release reports item
        ("accessions", "0032_order_panel_rules"),  # the panels item
        ("accessions", "0031_order_panel"),
        ("accessions", "0030_derived_specimens"),
        ("accessions", "0021_collection_premises_rules"),
        ("accessions", "0020_accession_collection_premises"),
        ("accessions", "0006_ordered_test_database_rules"),
        ("accessions", "0005_ordered_tests"),
        ("accessions", "0004_specimen_database_rules"),
        ("accessions", "0003_specimens_and_rejection_reasons"),
        ("accessions", "0002_accession_database_rules"),
        ("accessions", "0001_accessions_and_subjects"),
        ("animals", "0004_animal_database_rules"),
        ("animals", "0003_animals_and_identifiers"),
    ]
    executor.migrate([("animals", "0002_database_rules")])
    assert _tables() == set()
    executor = _executor()
    executor.migrate(executor.loader.graph.leaf_nodes())
    assert {"accessions_subject", "accessions_bulkreceipt", "accessions_bulkrow"} <= _tables()


@pytest.mark.django_db(transaction=True)
def test_unapplying_animals_with_an_accession_is_refused_before_anything_is_dropped(cs, rex, today):
    from .migration_helpers import current_subject_columns

    # Exercise 0005's guard on its predecessor schema. With 0052 in place the
    # accession guard refuses even earlier, before animals can be reached.
    _executor().migrate([("animals", "0005_species_and_breed_keep_their_ids")])
    with current_subject_columns():
        receive_accession(
            actor=cs,
            submitter_id=rex.client_id,
            animals=[rex.pk],
            collected_on=today,
            route="courier",
        )
    with pytest.raises(IntegrityError, match="animals.0005"):
        _executor().migrate([("animals", "0002_database_rules")])
    assert "accessions_subject" in _tables() and Accession.objects.count() == 1
