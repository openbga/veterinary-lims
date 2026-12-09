"""Judging numbers against reference intervals (results.intervals, catalog.selectors.interval_for):
the interval for the subject as the accession copied it on the specimen's collection day is kept
with the value (which one, its revision, limits, unit and demonstration mark); low and high; a
qualified value flagged only by what it says for certain; an interval in another unit not compared;
no matching interval said; an interval added while an entry holds its component waits for it."""

import datetime
from decimal import Decimal

import pytest

from accessions.order_models import OrderedTest
from catalog.intervals import UnitShown, create_interval, update_interval
from catalog.models import Component, Unit
from results.models import Flag, Judgement, Result
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db


@pytest.fixture
def interval(sup, dog):
    """Make an interval for a component of the panel for dogs (from long ago, in its unit)."""

    def make(code, low=None, high=None, **values):
        component = Component.objects.get(code=code, test__code="BIOPANEL")
        unit = Unit.objects.filter(pk=component.unit_id).first()
        return create_interval(
            actor=sup,
            component=component.pk,
            species=dog.pk,
            source="Synthetic test interval",
            valid_from=values.pop("valid_from", datetime.date(2000, 1, 1)),
            unit_shown=UnitShown(unit.pk, unit.revision) if unit else UnitShown(None),
            low=low,
            high=high,
            **values,
        )

    return make


def judged(order, code):
    return Result.objects.get(order=order, component__code=code)


@pytest.mark.parametrize(
    ("typed", "flag"),
    [
        ("30.0", Flag.NONE),
        ("25.0", Flag.NONE),  # equal to the low limit: within
        ("24.9", Flag.LOW),
        ("40.1", Flag.HIGH),
        ("<25.0", Flag.LOW),
        ("<30.0", Flag.NONE),  # may lie within: not flagged
        ("<24.0", Flag.LOW),
        (">40.0", Flag.HIGH),
        (">39.0", Flag.NONE),
        (">10.0", Flag.NONE),
        ("<99.0", Flag.NONE),
    ],
)
def test_a_number_is_flagged_by_what_it_says(tech, order, interval, typed, flag):
    found = interval("ALB", low="25.0", high="40.0")
    enter(tech, order, {"ALB": typed})
    result = judged(order, "ALB")
    assert result.judgement == Judgement.JUDGED and result.flag == flag
    assert result.interval_revision == found.revision
    assert (result.interval_low, result.interval_high) == (Decimal("25.0"), Decimal("40.0"))
    assert result.interval_unit_symbol == "g/L"


def test_an_open_limit_flags_only_on_its_side(tech, order, interval):
    interval("GLU", high="6.00")
    enter(tech, order, {"GLU": "0.10"})
    assert judged(order, "GLU").flag == Flag.NONE


def test_no_matching_interval_is_said(tech, order, interval):
    interval("ALB", low="25.0", high="40.0", sex="female")  # the dog is a castrated male
    enter(tech, order, {"ALB": "10.0"})
    result = judged(order, "ALB")
    assert result.judgement == Judgement.NO_INTERVAL and result.flag == ""


def test_the_subject_as_copied_on_the_accession_decides_not_the_animal_today(
    tech, order, interval, rex
):
    interval("ALB", low="25.0", high="40.0", sex="male")
    rex.sex = "female"
    rex.save(update_fields=["sex"])
    enter(tech, order, {"ALB": "10.0"})
    assert judged(order, "ALB").flag == Flag.LOW


def test_the_specimen_collection_day_decides(tech, order, interval, specimen):
    collected = specimen.collection_date
    old = interval(
        "ALB", low="25.0", high="40.0", valid_from=collected - datetime.timedelta(days=9)
    )
    update_interval(
        actor=tech.__class__.objects.get(username="sup"),
        interval_id=old.pk,
        expected_revision=old.revision,
        reason="Replaced.",
        valid_to=max(collected + datetime.timedelta(days=1), datetime.date.today()),
    )
    enter(tech, order, {"ALB": "10.0"})
    assert judged(order, "ALB").collected_on == collected


def test_an_interval_in_another_unit_is_not_compared(tech, order, interval, sup, mmol):
    """The order froze albumin in g/L; the catalog then reports it in mmol/L and adds an interval
    in that unit. The old order's number is found that interval but not compared with it, in its
    current and in its superseded history."""
    from catalog.lab_tests import update_component

    albumin = Component.objects.get(code="ALB", test__code="BIOPANEL")
    update_component(
        actor=sup,
        component_id=albumin.pk,
        expected_revision=albumin.revision,
        reason="Report albumin in mmol/L on new orders.",
        unit=mmol,
    )
    found = interval("ALB", low="0.3", high="0.6")
    assert (
        found.unit_id
        == mmol.pk
        != OrderedTest.objects.get(pk=order.pk).test_revision.content["components"][0]["unit"]["id"]
    )
    enter(tech, order, {"ALB": "10.0"})
    enter(tech, order, {"ALB": "11.0"}, reason="Rechecked.")
    result = judged(order, "ALB")
    for row in (result, *result.revisions.all()):
        assert row.judgement == Judgement.OTHER_UNIT and row.flag == ""
        assert (row.interval_id, row.interval_unit_symbol) == (found.pk, "mmol/L")
        assert (row.interval_low, row.interval_high) == (Decimal("0.3"), Decimal("0.6"))
        assert row.unit_symbol == "g/L"


