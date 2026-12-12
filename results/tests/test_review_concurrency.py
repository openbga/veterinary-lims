"""Independent review at the same moment as other changes, on PostgreSQL: a review against a
correction of the values, two reviewers, a review against a return, an entrant who becomes a
changer after the page was opened, a review against a comment, against the loss of the capability
and against raw SQL; the lock order (nothing below the accession held while waiting for it); and a
stress run of entry, completion, comments, reviews and returns with no deadlock.

Each interleaving is forced: the first change is kept open in a thread, the second is started and
seen waiting on a lock, then the first commits (accessions.tests.test_order_concurrency.race).
Each page is drawn before the race (its revision and claim read then).

STRESS_SECONDS (default 8) sets how long the stress run lasts.
"""

import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, OperationalError, connection

from accessions.order_models import OrderedTest, OrderStatus
from accessions.specimen_models import Specimen
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import (
    backend_pid,
    free,
    hold_accession,
    in_thread,
    refusal,
)
from results import reviews, services
from results.models import OrderComment, Result, Review
from results.permissions import REVIEW_CAPABILITY
from results.tests.conftest import (
    FULL_PANEL,
    claim_now,
    complete,
    enter,
    review_claim,
    write_comment,
)

pytestmark = pytest.mark.django_db(transaction=True)

# How long a race waits for a lock or for its other side: generous, so that a loaded machine never
# fails a race that is only slow (push rule: no deadline under 30 s on a wait for a lock).
WAIT = 60


def waiting_on_a_lock(pid, seconds=WAIT):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", [pid])
            row = cursor.fetchone()
        if row and row[0] == "Lock":
            return True
        time.sleep(0.02)
    return False


def race(first, second, during=None):
    """accessions.tests.test_order_concurrency.race with this module's WAIT: run `first` in a
    transaction kept open, `second` meanwhile in another until it is seen waiting on a lock, then
    let `first` commit. `during`, when given, is called once `second` is seen waiting. Returns
    (first's result, second's result); a ValidationError or PermissionDenied raised by either is
    returned in its place."""
    from django.db import transaction

    held, release = threading.Event(), threading.Event()
    pids, failed = {}, []

    def hold():
        try:
            with transaction.atomic():
                result = first()
                held.set()
                assert release.wait(WAIT), "the first change was never released"
            return result
        except (ValidationError, PermissionDenied) as error:
            failed.append(error)
            return error
        finally:
            held.set()

    def next_in_line():
        pids["second"] = backend_pid()
        return refusal(second)()

    with ThreadPoolExecutor(2) as pool:
        opener = in_thread(pool, hold)
        assert held.wait(WAIT)
        assert not failed, f"the first change was refused: {failed}"
        follower = in_thread(pool, next_in_line)
        deadline = time.monotonic() + WAIT
        while "second" not in pids and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            assert waiting_on_a_lock(pids["second"]), "the second change did not wait"
            if during is not None:
                during()
        finally:
            release.set()
        return opener.result(WAIT), follower.result(WAIT)


RETURN_WHY = "Synthetic reason: the ratio reads high for this glucose."


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


def reviewing(actor, order, decision="accepted", reason="", **kwargs):
    """A review as a page drawn now would post it, drawn now (before the race)."""
    revision = kwargs.pop("expected_revision", OrderedTest.objects.get(pk=order.pk).revision)
    shown = review_claim(order)
    return lambda: reviews.review_order(
        actor=actor,
        order_id=order.pk,
        expected_revision=revision,
        shown=shown,
        decision=decision,
        reason=reason,
    )


def correcting(actor, order, values, reason="Synthetic reason: read again."):
    revision = OrderedTest.objects.get(pk=order.pk).revision
    shown = claim_now(order)
    return lambda: enter(
        actor, order, values, expected_revision=revision, shown=shown, reason=reason
    )


def messages(error):
    return error.messages


def test_a_review_against_a_correction_under_way_is_refused(done, reviewer, sup):
    first, outcome = race(correcting(sup, done, {"ALB": "29.0"}), reviewing(reviewer, done))
    assert not isinstance(first, Exception), first
    assert isinstance(outcome, ValidationError) and reviews.ORDER_CHANGED in messages(outcome)
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.COMPLETE
    assert not Review.objects.exists()


