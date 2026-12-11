"""Q4 on PostgreSQL: review and collection-day correction in both arrival orders."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import connection

from accessions.days import laboratory_date
from accessions.derived import add_derived_specimen
from accessions.models import Accession, Subject
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import REVIEWED_FACTS_CHANGED
from accessions.services import correct_accession
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import backend_pid
from core.models import AuditEvent
from results import reviews
from results.models import Result, ResultRevision, Review
from results.review_models import Decision
from results.tests.test_review_concurrency import race, reviewing

pytestmark = pytest.mark.django_db(transaction=True)

CORRECTION_REASON = "Synthetic: the source document shows the preceding collection day."


def race_at_accession(first, second, accession_id):
    """Prove the follower is waiting for the leader's lock on this accession."""
    latest_statement = None
    pids = {}

    def record_sql(execute, sql, params, many, context):
        nonlocal latest_statement
        latest_statement = (sql, params)
        return execute(sql, params, many, context)

    def lead():
        pids["leader"] = backend_pid()
        return first()

    def follow():
        pids["follower"] = backend_pid()
        with connection.execute_wrapper(record_sql):
            return second()

    def check_wait():
        assert pids["leader"] != pids["follower"]
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_blocking_pids(%s)", [pids["follower"]])
            assert pids["leader"] in cursor.fetchone()[0]
        sql, params = latest_statement
        assert f'FROM "{Accession._meta.db_table}"' in sql
        assert "FOR UPDATE" in sql
        assert params == (accession_id,)

    return race(lead, follow, during=check_wait)


@pytest.mark.parametrize("review_first", [True, False], ids=["review-first", "correction-first"])
@pytest.mark.parametrize("correction_target", ["accession", "received-ancestor"])
def test_review_and_collection_day_correction_serialize_on_the_accession(
    cs, tech, reviewer, specimen, panel, serum, complete_order_of, review_first, correction_target
):
    received = Specimen.objects.select_related("accession", "subject").get(pk=specimen.pk)
    accession = received.accession
    original_day = received.collection_date
    corrected_day = original_day - timedelta(days=1)
    original_age = received.subject.age_days
    assert original_age is not None

    if correction_target == "accession":
        order_specimen = received
        target = accession
        correct = correct_accession
        target_args = {"accession_id": accession.pk}
        stale_message = reviews.ACCESSION_CHANGED
    else:
        order_specimen = add_derived_specimen(
            actor=cs,
            parent_id=received.pk,
            expected_revision=received.revision,
            kind=DerivedKind.ALIQUOT,
            made_on=laboratory_date(accession.received_at),
            specimen_type=serum,
            type_shown=serum.name,
        )
        target = received
        correct = correct_specimen
        target_args = {"specimen_id": received.pk, "collected_shown": accession.collected_on}
        stale_message = reviews.SPECIMEN_CHANGED

    done = complete_order_of(place(tech, order_specimen, panel)[0])
    target.refresh_from_db()
    target_revision = target.revision
    target_day_before = target.collected_on
    assert done.status == OrderStatus.COMPLETE
    accept = reviewing(reviewer, done)

    def correct_day():
        return correct(
            actor=cs,
            expected_revision=target_revision,
            collected_on=corrected_day,
            reason=CORRECTION_REASON,
            **target_args,
        )

    results = Result.objects.filter(order=done).order_by("pk")
    revisions = ResultRevision.objects.filter(result__order=done).order_by("pk")
    results_before = list(results.values())
    revisions_before = list(revisions.values())
    glucose = results.get(component__code="GLU")
    assert (glucose.collected_on, glucose.age_days) == (original_day, original_age)
    audit_before = list(AuditEvent.objects.values_list("pk", flat=True))

    first, second = (accept, correct_day) if review_first else (correct_day, accept)
    winner, refusal = race_at_accession(first, second, accession.pk)

    assert not isinstance(winner, Exception), winner
    assert isinstance(refusal, ValidationError), refusal
    assert list(results.values()) == results_before
    assert list(revisions.values()) == revisions_before
    held_order = OrderedTest.objects.get(pk=done.pk)
    held_specimen = Specimen.objects.get(pk=done.specimen_id)
    held_subject = Subject.objects.get(pk=received.subject_id)
    target.refresh_from_db()
    (event,) = AuditEvent.objects.exclude(pk__in=audit_before)

    if review_first:
        assert refusal.messages == [REVIEWED_FACTS_CHANGED.format(names=done.test_code)]
        assert (target.revision, target.collected_on) == (target_revision, target_day_before)
        assert held_specimen.collection_date == original_day
        assert held_subject.age_days == original_age
        assert held_order.status == OrderStatus.REVIEWED
        assert held_order.revision == done.revision + 1
        review = Review.objects.get(order=done)
        assert (review.decision, review.reviewed_by_id, review.order_revision) == (
            Decision.ACCEPTED,
            reviewer.pk,
            done.revision,
        )
        assert (event.action, event.actor_id, event.object_id) == (
            "orderedtest.reviewed",
            reviewer.pk,
            str(done.pk),
        )
    else:
        assert refusal.messages == [stale_message]
        assert (target.revision, target.collected_on) == (target_revision + 1, corrected_day)
        assert held_specimen.collection_date == corrected_day
        assert held_order.status == OrderStatus.COMPLETE
        assert held_order.revision == done.revision
        assert not Review.objects.filter(order=done).exists()
        assert (event.action, event.actor_id, event.object_id, event.reason) == (
            f"{target._meta.model_name}.corrected",
            cs.pk,
            str(target.pk),
            CORRECTION_REASON,
        )
        age_decrease = 1 if correction_target == "accession" else 0
        assert held_subject.age_days == original_age - age_decrease
