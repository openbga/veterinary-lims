"""Verify the service boundaries for the subject facts an accepted review depends on."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from accessions.days import laboratory_today
from accessions.derived import add_derived_specimen
from accessions.order_models import OrderStatus
from accessions.orders import (
    REVIEWED_FACTS_CHANGED,
    SPECIMEN_HAS_ORDERS,
    SPECIMEN_HAS_REVIEWED,
)
from accessions.services import correct_accession
from accessions.specimen_models import DerivedKind
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import cancel, place
from animals.models import Breed
from animals.services import update_animal
from core.models import AuditEvent
from results.intervals import age_days_on
from results.tests.conftest import review

from .test_review_judged_facts import judged

pytestmark = pytest.mark.django_db

REASON = "The synthetic requisition gives the corrected details."
COPIED_BASIS_FIELDS = (
    "species_id",
    "breed_id",
    "breed_text",
    "sex",
    "birth_date",
    "estimated_age_value",
    "estimated_age_unit",
    "estimated_age_given_on",
)


def copied(subject):
    fields = (*COPIED_BASIS_FIELDS, "age_days", "age_estimated", "age_text")
    return tuple(getattr(subject, field) for field in fields)


def edit_animal(actor, animal, **changes):
    return update_animal(
        actor=actor,
        animal_id=animal.pk,
        expected_revision=animal.revision,
        reason=REASON,
        **changes,
    )


def edit_accession(actor, accession, **changes):
    accession.refresh_from_db()
    return correct_accession(
        actor=actor,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason=REASON,
        **changes,
    )


def edit_specimen(actor, specimen, **changes):
    specimen.refresh_from_db()
    return correct_specimen(
        actor=actor,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason=REASON,
        **changes,
    )


@pytest.fixture
def lineage(cs, serum):
    def make(received):
        parent = received
        for kind in (DerivedKind.ALIQUOT, DerivedKind.SLIDE):
            parent.refresh_from_db()
            parent = add_derived_specimen(
                actor=cs,
                parent_id=parent.pk,
                expected_revision=parent.revision,
                kind=kind,
                made_on=laboratory_today(),
                specimen_type=serum,
                type_shown=serum.name,
            )
        return parent

    return make


@pytest.mark.parametrize("field", COPIED_BASIS_FIELDS)
def test_corrections_to_the_live_animal_do_not_rewrite_the_reviewed_subject(
    field, rex, cattle, cs, receive, add, panel, reviewer, complete_order_of
):
    collected_on = laboratory_today() - timedelta(days=7)
    if field.startswith("estimated_"):
        rex = edit_animal(
            cs,
            rex,
            birth_date=None,
            estimated_age_value=Decimal("90"),
            estimated_age_unit="days",
            estimated_age_given_on=collected_on - timedelta(days=4),
        )
    if field == "species_id":
        rex = edit_animal(cs, rex, breed=None)
    accession = receive(animals=[rex], collected_on=collected_on)
    subject = accession.subjects.get()
    specimen = add(accession_id=accession.pk, subject=subject.pk, decision="accepted")
    order = complete_order_of(place(cs, specimen, panel)[0])
    review(reviewer, order)

    breed = Breed.objects.create(species=rex.species, name="Example second breed")
    change, expected = {
        "species_id": ({"species": cattle}, cattle.pk),
        "breed_id": ({"breed": breed}, breed.pk),
        "breed_text": ({"breed": None, "breed_text": "Example description"}, "Example description"),
        "sex": ({"sex": "female"}, "female"),
        "birth_date": ({"birth_date": date(2020, 2, 1)}, date(2020, 2, 1)),
        "estimated_age_value": ({"estimated_age_value": Decimal("92")}, Decimal("92")),
        "estimated_age_unit": ({"estimated_age_unit": "weeks"}, "weeks"),
        "estimated_age_given_on": (
            {"estimated_age_given_on": collected_on - timedelta(days=3)},
            collected_on - timedelta(days=3),
        ),
    }[field]
    before = copied(subject), judged(order)
    stored = edit_animal(cs, rex, **change)
    assert getattr(rex, field) != getattr(stored, field) == expected

    corrected = edit_accession(cs, accession, client_reference="EXAMPLE-RECEIPT")
    assert corrected.client_reference == "EXAMPLE-RECEIPT"
    subject.refresh_from_db()
    order.refresh_from_db()
    assert (copied(subject), judged(order)) == before
    assert order.status == OrderStatus.REVIEWED


@pytest.mark.parametrize(("age_basis", "nested"), [("birth", False), ("estimated", True)])
def test_the_accession_date_can_change_when_a_reviewed_specimen_has_its_own_date(
    cs, rex, receive, add, lineage, panel, reviewer, complete_order_of, age_basis, nested
):
    accession_day = laboratory_today() - timedelta(days=5)
    specimen_day = accession_day - timedelta(days=2)
    if age_basis == "estimated":
        rex = edit_animal(
            cs,
            rex,
            birth_date=None,
            estimated_age_value=Decimal("90"),
            estimated_age_unit="days",
            estimated_age_given_on=specimen_day - timedelta(days=4),
        )
    accession = receive(animals=[rex], collected_on=accession_day)
    subject = accession.subjects.get()
    received = add(
        accession_id=accession.pk,
        subject=subject.pk,
        decision="accepted",
        collected_on=specimen_day,
    )
    specimen = lineage(received) if nested else received
    order = complete_order_of(place(cs, specimen, panel)[0])
    review(reviewer, order)
    before = judged(order)
    age = age_days_on(subject, specimen_day)
    accession_age = subject.age_days
    assert age != accession_age
    assert any(row["collected_on"] == specimen_day and row["age_days"] == age for row in before)

    correction = edit_accession(cs, accession, collected_on=accession_day + timedelta(days=1))
    assert correction.collected_on == accession_day + timedelta(days=1)
    subject.refresh_from_db()
    order.refresh_from_db()
    assert subject.age_days == accession_age + 1
    assert order.specimen.collection_date == specimen_day
    assert age_days_on(subject, specimen_day) == age
    assert order.status == OrderStatus.REVIEWED and judged(order) == before


@pytest.mark.parametrize("state", ["complete", "returned", "reviewed"])
def test_nested_received_specimen_collection_correction_depends_on_review_state(
    cs, add, accession, lineage, panel, reviewer, complete_order_of, state
):
    own_day = accession.collected_on - timedelta(days=4)
    received = add(decision="accepted", collected_on=own_day)
    leaf = lineage(received)
    order = complete_order_of(place(cs, leaf, panel)[0])
    if state == "returned":
        review(reviewer, order, "returned", "Repeat the synthetic assay once.")
    if state == "reviewed":
        review(reviewer, order)
    before = judged(order)
    audit = AuditEvent.objects.filter(object_id=str(received.pk), action="specimen.corrected")

    def correct():
        return edit_specimen(
            cs,
            received,
            collected_on=own_day + timedelta(days=1),
            collected_shown=accession.collected_on,
        )

    if state == "reviewed":
        with pytest.raises(ValidationError) as refused:
            correct()
        assert refused.value.messages == [REVIEWED_FACTS_CHANGED.format(names=order.test_code)]
        assert not audit.exists()
        expected_day = own_day
    else:
        correct()
        assert audit.get().reason == REASON
        expected_day = own_day + timedelta(days=1)
    order.refresh_from_db()
    assert order.specimen.collection_date == expected_day
    assert order.status == (OrderStatus.IN_PROGRESS if state == "returned" else state)
    assert judged(order) == before


def test_an_unrelated_specimen_and_receipt_details_are_correctable_on_a_reviewed_accession(
    cs, receive, rex, rex2, add, lineage, panel, reviewer, complete_order_of
):
    accession = receive(animals=[rex, rex2], collected_on=laboratory_today() - timedelta(days=2))
    tested, other = [accession.subjects.get(animal=animal) for animal in (rex, rex2)]
    specimen = add(accession_id=accession.pk, subject=tested.pk, decision="accepted")
    unrelated = add(accession_id=accession.pk, subject=other.pk, decision="accepted")
    order = complete_order_of(place(cs, lineage(specimen), panel)[0])
    review(reviewer, order)
    before = copied(tested), judged(order)

    edit_animal(cs, rex2, sex="male")
    own_date = accession.collected_on - timedelta(days=1)
    assert (
        edit_specimen(
            cs, unrelated, collected_on=own_date, collected_shown=accession.collected_on
        ).collection_date
        == own_date
    )
    assert edit_specimen(cs, specimen, containers=2).containers == 2
    assert (
        edit_accession(cs, accession, client_reference="EXAMPLE-RECEIPT").client_reference
        == "EXAMPLE-RECEIPT"
    )

    tested.refresh_from_db()
    order.refresh_from_db()
    assert order.status == OrderStatus.REVIEWED
    assert (copied(tested), judged(order)) == before


@pytest.mark.parametrize("state", ["ordered", "complete", "returned", "reviewed", "ancestor"])
def test_existing_specimen_rules_already_prevent_moving_tested_material_to_another_subject(
    cs, receive, rex, rex2, add, lineage, panel, reviewer, complete_order_of, state
):
    accession = receive(animals=[rex, rex2], collected_on=laboratory_today())
    tested, other = [accession.subjects.get(animal=animal) for animal in (rex, rex2)]
    root = add(accession_id=accession.pk, subject=tested.pk, decision="accepted")
    specimen = lineage(root) if state == "ancestor" else root
    order = place(cs, specimen, panel)[0]
    if state in ("complete", "returned", "reviewed"):
        complete_order_of(order)
    if state == "returned":
        review(reviewer, order, "returned", "Repeat the synthetic assay once.")
    if state == "reviewed":
        review(reviewer, order)

    with pytest.raises(ValidationError) as refused:
        edit_specimen(cs, root, subject=other.pk)
    if state == "ancestor":
        assert "Other specimens were made from this one" in refused.value.messages[0]
    else:
        message = SPECIMEN_HAS_REVIEWED if state == "reviewed" else SPECIMEN_HAS_ORDERS
        assert refused.value.messages == [message.format(names=order.test_code)]
    root.refresh_from_db()
    assert root.subject_id == tested.pk


def test_a_specimen_with_only_a_cancelled_order_can_move_to_another_subject(
    cs, receive, rex, rex2, add, panel
):
    accession = receive(animals=[rex, rex2], collected_on=laboratory_today())
    first, second = [accession.subjects.get(animal=animal) for animal in (rex, rex2)]
    specimen = add(accession_id=accession.pk, subject=first.pk, decision="accepted")
    order = place(cs, specimen, panel)[0]
    cancel(cs, order)

    assert edit_specimen(cs, specimen, subject=second.pk).subject_id == second.pk
    order.refresh_from_db()
    assert order.status == OrderStatus.CANCELLED