def test_a_correction_against_a_review_under_way_is_refused(done, reviewer, sup):
    first, outcome = race(reviewing(reviewer, done), correcting(sup, done, {"ALB": "29.0"}))
    assert not isinstance(first, Exception), first
    assert isinstance(outcome, ValidationError)
    assert services.REVIEWED in messages(outcome)
    assert Result.objects.get(order=done, component__code="ALB").value_text == "31.5"
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.REVIEWED


def test_two_reviewers_at_once_one_decides(authorize_review, done, reviewer, sup):
    other = authorize_review(sup)
    first, outcome = race(reviewing(reviewer, done), reviewing(other, done))
    assert not isinstance(first, Exception), first
    assert isinstance(outcome, ValidationError)
    assert reviews.ORDER_CHANGED in messages(outcome)
    assert reviews.ALREADY_REVIEWED in messages(outcome)
    (only,) = Review.objects.all()
    assert only.reviewed_by == reviewer


def test_a_review_against_a_return_under_way(authorize_review, done, reviewer, sup):
    other = authorize_review(sup)
    first, outcome = race(reviewing(other, done, "returned", RETURN_WHY), reviewing(reviewer, done))
    assert not isinstance(first, Exception), first
    assert isinstance(outcome, ValidationError)
    assert reviews.ORDER_CHANGED in messages(outcome)
    assert reviews.NOT_COMPLETE in messages(outcome)
    (only,) = Review.objects.all()
    assert (only.decision, only.reviewed_by) == ("returned", other)
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.IN_PROGRESS


def test_a_return_against_an_acceptance_under_way(authorize_review, done, reviewer, sup):
    other = authorize_review(sup)
    _, outcome = race(reviewing(reviewer, done), reviewing(other, done, "returned", RETURN_WHY))
    assert isinstance(outcome, ValidationError)
    assert reviews.ALREADY_REVIEWED in messages(outcome)
    assert list(Review.objects.values_list("decision", flat=True)) == ["accepted"]


def test_an_entrant_who_becomes_a_changer_after_opening_the_page_is_refused(
    authorize_review, done, sup
):
    """The supervisor opens the review page while no value is theirs, then changes a value in
    another tab. Their review, whichever revision it carries, waits for the change and reads the
    authors under the order's lock once it has committed."""
    changer = authorize_review(sup)
    drawn_before = reviewing(changer, done)
    after = OrderedTest.objects.get(pk=done.pk).revision + 1  # the change's revision
    drawn_after = reviewing(changer, done, expected_revision=after)
    _, outcome = race(correcting(changer, done, {"GLU": "5.40"}), drawn_before)
    assert isinstance(outcome, ValidationError)
    assert reviews.AUTHOR in messages(outcome) and reviews.ORDER_CHANGED in messages(outcome)
    with pytest.raises(ValidationError) as refused:
        drawn_after()
    assert refused.value.messages == [reviews.AUTHOR]
    assert not Review.objects.exists()


def test_a_review_against_a_change_by_the_reviewer_under_way_reads_it(authorize_review, done, sup):
    """The same with the page drawn at the revision the change leaves: only the author rule
    refuses, decided from a reading taken after the wait."""
    changer = authorize_review(sup)
    after = OrderedTest.objects.get(pk=done.pk).revision + 1
    _, outcome = race(
        correcting(changer, done, {"GLU": "5.40"}),
        reviewing(changer, done, expected_revision=after),
    )
    assert isinstance(outcome, ValidationError) and messages(outcome) == [reviews.AUTHOR]


def test_a_review_against_a_comment_under_way_is_refused(done, reviewer, tech):
    _, outcome = race(
        lambda: write_comment(tech, done, "Synthetic comment written meanwhile."),
        reviewing(reviewer, done),
    )
    assert isinstance(outcome, ValidationError) and reviews.COMMENT_CHANGED in messages(outcome)
    assert not Review.objects.exists()


