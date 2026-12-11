"""Ruled (Q4): while an order is reviewed, a correction that changes what its results were judged
against is refused with a sentence that says they change only through an amendment: the
accession's collection date (which moves the animal's age at collection and the day of a specimen
that takes it), a received specimen's own collection date (also for an order on a specimen made
from it). The same correction is accepted before review and after a return, and other details of
the accession stay correctable. The decision is taken under the accession's lock, which a review
holds too."""

from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.models import Accession
from accessions.order_models import OrderedTest, OrderStatus
from accessions.orders import REVIEWED_FACTS_CHANGED
from accessions.services import correct_accession
from accessions.specimen_models import DerivedKind, Specimen
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from results.models import Result
from results.tests.conftest import review

pytestmark = pytest.mark.django_db

RETURN_WHY = "Synthetic reason: the glucose was read before the sample had settled."


def move_collection_day(cs, order, days=-1):
    accession = Accession.objects.get(pk=order.accession_id)
    return correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic reason: the requisition gives another day.",
        collected_on=accession.collected_on + timedelta(days=days),
    )


def own_collection_day(cs, specimen, days=-1):
    found = Specimen.objects.select_related("accession").get(pk=specimen.pk)
    return correct_specimen(
        actor=cs,
        specimen_id=found.pk,
        expected_revision=found.revision,
        collected_on=found.accession.collected_on + timedelta(days=days),
        collected_shown=found.accession.collected_on,
        reason="Synthetic reason: the tube's label gives another day.",
    )


def judged(order):
    return list(
        Result.objects.filter(order=order)
        .order_by("pk")
        .values("collected_on", "age_days", "interval_id", "flag", "revision")
    )


@pytest.fixture
def done(order, complete_order_of):
    return complete_order_of(order)


def test_the_accession_s_collection_day_is_corrected_before_review(cs, done):
    move_collection_day(cs, done)  # complete, not reviewed: accepted
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.COMPLETE


def test_the_accession_s_collection_day_is_refused_while_reviewed(cs, done, reviewer):
    review(reviewer, done)
    before = (Accession.objects.get(pk=done.accession_id).collected_on, judged(done))
    with pytest.raises(ValidationError) as refused:
        move_collection_day(cs, done)
    assert refused.value.messages == [REVIEWED_FACTS_CHANGED.format(names=done.test_code)]
    assert (Accession.objects.get(pk=done.accession_id).collected_on, judged(done)) == before


def test_the_same_correction_is_accepted_after_a_return(cs, done, reviewer):
    review(reviewer, done, "returned", RETURN_WHY)
    move_collection_day(cs, done)
    assert OrderedTest.objects.get(pk=done.pk).status == OrderStatus.IN_PROGRESS


def test_other_details_of_a_reviewed_order_s_accession_stay_correctable(cs, done, reviewer):
    review(reviewer, done)
    accession = Accession.objects.get(pk=done.accession_id)
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic reason: the client's reference was typed short.",
        client_reference="SYN-REF-0042",
    )
    assert Accession.objects.get(pk=accession.pk).client_reference == "SYN-REF-0042"


def test_a_specimen_s_own_collection_day_is_refused_while_reviewed(cs, done, reviewer):
    own_collection_day(cs, done.specimen)  # before review: accepted
    review(reviewer, done)
    with pytest.raises(ValidationError) as refused:
        own_collection_day(cs, done.specimen, days=-2)
    assert refused.value.messages == [REVIEWED_FACTS_CHANGED.format(names=done.test_code)]


def test_the_received_specimen_of_a_reviewed_order_on_an_aliquot_is_kept(
    cs, tech, serum, specimen, panel, reviewer, complete_order_of
):
    aliquot = add_derived_specimen(
        actor=cs,
        parent_id=specimen.pk,
        expected_revision=Specimen.objects.get(pk=specimen.pk).revision,
        kind=DerivedKind.ALIQUOT,
        made_on=laboratory_today(),
        specimen_type=serum,
        type_shown=serum.name,
    )
    done = complete_order_of(place(cs, aliquot, panel)[0])
    review(reviewer, done)
    with pytest.raises(ValidationError) as refused:
        own_collection_day(cs, specimen)
    assert refused.value.messages == [REVIEWED_FACTS_CHANGED.format(names=done.test_code)]


def test_a_specimen_without_reviewed_orders_takes_its_correction(cs, add, done, reviewer):
    review(reviewer, done)
    other = add(decision="accepted")
    own_collection_day(cs, other)  # the reviewed order is on another specimen of the accession
    with pytest.raises(ValidationError):
        move_collection_day(cs, done)  # but the accession's day is what the reviewed one takes
