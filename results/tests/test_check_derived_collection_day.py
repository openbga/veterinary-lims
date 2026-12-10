"""Independent check (2026-12-10): a result on an order of a derived specimen is judged for the
animal as copied on the accession, on the received specimen's collection day, read under the
results service's accession lock: also when that day is corrected while an entry page is open
(the received specimen's own date, or the accession's date it falls back to), and a received
specimen behaves as before. Synthetic data only."""

import datetime
import threading
import time

import pytest
from django.db import connection, connections, transaction
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.models import Accession, Subject
from accessions.services import correct_accession
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from catalog.intervals import UnitShown, create_interval
from catalog.models import Component, Unit
from results.intervals import age_days_on
from results.models import Flag, Result
from results.services import save_results
from results.tests.conftest import as_lines, claim_now

DAYS_BACK = 800


@pytest.fixture
def derive(cs, serum):
    def make(parent, kind=DerivedKind.ALIQUOT):
        return add_derived_specimen(
            actor=cs,
            parent_id=parent.pk,
            expected_revision=parent.revision,
            kind=kind,
            made_on=laboratory_today(),
            specimen_type=serum,
            type_shown=serum.name,
        )

    return make


@pytest.fixture
def collected():
    return laboratory_today() - datetime.timedelta(days=DAYS_BACK)


@pytest.fixture
def old(receive, rex, collected):
    return receive(animals=[rex], collected_on=collected)


def albumin_intervals(sup, dog, subject, ranges):
    """One albumin interval per (day, (low, high)) in `ranges`, for the dog's age on that day
    (+/- 10 days; the days are far enough apart not to overlap)."""
    albumin = Component.objects.get(code="ALB", test__code="BIOPANEL")
    unit = Unit.objects.get(pk=albumin.unit_id)
    made = {}
    for day, (low, high) in ranges:
        age = age_days_on(subject, day)
        made[day] = create_interval(
            actor=sup,
            component=albumin.pk,
            species=dog.pk,
            source="Synthetic test interval",
            valid_from=datetime.date(2000, 1, 1),
            unit_shown=UnitShown(unit.pk, unit.revision),
            age_from=str(age - 10),
            age_from_unit="days",
            age_under=str(age + 10),
            age_under_unit="days",
            low=low,
            high=high,
        )
    return made


def specimen_at_depth(derive, received, depth):
    specimen = received
    for _ in range(depth):
        specimen = derive(specimen, DerivedKind.ALIQUOT)
    return specimen


def page_drawn(order):
    """What an entry page drawn now posts back: the order's revision and its claim."""
    from accessions.order_models import OrderedTest

    return OrderedTest.objects.get(pk=order.pk).revision, claim_now(order)


@pytest.mark.django_db
@pytest.mark.parametrize("depth", [0, 1, 2])
def test_received_specimens_own_date_corrected_while_the_entry_page_is_open(
    client, cs, tech, sup, dog, add, old, derive, panel, collected, depth
):
    first, second = (
        collected + datetime.timedelta(days=100),
        collected + datetime.timedelta(days=300),
    )
    subject = old.subjects.get()
    received = add(
        accession_id=old.pk,
        subject=subject.pk,
        decision="accepted",
        collected_on=first,
        collected_shown=old.collected_on,
    )
    specimen = specimen_at_depth(derive, received, depth)
    found = albumin_intervals(
        sup, dog, subject, [(first, ("5.0", "10.0")), (second, ("25.0", "40.0"))]
    )
    (order,) = place(tech, specimen, panel)
    client.force_login(tech)
    opened = client.get(reverse("results:enter", args=[order.pk]))
    assert opened.status_code == 200 and opened.context["collected_on"] == first
    revision, shown = page_drawn(order)

    received = Specimen.objects.get(pk=received.pk)
    correct_specimen(
        actor=cs,
        specimen_id=received.pk,
        expected_revision=received.revision,
        reason="The form gave another collection day",
        collected_on=second,
        collected_shown=old.collected_on,
    )
    save_results(
        actor=tech,
        order_id=order.pk,
        expected_revision=revision,
        lines=as_lines(order, {"ALB": "24.0"}),
        shown=shown,
    )
    result = Result.objects.get(order=order, component__code="ALB")
    assert result.collected_on == second
    assert result.age_days == age_days_on(Subject.objects.get(pk=subject.pk), second)
    assert result.interval_revision == found[second].revision and result.flag == Flag.LOW
    again = client.get(reverse("results:order", args=[order.pk]))
    assert again.context["collected_on"] == second