def test_a_comment_against_an_acceptance_under_way_is_refused(done, reviewer, tech):
    _, outcome = race(
        reviewing(reviewer, done),
        lambda: write_comment(tech, done, "Synthetic comment written meanwhile."),
    )
    assert isinstance(outcome, ValidationError) and services.REVIEWED in messages(outcome)
    assert not OrderComment.objects.exists()


def test_a_review_waits_for_the_capability_s_removal_and_is_refused(done, reviewer):
    permission = Permission.objects.get(
        content_type__app_label="accounts", codename=REVIEW_CAPABILITY
    )
    _, outcome = race(
        lambda: reviewer.user_permissions.remove(permission), reviewing(reviewer, done)
    )
    assert isinstance(outcome, PermissionDenied)
    assert not Review.objects.exists()


def test_a_completion_against_a_return_under_way(done, reviewer, tech):
    """A completion drawn on the complete order (a second tab) waits for the return and is
    refused as changed; the order stays returned."""
    revision = OrderedTest.objects.get(pk=done.pk).revision
    _, outcome = race(
        reviewing(reviewer, done, "returned", RETURN_WHY),
        lambda: complete(tech, done, expected_revision=revision),
    )
    assert isinstance(outcome, ValidationError) and services.ORDER_CHANGED in messages(outcome)
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.IN_PROGRESS


def test_raw_sql_changing_a_value_as_the_reviewer_refuses_the_review(authorize_review, done, sup):
    """Bypassing the service: a value changed by raw SQL in the reviewer's name, kept open, holds
    the order (the database's lock rule); the review waits and reads its author once committed."""
    changer = authorize_review(sup)
    line = Result.objects.get(order=done, component__code="NOTE")
    statement = (
        "UPDATE results_result SET value_text = 'By hand.', revision = 2, changed_by_id = %s, "
        "changed_at = now() WHERE id = %s;"
        "INSERT INTO results_resultrevision (result_id, number, kind, reason, changed_at, "
        "changed_by_id, value_text, qualifier, value_decimal, not_done_reason, unit_id, "
        "unit_symbol, collected_on, age_days, judgement, interval_revision, interval_low, "
        "interval_high, interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo) "
        "SELECT id, 2, kind, 'By hand.', changed_at, changed_by_id, value_text, qualifier, "
        "value_decimal, not_done_reason, unit_id, unit_symbol, collected_on, age_days, "
        "judgement, interval_revision, interval_low, interval_high, interval_unit_symbol, "
        "interval_is_demo, flag, choice_id, is_demo FROM results_result WHERE id = %s"
    )

    def raw():
        with connection.cursor() as cursor:
            cursor.execute(statement, [changer.pk, line.pk, line.pk])

    _, outcome = race(raw, reviewing(changer, done))
    assert isinstance(outcome, ValidationError) and messages(outcome) == [reviews.AUTHOR]
    assert not Review.objects.exists()


def test_raw_sql_reviewing_against_a_correction_under_way_reads_it(done, reviewer, tech):
    """A review written by raw SQL waits for a correction under way (each holds the order) and,
    once it has committed, is refused at the revision it named."""
    revision = OrderedTest.objects.get(pk=done.pk).revision

    def raw_review():
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO results_review (order_id, number, decision, reason, order_revision, "
                "reviewed_at, reviewed_by_id) VALUES (%s, 1, 'accepted', '', %s, now(), %s);"
                "UPDATE accessions_orderedtest SET status = 'reviewed', revision = revision + 1 "
                "WHERE id = %s",
                [done.pk, revision, reviewer.pk, done.pk],
            )

    with pytest.raises(DatabaseError) as exc:
        race(correcting(tech, done, {"ALB": "30.5"}), raw_review)
    assert "revision of the order" in str(exc.value)
    assert not Review.objects.exists()


