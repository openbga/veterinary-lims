"""The same app may narrow a filter once, and repeat the identical registration."""

import pytest

from accessions import dashboard as receipt
from accessions.registry import Registry


@pytest.fixture
def narrow(monkeypatch):
    monkeypatch.setattr(receipt, "DEVIATION_FILTERS", Registry())

    def register(params, wording):
        receipt.narrow_deviations(params, wording=wording, app="reports")

    return register


def test_exact_repeat_and_disjoint_filters(narrow):
    first = ({"final_report": "no"}, "have no final report")
    second = ({"received_from": "2025-01-01"}, "were received this year")
    narrow(*first)
    narrow(*first)
    narrow(*second)
    assert receipt.DEVIATION_FILTERS.values() == [first, second]
    assert receipt._deviations_definition().count(first[1]) == 1


def test_overlapping_filter_sets_are_refused_together(narrow):
    first = ({"final_report": "no"}, "have no final report")
    second = ({"final_report": "yes", "received_from": "2025-01-01"}, "have a final report")
    narrow(*first)
    with pytest.raises(ValueError) as error:
        narrow(*second)
    assert all(
        word in str(error.value) for word in ("reports", "final_report", first[1], second[1])
    )
    assert receipt.DEVIATION_FILTERS.values() == [first]


def test_same_filter_and_value_with_different_definition_is_refused(narrow):
    first = ({"final_report": "no"}, "have no final report")
    second = ({"final_report": "no"}, "have a final report")
    narrow(*first)
    try:
        narrow(*second)
    except ValueError as error:
        assert all(word in str(error) for word in ("reports", "final_report", first[1], second[1]))
    else:
        pytest.fail(f"Both definitions accepted: {receipt._deviations_definition()}")
    assert receipt.DEVIATION_FILTERS.values() == [first]
