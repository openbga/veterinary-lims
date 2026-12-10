"""Concurrent result entry with routine specimen, accession and catalog changes."""

from datetime import timedelta
from decimal import Decimal
from functools import partial

import pytest
from django.core.exceptions import ValidationError

from accessions.models import Status
from accessions.order_models import OrderStatus
from accessions.orders import SPECIMEN_HAS_ORDERS
from accessions.services import ACCESSION_CHANGED, correct_accession
from accessions.tests.test_order_concurrency import race, reject
from catalog.choice_lists import update_choice_value
from catalog.lab_tests import update_component
from catalog.models import Component
from catalog.services import update_unit
from results import services
from results.models import Result, ResultRevision
from results.tests.conftest import as_lines, claim_now

pytestmark = pytest.mark.django_db(transaction=True)


def drawn_entry(actor, order, values):
    """Finish reading the order and catalog before either writer begins."""
    order.refresh_from_db()
    return partial(
        services.save_results,
        actor=actor,
        order_id=order.pk,
        expected_revision=order.revision,
        lines=as_lines(order, values),
        shown=claim_now(order),
    )


@pytest.mark.parametrize("catalog_change", ["choice retirement", "unit retirement", "unit rename"])
def test_pending_catalog_change_is_observed_after_entry_waits(
    tech, sup, order, grams, value, catalog_change
):
    choice = value("NEG")
    save = drawn_entry(tech, order, {"ALB": "31.7", "HW": choice.pk, "NOTE": "Read at bench."})
    if catalog_change == "choice retirement":
        change = partial(
            update_choice_value,
            actor=sup,
            choice_value_id=choice.pk,
            expected_revision=choice.revision,
            reason="Retire this option.",
            is_active=False,
        )
        expected = services.CHOICE_NOT_OFFERED
    else:
        rename = catalog_change == "unit rename"
        change = partial(
            update_unit,
            actor=sup,
            unit_id=grams.pk,
            expected_revision=grams.revision,
            reason="Update the units catalog.",
            **({"symbol": "G/L"} if rename else {"is_active": False}),
        )
        expected = services.UNIT_CHANGED.format(symbol="G/L" if rename else grams.symbol)

    _, outcome = race(change, save)
    assert isinstance(outcome, ValidationError), outcome
    assert expected in outcome.messages
    assert not Result.objects.filter(order=order).exists()
    assert not ResultRevision.objects.filter(result__order=order).exists()
    order.refresh_from_db()
    assert order.status == OrderStatus.ORDERED


def test_entry_keeps_choice_as_selected_when_retirement_waits(tech, sup, order, value):
    selected = value("NEG")
    save = drawn_entry(tech, order, {"HW": selected.pk})
    _, retired = race(
        save,
        partial(
            update_choice_value,
            actor=sup,
            choice_value_id=selected.pk,
            expected_revision=selected.revision,
            reason="Replace this wording.",
            label="Former negative",
            is_active=False,
        ),
    )
    assert retired.is_active is False
    result = Result.objects.get(order=order)
    assert (result.choice_id, result.value_text) == (selected.pk, selected.label)
    assert result.revisions.get().value_text == selected.label


def test_concurrent_catalog_edit_keeps_unit_and_precision_from_order(
    tech, sup, order, panel, grams, mmol
):
    component = Component.objects.get(test=panel, code="ALB")
    change = partial(
        update_component,
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Revise future orders.",
        unit=mmol,
        decimals=0,
    )
    frozen_revision = order.test_revision_id
    _, saved = race(change, drawn_entry(tech, order, {"ALB": "12.7"}))
    assert isinstance(saved, services.Saved), saved
    component.refresh_from_db()
    panel.refresh_from_db()
    order.refresh_from_db()
    assert (component.unit_id, component.decimals) == (mmol.pk, 0)
    assert order.test_revision_id == frozen_revision != panel.current_revision_id
    result = Result.objects.get(order=order)
    assert (result.unit_id, result.unit_symbol, result.value_decimal) == (
        grams.pk,
        grams.symbol,
        Decimal("12.7"),
    )


def test_rejecting_specimen_waits_for_entry_and_keeps_accepted_decision(
    tech, cs, order, specimen, leaked
):
    _, refusal = race(
        drawn_entry(tech, order, {"NOTE": "Observed."}),
        partial(reject, cs, specimen, leaked),
    )
    assert isinstance(refusal, ValidationError), refusal
    assert SPECIMEN_HAS_ORDERS.format(names=order.test_code) in refusal.messages
    specimen.refresh_from_db()
    assert specimen.decision == "accepted"
    assert Result.objects.get(order=order).value_text == "Observed."


def test_accession_correction_commits_before_entry_and_both_changes_survive(
    tech, cs, order, accession, subject
):
    accession.refresh_from_db()
    original_revision = accession.revision
    collected = accession.collected_on - timedelta(days=2)
    correction = partial(
        correct_accession,
        actor=cs,
        accession_id=accession.pk,
        expected_revision=original_revision,
        reason="Confirm collection date.",
        collected_on=collected,
    )
    _, saved = race(correction, drawn_entry(tech, order, {"ALB": "17.0"}))
    assert isinstance(saved, services.Saved), saved
    accession.refresh_from_db()
    assert (accession.status, accession.revision, accession.collected_on) == (
        Status.IN_PROGRESS,
        original_revision + 2,
        collected,
    )
    result = Result.objects.get(order=order)
    assert (result.collected_on, result.age_days) == (
        collected,
        (collected - subject.birth_date).days,
    )


def test_first_entry_invalidates_a_pending_accession_correction(tech, cs, order, accession):
    accession.refresh_from_db()
    original_revision = accession.revision
    original_reference = accession.client_reference
    correction = partial(
        correct_accession,
        actor=cs,
        accession_id=accession.pk,
        expected_revision=original_revision,
        reason="Check the reference.",
        client_reference="REVIEW-FIXTURE",
    )
    _, refusal = race(drawn_entry(tech, order, {"NOTE": "Preliminary."}), correction)
    assert isinstance(refusal, ValidationError), refusal
    assert ACCESSION_CHANGED in refusal.messages
    accession.refresh_from_db()
    assert accession.status == Status.IN_PROGRESS
    assert accession.revision == original_revision + 1
    assert accession.client_reference == original_reference
    assert Result.objects.get(order=order).value_text == "Preliminary."