def test_a_review_waits_for_the_accession_before_it_takes_anything_below(done, reviewer, tech):
    write_comment(tech, done, "Synthetic comment.")
    seen = {}

    def during():
        seen["specimen"] = free(Specimen, done.specimen_id)
        seen["order"] = free(OrderedTest, done.pk)
        seen["comment"] = free(OrderComment, *OrderComment.objects.values_list("pk", flat=True))

    _, outcome = race(hold_accession(done.accession_id), reviewing(reviewer, done), during=during)
    assert not isinstance(outcome, Exception), outcome
    assert seen == {"specimen": True, "order": True, "comment": True}


# --- Stress ---------------------------------------------------------------------------------------


def _is_deadlock(error):
    return getattr(error.__cause__, "sqlstate", None) in ("40P01",)


def test_entry_completion_comments_and_reviews_at_once_never_deadlock(
    authorize_review, make_result_user, receive, rex, cs, sup, tech, serum, panel, value
):
    from accessions.specimens import add_specimen

    seconds = float(os.environ.get("STRESS_SECONDS", "8"))
    entrants = [tech, make_result_user("t2", "technologist")]
    reviewers = [
        authorize_review(make_result_user("r1", "pathologist")),
        authorize_review(make_result_user("r2", "supervisor")),
    ]
    for _ in range(4):
        accession = receive(animals=[rex])
        for _ in range(4):
            specimen = add_specimen(
                actor=cs,
                accession_id=accession.pk,
                subject=accession.subjects.get().pk,
                specimen_type=serum.pk,
                type_shown=serum.name,
                coolant_state="cold",
                decision="accepted",
            )
            place(cs, specimen, panel)
    full = dict(FULL_PANEL, HW=value("NEG").pk)
    counts = {"done": 0, "refused": 0, "deadlocks": 0, "errors": [], "by_kind": {}}
    lock = threading.Lock()
    stop = time.monotonic() + seconds

    def pick(status, rng):
        rows = list(OrderedTest.objects.filter(test=panel, status__in=status).order_by("pk")[:4])
        return rng.choice(rows) if rows else None

    def one(kind, rng):
        """One operation of `kind`; False when there was nothing to do it on."""
        if kind == "enter":
            found = pick(("ordered", "in_progress", "complete"), rng)
            if found is not None:
                values = rng.choice(
                    [full, {"ALB": f"{rng.randint(10, 60)}.{rng.randint(0, 9)}"}, {"NOTE": "N."}]
                )
                held = Result.objects.filter(order=found).exists()
                enter(
                    rng.choice(entrants),
                    found,
                    values,
                    reason="Stress run." if held else "",
                )
        elif kind == "complete":
            found = pick(("in_progress",), rng)
            if found is not None:
                complete(rng.choice(entrants), found)
        elif kind == "comment":
            found = pick(("ordered", "in_progress", "complete"), rng)
            if found is not None:
                current = OrderComment.objects.filter(order=found).first()
                write_comment(
                    rng.choice(entrants),
                    found,
                    f"Stress comment {rng.randint(1, 10**6)}.",
                    reason="Stress run." if current else "",
                )
        elif kind in ("accept", "return"):
            found = pick(("complete",), rng)
            if found is not None:
                decision = "accepted" if kind == "accept" else "returned"
                reviewing(
                    rng.choice(reviewers),
                    found,
                    decision,
                    RETURN_WHY if decision == "returned" else "",
                )()
        return found is not None

    def worker(seed, kinds):
        rng = random.Random(seed)
        while time.monotonic() < stop:
            kind = rng.choice(kinds)
            try:
                ran = one(kind, rng)
            except ValidationError, PermissionDenied:
                outcome = "refused"
            except OperationalError as error:
                outcome = "deadlocks" if _is_deadlock(error) else "errors"
                if outcome == "errors":
                    with lock:
                        counts["errors"].append(repr(error))
                    continue
            except Exception as error:
                with lock:
                    counts["errors"].append(repr(error))
                continue
            else:
                outcome = "done" if ran else "idle"
            with lock:
                counts[outcome] = counts.get(outcome, 0) + 1
                if outcome == "done":
                    counts["by_kind"][kind] = counts["by_kind"].get(kind, 0) + 1

    plans = [
        ("enter", "complete", "return"),
        ("enter", "accept", "comment"),
        ("complete", "return", "enter"),
        ("accept", "comment", "enter"),
        ("return", "complete", "accept"),
        ("comment", "enter", "complete"),
    ]
    with ThreadPoolExecutor(len(plans)) as pool:
        futures = [in_thread(pool, lambda s=s, k=k: worker(s, k)) for s, k in enumerate(plans)]
        for future in futures:
            future.result(seconds + 60)
    print(f"review stress {seconds:g}s: {counts}")  # shown with -rP, for the handoff's counts
    assert counts["deadlocks"] == 0, counts
    assert counts["errors"] == [], counts
    assert all(counts["by_kind"].get(kind, 0) > 0 for kind in ("accept", "return")), counts
    # Every reviewed order is reviewed by a review that accepts it, by nobody who entered a value.
    from results.selectors import value_authors

    for order in OrderedTest.objects.filter(status=OrderStatus.REVIEWED):
        latest = order.reviews.order_by("-number").first()
        assert latest.decision == "accepted"
        assert latest.reviewed_by_id not in value_authors(order)


