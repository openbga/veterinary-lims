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
from accessions.services import REPORT_RELEASED, cancel_accession
from accessions.tests.test_order_concurrency import race
from reports import services
from reports.content import content_sha256, read_accession
from reports.models import Kind, ReportedOrder, ReportVersion
from reports.selectors import unreleased_accessions
from reports.services import ReleaseClaim, release_report
from reports.tests.conftest import claim_now, release
from reports.tests.test_database import insert, next_row
from results import reviews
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
    # The release moved the accession to Preliminary (a new revision): the review page drawn
    # before it is refused as changed, and nothing is saved; reviewed again, it is accepted.
    assert isinstance(reviewed, ValidationError), reviewed
    assert reviews.ACCESSION_CHANGED in reviewed.messages
    assert OrderedTest.objects.get(pk=second.pk).status == OrderStatus.COMPLETE
    reported = ReportedOrder.objects.get(version=released.version, order=second)
    assert reported.state == "pending"
    review(releaser, OrderedTest.objects.get(pk=second.pk))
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
    # Refused: drawn before the release, and an accession with a released version is not
    # cancelled (accessions.services.REPORT_RELEASED) whatever the form showed.
    assert isinstance(cancelled, ValidationError), cancelled
    assert Accession.objects.get(pk=accession.pk).status == Status.FINAL
    held = Accession.objects.get(pk=accession.pk)
    with pytest.raises(ValidationError) as refused:
        cancel_accession(
            actor=cs, accession_id=accession.pk, expected_revision=held.revision, reason="Again."
        )
    assert REPORT_RELEASED in refused.value.messages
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


def test_the_release_page_draws_and_claims_one_reading(
    client, accession, reviewed_order, second, releaser, tech, monkeypatch
):
    """Rule 30: a review committed on another connection while the page is drawn changes neither
    what the page shows nor what its claim vouches for; posting it is refused as changed."""
    from django.urls import reverse

    from reports import views
    from reports.forms import parse_claim

    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)
    before = claim_now(accession)
    original = views.accession_versions

    def commit_between(*args, **kwargs):
        def other_connection():
            try:
                review(releaser, OrderedTest.objects.get(pk=second.pk))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(1) as pool:
            pool.submit(other_connection).result(30)
        return original(*args, **kwargs)

    monkeypatch.setattr(views, "accession_versions", commit_between)
    client.force_login(releaser)
    url = reverse("reports:release", kwargs={"pk": accession.pk})
    page = client.get(url)
    monkeypatch.setattr(views, "accession_versions", original)
    assert OrderedTest.objects.get(pk=second.pk).status == OrderStatus.REVIEWED
    shown = parse_claim(page.context["form"]["shown"].value(), accession.pk)
    assert shown == before  # the claim is of the copy drawn, from before the review
    assert not page.context["is_final"]  # and the page shows that same copy
    titre = next(
        test
        for specimen in page.context["report"]["specimens"]
        for test in specimen["tests"]
        if test["code"] == "TITRE"
    )
    assert titre["state"] == "pending"
    response = client.post(url, {"shown": page.context["form"]["shown"].value()})
    assert services.CHANGED in response.context["form"].non_field_errors()
    assert not ReportVersion.objects.exists()


def test_releases_beside_reviews_comments_and_downloads_never_deadlock(
    accession, reviewed_order, second, releaser, tech
):
    """Rule 5: ordinary operations at once, several rounds; none waits in a cycle."""
    from django.db import OperationalError

    from reports.selectors import version_file
    from results.tests.conftest import write_comment

    first = release(releaser, accession).version
    enter(tech, second, {"RESULT": "1:32"})
    complete(tech, second)
    failures = []

    def run(work):
        try:
            for _ in range(4):
                try:
                    work()
                except ValidationError:
                    pass  # refused as changed or as nothing new: an ordinary outcome
        except OperationalError as exc:
            failures.append(exc)
        finally:
            connections.close_all()

    def releases():
        drawn_release(releaser, accession)()

    def comments():
        from results.models import OrderComment

        held = OrderComment.objects.filter(order_id=second.pk).first()
        text = f"Synthetic comment {held.revision + 1 if held else 1}."
        write_comment(tech, second, text, reason="Synthetic change." if held else "")

    def downloads():
        assert version_file(first.pk) is not None  # what a download reads

    def reviews():
        order = OrderedTest.objects.get(pk=second.pk)
        if order.status == OrderStatus.COMPLETE:
            review(releaser, order)

    with ThreadPoolExecutor(4) as pool:
        for future in [pool.submit(run, work) for work in (releases, comments, downloads, reviews)]:
            future.result(60)
    assert not failures, failures
    numbers = list(
        ReportVersion.objects.filter(accession=accession)
        .order_by("number")
        .values_list("number", flat=True)
    )
    assert numbers == list(range(1, len(numbers) + 1))