@pytest.mark.django_db
@pytest.mark.parametrize("depth", [0, 1, 2])
def test_accessions_date_corrected_while_the_entry_page_is_open(
    client, cs, tech, sup, dog, add, old, derive, panel, collected, depth
):
    first, second = collected, collected + datetime.timedelta(days=200)
    subject = old.subjects.get()
    received = add(accession_id=old.pk, subject=subject.pk, decision="accepted")
    assert received.collected_on is None
    specimen = specimen_at_depth(derive, received, depth)
    found = albumin_intervals(
        sup, dog, subject, [(first, ("5.0", "10.0")), (second, ("25.0", "40.0"))]
    )
    (order,) = place(tech, specimen, panel)
    client.force_login(tech)
    assert client.get(reverse("results:enter", args=[order.pk])).context["collected_on"] == first
    revision, shown = page_drawn(order)

    accession = Accession.objects.get(pk=old.pk)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="The form gave another collection day",
        collected_on=second,
    )
    save_results(
        actor=tech,
        order_id=order.pk,
        expected_revision=revision,
        lines=as_lines(order, {"ALB": "41.0"}),
        shown=shown,
    )
    result = Result.objects.get(order=order, component__code="ALB")
    assert result.collected_on == second
    assert result.age_days == age_days_on(Subject.objects.get(pk=subject.pk), second)
    assert result.interval_revision == found[second].revision and result.flag == Flag.HIGH


def _waiting_on_a_lock(pid, timeout=20.0):
    deadline = time.monotonic() + timeout
    with connections["default"].cursor() as cursor:
        while time.monotonic() < deadline:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
            if row and row[0] == "Lock":
                return True
            time.sleep(0.05)
    return False


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("depth", [0, 2])
def test_a_save_waiting_for_a_correction_judges_on_the_corrected_day(
    cs, tech, sup, dog, add, old, derive, panel, collected, depth
):
    """The correction holds the accession lock and commits while the save waits for it: the save
    reads the received specimen's day after the lock, not before (rule 1)."""
    first, second = (
        collected + datetime.timedelta(days=100),
        collected + datetime.timedelta(days=300),
    )
    subject = old.subjects.get()
    received = add(
        accession_id=old.pk,
        subject=subject.pk,
        decision="accepted",
        collected_on=first,
        collected_shown=old.collected_on,
    )
    specimen = specimen_at_depth(derive, received, depth)
    found = albumin_intervals(
        sup, dog, subject, [(first, ("5.0", "10.0")), (second, ("25.0", "40.0"))]
    )
    (order,) = place(tech, specimen, panel)
    revision, shown = page_drawn(order)
    lines = as_lines(order, {"ALB": "24.0"})

    corrected, release, errors, saver_pid = threading.Event(), threading.Event(), [], []

    def correcting():
        try:
            with transaction.atomic():
                row = Specimen.objects.get(pk=received.pk)
                correct_specimen(
                    actor=cs,
                    specimen_id=row.pk,
                    expected_revision=row.revision,
                    reason="The form gave another collection day",
                    collected_on=second,
                    collected_shown=old.collected_on,
                )
                corrected.set()
                release.wait(30)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            corrected.set()
        finally:
            connection.close()

    def saving():
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                saver_pid.append(cursor.fetchone()[0])
            save_results(
                actor=tech,
                order_id=order.pk,
                expected_revision=revision,
                lines=lines,
                shown=shown,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    first_thread = threading.Thread(target=correcting)
    first_thread.start()
    assert corrected.wait(30)
    second_thread = threading.Thread(target=saving)
    second_thread.start()
    for _ in range(200):
        if saver_pid:
            break
        time.sleep(0.05)
    waited = _waiting_on_a_lock(saver_pid[0])
    release.set()
    first_thread.join(30)
    second_thread.join(30)
    assert not errors, errors
    assert waited, "the save did not wait for the correction's accession lock"
    result = Result.objects.get(order=order, component__code="ALB")
    assert result.collected_on == second
    assert result.interval_revision == found[second].revision and result.flag == Flag.LOW


@pytest.mark.django_db
def test_the_accession_history_names_a_demonstration_specimen_with_its_label(
    client, cs, tech, add, derive, accession, chem
):
    """Question (review Q5, deferred to the results item, which is now merged): the accession's
    history shows follow_orders' cause text, which names the specimen by its plain code."""
    from results.tests.conftest import enter

    root = add(decision="accepted", is_demonstration=True)
    child = derive(root)
    (order,) = place(tech, child, chem)
    enter(tech, order, {"NA": "140"})
    client.force_login(cs)
    page = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert f"Results entered for CHEM on {child.code}" in page
    assert f"Results entered for CHEM on {child.display_code}" in page
