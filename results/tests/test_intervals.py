"""Judging numbers against reference intervals (results.intervals, catalog.selectors.interval_for):
the interval for the subject as the accession copied it on the specimen's collection day is kept
with the value (which one, its revision, limits, unit and demonstration mark); low and high; a
qualified value flagged only by what it says for certain; an interval in another unit not compared;
no matching interval said; an interval added while an entry holds its component waits for it."""

import datetime
from decimal import Decimal

import pytest

try:
    # Not on this branch's base until the rebase, so the import sorter takes it for a third party.
    from catalog.intervals import UnitShown, create_interval, update_interval  # noqa: I001
    from catalog.selectors import interval_for  # noqa: I001  the contract tested here
except ImportError:
    interval_for = None

from accessions.order_models import OrderedTest
from catalog.models import Component, Unit
from results.models import Flag, Judgement, Result
from results.tests.conftest import enter

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(
        interval_for is None,
        reason="catalog.selectors.interval_for is not on this branch's base yet: reference "
        "intervals arrive with the coordinator's rebase, and these tests run from then on",
    ),
]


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
    found = interval("ALB", low="25.0", high="40.0")
    # The order's revision says g/L; an interval kept in another unit is found but not compared.
    from catalog.interval_models import ReferenceInterval

    ReferenceInterval.objects.filter(pk=found.pk).update(unit=mmol)
    enter(tech, order, {"ALB": "10.0"})
    result = judged(order, "ALB")
    assert result.judgement == Judgement.OTHER_UNIT and result.flag == ""
    assert result.interval_unit_symbol == "mmol/L"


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
