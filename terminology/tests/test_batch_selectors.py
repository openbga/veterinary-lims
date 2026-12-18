"""Read the same map as code_for regardless of the size of the requested code list."""

from datetime import timedelta

import pytest

from terminology.selectors import code_for, codes_for

pytestmark = pytest.mark.django_db


def test_batched_map_read_matches_individual_readings(add_map, day, django_assert_num_queries):
    change = day + timedelta(days=1)
    add_map(valid_to=change)
    add_map(valid_from=change, code="EX-02")
    add_map(local_kind="test", local_code="CBC", code="EX-03")
    add_map(local_kind="component", local_code="CBC/WBC", code="EX-04")
    add_map(local_kind="species", local_code="CAT", code="OTHER", system="Synthetic")
    small = [("species", "DOG"), ("species", "CAT"), ("test", "CBC"), ("component", "CBC/WBC")]
    large = small * 4 + [("component", f"CBC/L{i}") for i in range(1000)]
    with django_assert_num_queries(0):
        assert codes_for([], system="Example terms", on=day) == {}
    for name in ("  Example    TERMS  ", "Synthetic", "Missing"):
        for on in (day, change):
            individual = {key: code_for(*key, system=name, on=on) for key in small}
            expected = {key: found for key, found in individual.items() if found}
            for keys in (small, large):
                with django_assert_num_queries(1):
                    assert codes_for(keys, system=name, on=on) == expected
