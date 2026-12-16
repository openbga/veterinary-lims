"""Synthetic demonstration counts do not change the portal audience or mail queue."""

from datetime import datetime, timedelta

import pytest
from django.db import connection, transaction

from accessions.days import laboratory_today
from accessions.models import Accession
from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from accounts.models import User
from core import demo
from core.audit import record_event
from core.models import AuditEvent, Lab
from indicators.models import MonthlyRevision
from indicators.months import previous
from indicators.seed import REFERENCES
from jobs.actor import system_account_id
from jobs.models import Notice
from reports.models import ReportVersion
from reports.notices import TOPIC
from reports.portal import portal_readers
from reports.tests.conftest import finish
from reports.tests.test_seed import run_seed

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def laboratory():
    # The demonstration must set up its own laboratory.
    return None


def test_two_dated_submissions_every_measure_and_unchanged_audience(monkeypatch, mailoutbox):
    out = run_seed(monkeypatch)
    assert "Left out" not in out, out
    assert MonthlyRevision.objects.count() == 12
    assert not MonthlyRevision.objects.exclude(actor_id=system_account_id(), number=1).exists()
    second = previous(previous(laboratory_today().replace(day=1)))
    previous_counts = list(MonthlyRevision.objects.values())
    for first, reference in zip((previous(second), second), REFERENCES, strict=True):
        accession = Accession.objects.get(client_reference=reference)
        assert accession.submitter_site.code == "SOUTH"
        versions = ReportVersion.objects.filter(accession=accession)
        assert versions.count() == 2 and versions.filter(amendment__isnull=False).count() == 1
        order = OrderedTest.objects.get(accession=accession)
        completion = order.turnaround_completion.completed_at
        first_version, amended = versions.order_by("number")
        assert order.ordered_at + timedelta(hours=1) == completion
        assert order.completions.get().completed_at == completion
        event = AuditEvent.objects.get(
            object_type="accessions.orderedtest",
            object_id=str(order.pk),
            action="orderedtest.completed",
        )
        assert datetime.fromisoformat(event.after["completed_at"]) == completion
        assert accession.received_at <= order.specimen.decided_at <= order.ordered_at
        assert completion < order.reviews.get().reviewed_at < first_version.released_at
        assert first_version.released_at < amended.amendment.opened_at < amended.released_at
        assert not portal_readers(accession).exists()
        assert not Notice.objects.filter(topic=TOPIC, object_id__in=versions.values("pk")).exists()
        count = MonthlyRevision.objects.get(month=first)
        totals = count.totals
        assert totals["received"] == totals["reviewed"] == totals["finished"] == 1
        assert totals["decided"] == totals["decisions"] == 3
        assert totals["deviation"] == totals["rejected"] == 1
        assert totals["amended"] == 1 and totals["released"] == 2
        assert totals["sections"]["MOLDX"]["finished"] == 1
        assert totals["sections"]["MOLDX"]["on-time"] == totals["on-time"] == int(first == second)
        assert set(
            count.members.filter(family="versions").values_list("record_id", flat=True)
        ) == set(versions.values_list("pk", flat=True))
    run_seed(monkeypatch)
    assert list(MonthlyRevision.objects.values()) == previous_counts
    assert User.objects.filter(pk=system_account_id(), is_active=False).exists()
    assert not mailoutbox


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("installation", ("unsealed", "existing", "ordinary-specimen"))
def test_marker_alone_cannot_backdate_a_real_or_existing_lab_order(
    installation,
    period,
    receive,
    rex,
    add,
    tech,
    titre,
    releaser,
    sup,
):
    def create_lab():
        lab = Lab.objects.create(pk=1, name="Synthetic Laboratory")
        if installation != "unsealed":
            record_event(
                actor=sup, action=demo.SEAL_ACTION, obj=lab, after={"seal": demo.seal_for(lab, sup)}
            )
            assert demo.is_sealed(lab)
        return lab

    if installation == "existing":
        with transaction.atomic():
            create_lab()
    with transaction.atomic(), connection.cursor() as cursor:
        if installation != "existing":
            create_lab()
        accession = receive(animals=[rex])
        specimen = add(
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            decision="accepted",
            is_demonstration=installation != "ordinary-specimen",
        )
        (order,) = place(tech, specimen, titre)
        cursor.execute(
            "SELECT set_config('openbga.indicator_example_order', %s, true)", [str(order.pk)]
        )
        cursor.execute("SELECT clock_timestamp()")
        (before,) = cursor.fetchone()
        finish(order, tech, releaser)
        cursor.execute("SELECT clock_timestamp()")
        (after,) = cursor.fetchone()
        assert order.ordered_at + timedelta(hours=1) < before
        assert before <= order.turnaround_completion.completed_at <= after


def test_seed_guard_recognizes_released_savepoints_and_ignores_ancient_transactions():
    with connection.cursor() as cursor:
        cursor.execute("CREATE TEMPORARY TABLE example_stamp (n integer) ON COMMIT DROP")
        cursor.execute("INSERT INTO example_stamp VALUES (0)")
        # The seed uses many services, each in its own savepoint. Keep going past
        # PostgreSQL's 64 cached subtransaction IDs.
        for n in range(1, 81):
            with transaction.atomic():
                cursor.execute("INSERT INTO example_stamp VALUES (%s)", [n])
        cursor.execute("SELECT count(*) FROM example_stamp WHERE turnaround_seed_write(xmin)")
        assert cursor.fetchone() == (81,)
        cursor.execute(
            """
            SELECT turnaround_seed_write('0'), turnaround_seed_write('1'),
                   turnaround_seed_write('2'),
                   turnaround_seed_write(((current_id + 4294967295) % 4294967296)::text::xid),
                   turnaround_seed_write(((current_id + 1000000000) % 4294967296)::text::xid)
            FROM (SELECT pg_current_xact_id()::text::bigint AS current_id) ids
            """
        )
        assert cursor.fetchone() == (False, False, False, False, False)
