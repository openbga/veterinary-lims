# ruff: noqa: F811 -- interval and lineage are imported pytest fixtures.
"""Verify the neighbouring cases of the Q4-V1 correction rule."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from accessions.days import laboratory_today
from accessions.order_models import OrderStatus
from accessions.orders import REVIEWED_FACTS_CHANGED
from accessions.tests.order_fixtures import place
from catalog.lab_tests import add_component, create_test
from catalog.models import ResultKind
from catalog.tests.method_helpers import approve_for_orders
from core.models import AuditEvent
from results import intervals
from results.intervals import Inputs
from results.models import Flag, Result
from results.tests.conftest import complete, enter, review

from .test_intervals import interval  # noqa: F401
from .test_review_judged_facts import judged
from .test_verify_review_subject_facts import edit_accession, edit_animal, lineage  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def add_received(add):
    def make(accession, own_day=None):
        return add(
            accession_id=accession.pk,
            subject=accession.subjects.get().pk,
            decision="accepted",
            collected_on=own_day,
        )

    return make


def current_inputs(order):
    order.refresh_from_db()
    assert order.status == OrderStatus.REVIEWED
    return intervals.order_judgement_inputs(order)


def correction_history():
    return set(
        AuditEvent.objects.filter(
            action__in=("accession.corrected", "specimen.corrected")
        ).values_list("pk", flat=True)
    )


@pytest.mark.parametrize(
    ("estimate", "given_offset", "age"),
    [(Decimal("7.25"), -4, Decimal("11.25")), (Decimal("0.25"), 1, None)],
    ids=["known-age", "estimate-not-yet-applicable"],
)
def test_one_accession_correction_can_normalize_a_nested_specimen_without_changing_its_judgement(
    cs,
    rex,
    receive,
    add_received,
    lineage,
    panel,
    reviewer,
    complete_order_of,
    monkeypatch,
    estimate,
    given_offset,
    age,
):
    day = laboratory_today() - timedelta(days=30)
    rex = edit_animal(
        cs,
        rex,
        birth_date=None,
        estimated_age_value=estimate,
        estimated_age_unit="days",
        estimated_age_given_on=day + timedelta(days=given_offset),
    )
    accession = receive(animals=[rex], collected_on=day + timedelta(days=4))
    subject = accession.subjects.get()
    assert subject.age_days is not None and subject.age_days != age
    received = add_received(accession, day)
    leaf = lineage(received)

    # Both entry and the guard must call the same function and pass the effective specimen day.
    evaluations = []
    extract_inputs = intervals.judgement_inputs

    def read_inputs(subject, collected_on):
        found = extract_inputs(subject, collected_on)
        evaluations.append(found)
        return found

    monkeypatch.setattr(intervals, "judgement_inputs", read_inputs)
    order = complete_order_of(place(cs, leaf, panel)[0])
    expected = Inputs(rex.species_id, rex.sex, rex.breed_id, day, age)
    assert evaluations == [expected] * 3  # One for each numeric component.
    review(reviewer, order)
    saved = judged(order)
    assert any(row["collected_on"] == day and row["age_days"] == age for row in saved)
    evaluations.clear()
    before = correction_history()

    corrected = edit_accession(cs, accession, collected_on=day)
    assert evaluations == [expected, expected]
    received.refresh_from_db()
    subject.refresh_from_db()
    assert corrected.collected_on == day
    assert received.collected_on is None  # Its explicit date became the accession's date.
    assert subject.age_days == age
    assert current_inputs(order) == expected
    assert judged(order) == saved
    assert set(
        AuditEvent.objects.filter(pk__in=correction_history() - before).values_list(
            "action", "object_id"
        )
    ) == {("accession.corrected", str(accession.pk)), ("specimen.corrected", str(received.pk))}

    # Now it inherits that date, so another change would really move the judged date.
    before = correction_history()
    with pytest.raises(ValidationError) as refused:
        edit_accession(cs, accession, collected_on=day - timedelta(days=1))
    assert refused.value.messages == [REVIEWED_FACTS_CHANGED.format(names=order.test_code)]
    assert current_inputs(order) == expected and judged(order) == saved
    assert correction_history() == before


def test_another_reviewed_order_can_block_normalizing_an_unchanged_specimen(
    cs,
    rex,
    receive,
    add_received,
    lineage,
    panel,
    dog,
    serum,
    clinpath,
    sup,
    tech,
    reviewer,
    complete_order_of,
):
    day = laboratory_today() - timedelta(days=30)
    accession = receive(animals=[rex], collected_on=day)
    own_date = day - timedelta(days=3)
    explicit = add_received(accession, own_date)
    inherited = add_received(accession)
    explicit_order = complete_order_of(place(cs, lineage(explicit), panel)[0])
    review(reviewer, explicit_order)

    followup = create_test(
        actor=sup,
        code="FOLLOW",
        name="Follow-up assay",
        section=clinpath,
        species=[dog],
        specimen_types=[serum],
    )
    add_component(
        actor=sup,
        test_id=followup.pk,
        code="AMT",
        name="Amount",
        kind=ResultKind.NUMERIC,
        decimals=0,
    )
    approve_for_orders(sup, followup)
    inherited_order = place(cs, inherited, followup)[0]
    enter(tech, inherited_order, {"AMT": "5"})
    complete(tech, inherited_order)
    review(reviewer, inherited_order)

    orders = (explicit_order, inherited_order)
    initial_inputs = [current_inputs(order) for order in orders]
    initial_results = [judged(order) for order in orders]
    assert [inputs.on for inputs in initial_inputs] == [own_date, day]
    accession.refresh_from_db()
    before_revision = accession.revision
    before = correction_history()

    # The explicit date will normalize to exactly the day it already used. Only the order
    # inheriting the accession date would see an actual change.
    with pytest.raises(ValidationError) as refused:
        edit_accession(cs, accession, collected_on=own_date)
    assert refused.value.messages == [
        REVIEWED_FACTS_CHANGED.format(names=inherited_order.test_code)
    ]

    accession.refresh_from_db()
    explicit.refresh_from_db()
    assert (accession.collected_on, accession.revision) == (day, before_revision)
    assert explicit.collected_on == own_date  # The automatic normalization rolled back as well.
    assert [current_inputs(order) for order in orders] == initial_inputs
    assert [judged(order) for order in orders] == initial_results
    assert correction_history() == before


@pytest.mark.parametrize(
    ("estimate_after", "wanted_age", "same_age"),
    [
        (Decimal("8.25"), Decimal("11.25"), True),
        (Decimal("8.50"), Decimal("11.50"), False),
    ],
    ids=["later-estimate-equivalent-age", "later-estimate-higher-age"],
)
def test_shifted_estimates_use_the_exact_age_at_the_same_effective_specimen_date(
    cs,
    rex,
    receive,
    add_received,
    panel,
    interval,
    reviewer,
    complete_order_of,
    estimate_after,
    wanted_age,
    same_age,
):
    day = laboratory_today() - timedelta(days=30)
    base_given = day - timedelta(days=4)
    rex = edit_animal(
        cs,
        rex,
        birth_date=None,
        estimated_age_value=Decimal("7.25"),
        estimated_age_unit="days",
        estimated_age_given_on=base_given,
    )
    expected = interval(
        "ALB",
        high="30.0",
        age_from="11.25",
        age_from_unit="days",
        age_under="11.50",
        age_under_unit="days",
    )
    later = interval("ALB", low="35.0", age_from="11.50", age_from_unit="days")

    original_accession = receive(animals=[rex], collected_on=day + timedelta(days=4))
    original = add_received(original_accession, day)
    accepted = complete_order_of(place(cs, original, panel)[0])
    review(reviewer, accepted)
    first = current_inputs(accepted)
    assert first == Inputs(rex.species_id, rex.sex, rex.breed_id, day, Decimal("11.25"))
    numeric = Result.objects.get(order=accepted, component__code="ALB")
    assert (numeric.interval_id, numeric.flag) == (expected.pk, Flag.HIGH)

    # An earlier subject's copy is immutable, so only a new accession sees this new basis.
    rex = edit_animal(
        cs,
        rex,
        estimated_age_value=estimate_after,
        estimated_age_given_on=base_given + timedelta(days=1),
    )
    newer = receive(animals=[rex], collected_on=day + timedelta(days=4))
    specimen = add_received(newer, day)
    order = complete_order_of(place(cs, specimen, panel)[0])
    observed = intervals.order_judgement_inputs(order)
    assert observed == first._replace(age_days=wanted_age)
    assert (observed == first) is same_age
    numeric = Result.objects.get(order=order, component__code="ALB")
    assert numeric.age_days == wanted_age and numeric.collected_on == day
    assert (numeric.interval_id, numeric.flag) == (
        (expected.pk, Flag.HIGH) if same_age else (later.pk, Flag.LOW)
    )
    assert edit_accession(cs, original_accession, collected_on=day).collected_on == day
    assert current_inputs(accepted) == first
