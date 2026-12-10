"""Releases against each other and against the accession's other writers, in threads against
PostgreSQL: each waits for the accession's row lock (reports.services, step 2) and decides from what
the other committed."""

import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, connections, transaction

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.services import cancel_accession
from accessions.tests.test_order_concurrency import race
from reports import services
from reports.content import content_sha256, read_accession
from reports.models import Kind, ReportedOrder, ReportVersion
from reports.selectors import unreleased_accessions
from reports.services import ReleaseClaim, release_report
from reports.tests.conftest import claim_now, release
from reports.tests.test_database import insert, next_row
from results.tests.conftest import complete, enter, review

pytestmark = pytest.mark.django_db(transaction=True)


def drawn_release(actor, accession):
    """A release page drawn now: the claim read before either writer begins."""
    return partial(
        release_report, actor=actor, accession_id=accession.pk, shown=claim_now(accession)
    )


def test_two_releases_at_once_give_one_version(accession, reviewed_order, second, releaser):
    first, later = race(drawn_release(releaser, accession), drawn_release(releaser, accession))
    assert isinstance(first, services.Released), first
    assert isinstance(later, ValidationError), later
    assert services.RELEASED_SINCE in later.messages
    assert list(ReportVersion.objects.values_list("code", flat=True)) == [f"{accession.number}-R1"]


def test_releases_of_one_accession_take_turns_and_are_numbered_without_a_gap(
    accession, reviewed_order, second, releaser, tech, make_user
):
    """A release drawn after the first committed gets the next number, never the same."""
    other = make_user("second-releaser", "pathologist")
    from results.tests.conftest import grant_review

    other = grant_review(other)
    first = release(releaser, accession)
    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)
    review(releaser, second)
    done = release(other, accession)
    assert (first.version.number, done.version.number) == (1, 2)
    assert done.version.kind == Kind.FINAL


def test_releases_of_two_accessions_do_not_wait_for_each_other(
    accession, reviewed_order, releaser, receive, rex2, add, tech, panel, value
):
    from accessions.tests.order_fixtures import place
    from reports.tests.conftest import FULL_PANEL

    other = receive(animals=[rex2])
    specimen = add(accession_id=other.pk, subject=other.subjects.get().pk, decision="accepted")
    order = place(tech, specimen, panel)[0]
    enter(tech, order, dict(FULL_PANEL, HW=value("NEG").pk))
    complete(tech, order)
    review(releaser, order)
    held, done = threading.Event(), threading.Event()
    results = {}

    def hold():
        try:
            with transaction.atomic():
                results["first"] = drawn_release(releaser, accession)()
                held.set()
                assert done.wait(30)
        finally:
            held.set()
            connections.close_all()

    def follow():
        try:
            results["second"] = drawn_release(releaser, other)()
        finally:
            done.set()
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        opener = pool.submit(hold)
        assert held.wait(30)
        follower = pool.submit(follow)
        follower.result(30)
        opener.result(30)
    assert {version.code for version in ReportVersion.objects.all()} == {
        f"{accession.number}-R1",
        f"{other.number}-R1",
    }


def test_a_release_waits_for_a_review_and_is_refused_as_changed(
    accession, reviewed_order, second, releaser, tech
):
    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)
    claim = claim_now(accession)
    order = OrderedTest.objects.get(pk=second.pk)
    accept = partial(review, releaser, order)
    _reviewed, refused = race(
        accept,
        partial(release_report, actor=releaser, accession_id=accession.pk, shown=claim),
    )
    assert isinstance(refused, ValidationError), refused
    assert services.CHANGED in refused.messages
    assert not ReportVersion.objects.exists()
    assert OrderedTest.objects.get(pk=second.pk).status == OrderStatus.REVIEWED


def test_a_review_waits_for_a_release_which_reports_the_order_as_pending(
    accession, reviewed_order, second, releaser, tech
):
    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)
    released, reviewed = race(
        drawn_release(releaser, accession),
        partial(review, releaser, OrderedTest.objects.get(pk=second.pk)),
    )
    assert isinstance(released, services.Released), released
    assert not isinstance(reviewed, ValidationError), reviewed
    reported = ReportedOrder.objects.get(version=released.version, order=second)
    assert reported.state == "pending"
    assert OrderedTest.objects.get(pk=second.pk).status == OrderStatus.REVIEWED
    # Reviewed since: the accession has a reviewed test no version reports.
    assert list(unreleased_accessions().values_list("pk", flat=True)) == [accession.pk]


def test_a_release_beside_a_return_reports_the_returned_order_as_pending(
    accession, reviewed_order, second, releaser, tech
):
    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)
    claim = claim_now(accession)
    order = OrderedTest.objects.get(pk=second.pk)
    returned, released = race(
        partial(review, releaser, order, decision="returned", reason="Count again."),
        partial(release_report, actor=releaser, accession_id=accession.pk, shown=claim),
    )
    assert not isinstance(returned, ValidationError), returned
    # A pending test reads the same complete or returned: the release goes ahead.
    assert isinstance(released, services.Released), released
    assert OrderedTest.objects.get(pk=second.pk).status == OrderStatus.IN_PROGRESS
    assert ReportedOrder.objects.get(version=released.version, order=second).state == "pending"


def test_a_release_waits_for_a_cancellation_and_is_refused(accession, reviewed_order, releaser, cs):
    claim = claim_now(accession)
    revision = Accession.objects.get(pk=accession.pk).revision
    cancelled, refused = race(
        partial(
            cancel_accession,
            actor=cs,
            accession_id=accession.pk,
            expected_revision=revision,
            reason="Received twice by mistake.",
        ),
        partial(release_report, actor=releaser, accession_id=accession.pk, shown=claim),
    )
    assert getattr(cancelled, "status", None) == Status.CANCELLED, cancelled
    assert isinstance(refused, ValidationError), refused
    assert services.CANCELLED in refused.messages
    assert not ReportVersion.objects.exists()


def test_a_cancellation_waits_for_a_release(accession, reviewed_order, releaser, cs):
    revision = Accession.objects.get(pk=accession.pk).revision
    released, cancelled = race(
        drawn_release(releaser, accession),
        partial(
            cancel_accession,
            actor=cs,
            accession_id=accession.pk,
            expected_revision=revision,
            reason="Received twice by mistake.",
        ),
    )
    assert isinstance(released, services.Released), released
    assert getattr(cancelled, "status", None) == Status.CANCELLED, cancelled
    # The released version stays as it was released.
    assert ReportVersion.objects.get().kind == Kind.FINAL
    assert not unreleased_accessions().exists()


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_a_release_refuses_snapshot_isolation(accession, reviewed_order, releaser, isolation):
    shown = claim_now(accession)
    with pytest.raises(ValidationError) as refused, transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        release_report(actor=releaser, accession_id=accession.pk, shown=shown)
    assert services.ISOLATION in refused.value.messages
    assert not ReportVersion.objects.exists()


@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_the_database_refuses_a_version_at_snapshot_isolation(
    accession, reviewed_order, second, releaser, isolation
):
    preliminary = release(releaser, accession).version
    row = next_row(preliminary)
    with pytest.raises(DatabaseError, match="READ COMMITTED"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        insert(row)
    assert ReportVersion.objects.count() == 1


def test_the_claim_is_the_copy_read_now(accession, reviewed_order, releaser):
    reading = read_accession(accession.pk)
    assert claim_now(accession) == ReleaseClaim(content_sha256(reading.content), 0)