def test_a_demonstration_interval_is_marked_with_the_value(tech, order, interval):
    interval("ALB", low="25.0", high="40.0", is_demo=True)
    enter(tech, order, {"ALB": "50.0"})
    result = judged(order, "ALB")
    assert result.interval_is_demo and result.flag == Flag.HIGH
    from results.display import limits_label

    assert limits_label(result) == "25.0 to 40.0 g/L (demonstration values)"


def test_the_order_revision_kept_the_unit_after_the_component_changed(tech, order, interval):
    interval("RATIO", low="1", high="5")
    enter(tech, order, {"RATIO": "7"})
    result = judged(order, "RATIO")
    assert result.flag == Flag.HIGH and result.unit_id is None
    assert OrderedTest.objects.get(pk=order.pk).test_revision_id == order.test_revision_id


def test_the_result_names_its_interval_and_keeps_it_after_the_interval_ends(
    tech, sup, order, interval
):
    """The foreign key and the copy stay with the value when the catalog ends the interval and
    adds its successor; the catalog cannot delete an interval a result names."""
    from django.db import IntegrityError, transaction
    from django.db.models import ProtectedError

    found = interval("ALB", low="25.0", high="40.0")
    enter(tech, order, {"ALB": "41.0"})
    update_interval(
        actor=sup,
        interval_id=found.pk,
        expected_revision=found.revision,
        reason="Replaced by a new study.",
        valid_to=datetime.date.today() + datetime.timedelta(days=1),
    )
    found.refresh_from_db()
    result = judged(order, "ALB")
    assert (result.interval_id, result.interval_revision) == (found.pk, found.revision - 1)
    assert result.revisions.get().interval_id == found.pk and result.flag == Flag.HIGH
    with pytest.raises((ProtectedError, IntegrityError)), transaction.atomic():
        found.delete()


@pytest.mark.parametrize(
    ("assignment", "match"),
    [
        ("interval_low = 24.0", "as the interval is when written"),
        ("interval_low = 25.00", "as the interval is when written"),  # the limit as written
        ("interval_revision = interval_revision + 1", "as the interval is when written"),
        ("interval_is_demo = true", "as the interval is when written"),
        ("interval_unit_symbol = 'mg/dL'", "unit symbol"),
        ("judgement = 'other_unit', flag = ''", "only with an interval in its own unit"),
        ("interval_id = NULL", "interval_with_its_copy"),
    ],
)
def test_the_database_keeps_the_interval_copy_true_when_written(
    tech, order, interval, assignment, match
):
    from django.db import DatabaseError, connection, transaction

    interval("ALB", low="25.0", high="40.0")
    enter(tech, order, {"ALB": "30.0"})
    result = judged(order, "ALB")
    with pytest.raises(DatabaseError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                f"UPDATE results_result SET {assignment}, revision = revision + 1 WHERE id = %s",
                [result.pk],
            )
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


def test_a_number_names_an_interval_of_its_own_component(tech, order, interval):
    from django.db import DatabaseError, connection, transaction

    glucose = interval("GLU", high="6.00")
    interval("ALB", low="25.0", high="40.0")
    enter(tech, order, {"ALB": "30.0"})
    result = judged(order, "ALB")
    with pytest.raises(DatabaseError, match="of its own component"), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE results_result SET interval_id = %s, revision = revision + 1 WHERE id = %s",
                [glucose.pk, result.pk],
            )


@pytest.mark.django_db(transaction=True)
def test_an_interval_added_while_an_entry_holds_its_component_waits_for_it(tech, order, interval):
    """The entry holds the component FOR SHARE (catalog step 3) until it commits: an interval
    added meanwhile waits and does not judge this value; the next change finds it."""
    from accessions.tests.test_order_concurrency import race
    from results.tests.test_concurrency import entering

    first, added = race(
        entering(tech, order, {"ALB": "41.0"}),
        lambda: interval("ALB", low="25.0", high="40.0"),
    )
    assert not isinstance(first, Exception) and not isinstance(added, Exception), (first, added)
    assert judged(order, "ALB").judgement == Judgement.NO_INTERVAL
    enter(tech, order, {"ALB": "42.0"}, reason="Read again.")
    result = judged(order, "ALB")
    assert (result.judgement, result.interval_id, result.flag) == (
        Judgement.JUDGED,
        added.pk,
        Flag.HIGH,
    )


@pytest.mark.django_db(transaction=True)
def test_an_entry_waits_for_an_interval_being_added_and_is_judged_against_it(tech, order, interval):
    from accessions.tests.test_order_concurrency import race
    from results.tests.test_concurrency import entering

    added, entered = race(
        lambda: interval("ALB", low="25.0", high="40.0"),
        entering(tech, order, {"ALB": "41.0"}),
    )
    assert not isinstance(entered, Exception), entered
    result = judged(order, "ALB")
    assert (result.judgement, result.interval_id, result.flag) == (
        Judgement.JUDGED,
        added.pk,
        Flag.HIGH,
    )