def test_the_review_page_shows_and_claims_from_one_reading(
    client, done, reviewer, tech, monkeypatch
):
    """Rule 30: a comment committed by a second connection while the page is being drawn is
    neither shown nor claimed; the page posted as drawn is refused as changed."""
    from django.urls import reverse

    from accessions.tests.test_views import drawn_value
    from results import review_views

    url = reverse("results:review", args=[done.pk])
    meanwhile = "Synthetic comment committed while the page was drawn."
    real = review_views.latest_completion

    def commit_meanwhile(order):
        with ThreadPoolExecutor(1) as pool:
            in_thread(pool, lambda: write_comment(tech, done, meanwhile)).result(WAIT)
        return real(order)

    monkeypatch.setattr(review_views, "latest_completion", commit_meanwhile)
    client.force_login(reviewer)
    page = client.get(url)
    content = page.content.decode()
    assert meanwhile not in content and "No comment on this order." in content
    shown = drawn_value(page, "shown")
    assert shown.endswith(" c0")
    assert OrderComment.objects.get(order=done).revision == 1  # it did commit
    monkeypatch.undo()
    refused = client.post(
        url,
        {
            "expected_revision": drawn_value(page, "expected_revision"),
            "shown": shown,
            "decision": "accepted",
        },
    )
    assert reviews.COMMENT_CHANGED in refused.context["form"].non_field_errors()
    assert meanwhile in refused.content.decode()  # the page drawn again shows it
    assert not Review.objects.exists()


def _moving_the_collection_day(cs, order):
    from datetime import timedelta

    from accessions.models import Accession
    from accessions.services import correct_accession

    accession = Accession.objects.get(pk=order.accession_id)
    return lambda: correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic reason: the requisition gives another day.",
        collected_on=accession.collected_on - timedelta(days=1),
    )


def test_a_correction_of_the_collection_day_against_an_acceptance_under_way(done, reviewer, cs):
    """Ruled (Q4): the correction waits for the accession the review holds, reads the order
    reviewed and is refused."""
    from accessions.models import Accession
    from accessions.orders import REVIEWED_FACTS_CHANGED

    day = Accession.objects.get(pk=done.accession_id).collected_on
    first, outcome = race(reviewing(reviewer, done), _moving_the_collection_day(cs, done))
    assert not isinstance(first, Exception), first
    assert isinstance(outcome, ValidationError)
    assert outcome.messages == [REVIEWED_FACTS_CHANGED.format(names=done.test_code)]
    assert Accession.objects.get(pk=done.accession_id).collected_on == day


def test_an_acceptance_against_a_correction_of_the_collection_day_under_way(done, reviewer, cs):
    """The other way round: the review drawn before the correction waits and is refused as the
    accession corrected since the page was shown."""
    first, outcome = race(_moving_the_collection_day(cs, done), reviewing(reviewer, done))
    assert not isinstance(first, Exception), first
    assert isinstance(outcome, ValidationError)
    assert reviews.ACCESSION_CHANGED in outcome.messages
    assert not Review.objects.exists()
