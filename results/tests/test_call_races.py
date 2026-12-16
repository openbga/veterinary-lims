"""Force each overlap on PostgreSQL and observe the second writer waiting on a lock."""

from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from accessions.tests.test_order_concurrency import race
from results import calls
from results.call_selectors import uncalled_results
from results.models import ResultCall
from results.tests.test_concurrency import entering
from results.tests.test_critical_results import call_data, marked  # noqa: F401
from results.tests.test_intervals import interval  # noqa: F401

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("call_first", [True, False])
def test_a_concurrent_edit_never_transfers_a_call_to_the_next_revision(
    call_first,
    order,
    tech,
    sup,
    marked,  # noqa: F811
):
    """A critical value given before the correction keeps its own revision either way."""
    record = partial(calls.record_call, **call_data(tech, marked))
    change = entering(sup, order, {"RATIO": "14"}, reason="Check the number.")
    if call_first:
        call, changed = race(record, change)
    else:
        changed, call = race(change, record)
    assert not isinstance(changed, ValidationError) and not isinstance(call, ValidationError)
    assert call.lines.get().revision == marked
    assert uncalled_results(tech).get().revision == 2


@pytest.mark.parametrize("call_first", [True, False])
def test_a_concurrent_edit_refuses_a_superseded_value_that_was_never_critical(
    call_first,
    order,
    tech,
    sup,
    marked,  # noqa: F811
):
    note = order.results.get(component__code="NOTE").revisions.get()
    record = partial(calls.record_call, **call_data(tech, note))
    change = entering(sup, order, {"NOTE": "Another synthetic note."}, reason="Check the note.")
    if call_first:
        call, changed = race(record, change)
        assert not isinstance(changed, ValidationError)
        assert call.lines.get().revision == note
    else:
        _, refused = race(change, record)
        assert isinstance(refused, ValidationError) and calls.STALE in refused.messages
        assert not ResultCall.objects.exists()


def test_corrections_compete_for_the_same_previous_call(tech, sup, marked):  # noqa: F811
    first = calls.record_call(**call_data(tech, marked))
    values = call_data(
        tech, marked, replaces_id=first.pk, reason="Corrected the recipient.", recipient="Example"
    )
    saved, refused = race(
        partial(calls.record_call, **values),
        partial(calls.record_call, **(values | {"actor": sup, "withdraw": True})),
    )
    assert isinstance(refused, ValidationError) and calls.CORRECTED in refused.messages
    assert first.replacement == saved
    assert not uncalled_results(tech).exists()


def test_entry_role_revoked_while_the_call_is_waiting(tech, marked):  # noqa: F811
    record = partial(calls.record_call, **call_data(tech, marked))
    _, refused = race(tech.groups.clear, record)
    assert isinstance(refused, PermissionDenied)
    assert not ResultCall.objects.exists()
