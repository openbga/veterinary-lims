"""The PostgreSQL lineage guarantees also hold when no service or form runs."""

import pytest
from django.db import IntegrityError, connection, transaction

from accessions.models import Specimen
from accessions.order_models import OrderedTest
from accessions.tests.test_order_database import insert as insert_order

pytest_plugins = ["accessions.tests.order_fixtures"]
pytestmark = pytest.mark.django_db


def child(parent, **changes):
    fields = {
        "accession_id": parent.accession_id,
        "subject_id": parent.subject_id,
        "specimen_type_id": parent.specimen_type_id,
        "created_by_id": parent.created_by_id,
        "parent": parent,
        "kind": "aliquot",
        "made_on": parent.accession.collected_on,
        "decision": None,
        "containers": None,
        "coolant_state": "",
        "sequence": 1,
        "code": f"{parent.code}.1",
    }
    return Specimen.objects.create(**(fields | changes))


def test_children_and_grandchildren_number_independently_and_take_their_own_orders(
    specimen, add, cs, chem
):
    aliquot = child(specimen)
    slide = child(aliquot, kind="slide")
    second = child(specimen, sequence=12, code=f"{specimen.code}.12")
    another_received = add(decision="accepted")
    assert [s.sequence for s in (specimen, aliquot, slide, second, another_received)] == [
        1,
        1,
        1,
        12,
        2,
    ]
    assert slide.code == f"{specimen.code}.1.1"
    # A preparation keeps no collection date of its own: it was collected with its received
    # specimen, the day result entry judges its numbers on.
    assert slide.collected_on is None and slide.is_testable
    assert slide.collection_date == specimen.collection_date
    for target in (specimen, slide):
        insert_order(target, chem, cs)
    assert set(OrderedTest.objects.values_list("specimen_id", flat=True)) == {specimen.pk, slide.pk}
    with pytest.raises(IntegrityError), transaction.atomic():
        insert_order(slide, chem, cs)


@pytest.mark.parametrize(
    "values",
    [
        {"kind": ""},
        {"kind": " \u00a0"},
        {"kind": "unlisted"},
        {"made_on": None},
        {"code": "26-000123-1.2"},
        {"decision": "pending"},
        {"containers": 1},
        {"coolant_state": "none"},
        {"container_problems": ["broken"]},
        {"collected_on": "2025-01-05"},
        {"deviation": "Text"},
        {"report_statement": "Text"},
        {"client_consulted": True},
        {"client_asked": True},
        {"rejection_note": "Text"},
    ],
)
def test_derived_shape_and_identifier_enforced_on_insert(specimen, values):
    with pytest.raises(IntegrityError), transaction.atomic():
        child(specimen, **values)


@pytest.mark.parametrize("decision", ["pending", "rejected"])
def test_only_accepted_received_specimens_can_be_parents(add, decision, leaked):
    fields = (
        {"rejection_reason": leaked.pk, "rejection_note": "Damaged"}
        if decision == "rejected"
        else {}
    )
    parent = add(decision=decision, **fields)
    with pytest.raises(IntegrityError, match="accepted specimen"), transaction.atomic():
        child(parent)


def test_parent_and_child_must_belong_to_the_same_accession_and_animal(
    specimen, receive, rex, rex2
):
    another = receive(animals=[rex, rex2])
    with pytest.raises(IntegrityError, match="parent's accession and animal"), transaction.atomic():
        child(specimen, accession_id=another.pk, subject_id=another.subjects.first().pk)


def test_parent_and_child_keep_the_same_animal_within_a_multi_animal_accession(
    receive, rex, rex2, add
):
    accession = receive(animals=[rex, rex2])
    first, second = accession.subjects.order_by("sequence")
    parent = add(accession_id=accession.pk, subject=first.pk, decision="accepted")
    with pytest.raises(IntegrityError, match="parent's accession and animal"), transaction.atomic():
        child(parent, subject_id=second.pk)
    made = child(parent)
    for row in (parent, made):
        with pytest.raises(IntegrityError, match="animal"), transaction.atomic():
            Specimen.objects.filter(pk=row.pk).update(subject_id=second.pk)


@pytest.mark.parametrize("marked", [True, False])
def test_database_requires_parent_demonstration_mark_at_every_depth(add, marked):
    parent = add(decision="accepted", is_demonstration=marked)
    for _ in range(2):
        with pytest.raises(IntegrityError, match="demonstration mark"), transaction.atomic():
            child(parent, is_demonstration=not marked)
        parent = child(parent, is_demonstration=marked)


def test_parent_decision_cannot_invalidate_a_child_and_its_descendants(specimen, leaked):
    child(child(specimen))
    with pytest.raises(IntegrityError, match="stay accepted"), transaction.atomic():
        Specimen.objects.filter(pk=specimen.pk).update(
            decision="rejected", rejection_reason=leaked, rejection_note="Damaged"
        )


def test_made_specimens_cannot_be_reparented_relabelled_deleted_or_numbered_again(specimen, add):
    first = child(specimen, sequence=2, code=f"{specimen.code}.2")
    next_parent = add(decision="accepted")
    for fields in (
        {"parent_id": next_parent.pk},
        {"parent": None},
        {"parent_id": first.pk},
        {"sequence": 4},
        {"code": "SYNTHETIC-1.4"},
        {"is_demonstration": True},
    ):
        with pytest.raises(IntegrityError, match="keeps its accession"), transaction.atomic():
            Specimen.objects.filter(pk=first.pk).update(**fields)
    with pytest.raises(IntegrityError, match="never deleted"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM accessions_specimen WHERE id = %s", [first.pk])
    with pytest.raises(IntegrityError, match="after every place"), transaction.atomic():
        child(specimen)


@pytest.mark.parametrize(
    "fields",
    [{"kind": "slide"}, {"made_on": "2025-01-01"}, {"decision": None}, {"containers": None}],
)
def test_received_specimen_still_requires_receipt_facts_and_has_no_derivation(specimen, fields):
    with pytest.raises(IntegrityError), transaction.atomic():
        Specimen.objects.filter(pk=specimen.pk).update(**fields)
