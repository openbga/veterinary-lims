from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError
from django.db import connection

from accessions.days import laboratory_date
from retention import selectors
from retention.tests.conftest import confirm, facts, policy


def test_first_day_due_and_policy_correction(specimen, sup, first, scheduled):
    zero = laboratory_date(scheduled.report.released_at)
    assert scheduled.released_on == zero
    assert scheduled.due_on == zero + timedelta(days=3)
    assert facts(specimen).specimen.due_day == scheduled.due_on
    rows = selectors.specimens()
    assert not selectors.filter_state(rows, "due", zero + timedelta(days=2)).exists()
    assert selectors.filter_state(rows, "due", zero + timedelta(days=3)).get() == specimen
    assert selectors.filter_state(rows, "due", zero + timedelta(days=4)).count() == 1
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        cursor.execute("SET CONSTRAINTS ALL DEFERRED")
    previous = facts(specimen).claim("review")
    policy(sup, first.test, 4)
    assert facts(specimen).specimen.due_day is None
    assert selectors.filter_state(rows, "review", zero).get() == specimen
    with pytest.raises(ValidationError, match="changed"):
        confirm(sup, specimen, claim=previous)
    new = confirm(sup, specimen)
    assert new.bindings.get().policy.number == 2
    assert scheduled.bindings.get().policy.number == 1
    assert new.due_on > scheduled.due_on


def test_every_order_needs_a_class_and_a_report(
    specimen, first, sup, tech, releaser, accession, example_test
):
    from accessions.tests.order_fixtures import cancel, place
    from reports.tests.conftest import finish, release

    other, cancelled = place(tech, specimen, example_test("BETA"), example_test("GAMMA"))
    cancel(sup, cancelled)
    release(releaser, accession)
    policy(sup, first.test, days=4)
    with pytest.raises(ValidationError, match="final report"):
        confirm(sup, specimen)
    finish(other, tech, releaser, {"RESULT": "Positive"})
    with pytest.raises(ValidationError, match="final report"):
        confirm(sup, specimen)
    final = release(releaser, accession).version
    with pytest.raises(ValidationError, match="retention class"):
        confirm(sup, specimen)
    policy(sup, other.test, days=2, positive_days=7)
    for value in ({}, {first.pk: True}, {other.pk: 1}, {other.pk: None}, {other.pk: "positive"}):
        with pytest.raises(ValidationError, match="classification"):
            confirm(sup, specimen, value)
    standard = confirm(sup, specimen, {other.pk: False})
    assert standard.report == final
    assert standard.due_on == standard.released_on + timedelta(days=4)
    assert standard.bindings.count() == 2
    positive = confirm(sup, specimen, {other.pk: True}, reason="Classification corrected")
    assert positive.due_on == positive.released_on + timedelta(days=7)
    assert positive.bindings.get(positive=True).reported_order.order_id == other.pk
    assert standard.bindings.get(positive=False).reported_order.order_id == other.pk
    assert facts(specimen).specimen.due_day == positive.due_on


def test_new_order_and_release_require_another_review(
    scheduled, sup, specimen, accession, tech, releaser, example_test
):
    from accessions.tests.order_fixtures import place
    from reports.tests.conftest import finish, release

    claim = facts(specimen).claim("review")
    new = place(tech, specimen, example_test("BETA"))[0]
    assert facts(specimen).specimen.due_day is None
    with pytest.raises(ValidationError, match="changed"):
        confirm(sup, specimen, claim=claim)
    finish(new, tech, releaser, {"RESULT": "Second entry"})
    latest = release(releaser, accession).version
    assert latest != scheduled.report
    assert facts(specimen).specimen.due_day is None
    policy(sup, new.test, days=2)
    second = confirm(sup, specimen)
    assert second.report == latest
    assert scheduled.bindings.count() == 1
    assert second.bindings.count() == 2


def test_derived_record_has_its_own_dates_and_never_inherits(
    first, sup, specimen, accession, tech, releaser, example_test
):
    from accessions.tests.order_fixtures import place
    from reports.tests.conftest import finish, release
    from reports.tests.test_lineage_and_panels import derive

    derived = derive(tech, specimen)
    other = place(tech, derived, example_test("BETA"))[0]
    finish(other, tech, releaser, {"RESULT": "Second entry"})
    release(releaser, accession)
    policy(sup, first.test, days=3)
    earlier = confirm(sup, specimen)
    assert facts(derived).specimen.due_day is None
    policy(sup, other.test, days=7)
    later = confirm(sup, derived)
    assert facts(derived).specimen.due_day == later.due_on
    assert facts(specimen).specimen.due_day == earlier.due_on < later.due_on


@pytest.mark.parametrize(
    "days,positive",
    [(0, None), (False, None), (-1, None), (1, 1), (2, 1), (3, 2.5), (10**12, None)],
)
def test_invalid_periods_are_refused(example_test, sup, days, positive):
    with pytest.raises(ValidationError):
        policy(sup, example_test("ALPHA"), days=days, positive_days=positive)
