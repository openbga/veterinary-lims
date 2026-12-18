"""The reference interval in view while entering results (results.views.enter,
results.intervals.far_limits and is_far_outside): each numeric line shows the interval a save
would judge it against, or that none matches; a value far outside its interval is drawn again for
confirmation instead of being saved; the saved flag is still the one the save works out."""

import datetime
from decimal import Decimal

import pytest
from django.urls import reverse

from catalog.intervals import UnitShown, create_interval
from catalog.models import Component, Unit
from results.intervals import far_limits, is_far_outside
from results.models import Flag, Result
from results.tests.test_views import lines_of, post_data
from results.values import read_number
from results.views import FAR_CHANGED, FAR_CONFIRM

pytestmark = pytest.mark.django_db


def confirming(order, **typed):
    """What the page posts when its tick confirms these far values ({code: value as typed})."""
    ids = lines_of(order)
    return {
        "confirm_far": "on",
        "far_shown": " ".join(f"{ids[code]}={value}" for code, value in typed.items()),
    }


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
            valid_from=datetime.date(2000, 1, 1),
            unit_shown=UnitShown(unit.pk, unit.revision) if unit else UnitShown(None),
            low=low,
            high=high,
            **values,
        )

    return make


class Limits:
    def __init__(self, low=None, high=None, critical_low=None, critical_high=None, unit_id=1):
        self.low, self.high = low, high
        self.critical_low, self.critical_high = critical_low, critical_high
        self.unit_id = unit_id


def D(text):
    return None if text is None else Decimal(text)


@pytest.mark.parametrize(
    ("limits", "far"),
    [
        (("25.0", "40.0", None, None), (Decimal("12.5"), Decimal("80.0"))),
        (("25.0", "40.0", "20.0", "50.0"), (Decimal("20.0"), Decimal("50.0"))),
        (("25.0", "40.0", None, "60.0"), (Decimal("12.5"), Decimal("60.0"))),
        ((None, "1.4", None, None), (None, Decimal("2.8"))),
        (("0", "6.00", None, None), (None, Decimal("12.00"))),
        (("-2.0", "2.0", None, None), (None, Decimal("4.0"))),
    ],
)
def test_far_means_beyond_the_critical_limit_or_half_and_twice_the_interval(limits, far):
    low, high, critical_low, critical_high = (D(value) for value in limits)
    assert far_limits(Limits(low, high, critical_low, critical_high)) == far


@pytest.mark.parametrize(
    ("typed", "far"),
    [
        ("80.0", False),  # equal to the far limit: not beyond it
        ("80.1", True),
        ("12.5", False),
        ("12.4", True),
        ("<12.5", True),  # every value it allows is below the far limit
        ("<20.0", False),
        (">80.0", True),
        (">50.0", False),
    ],
)
def test_a_value_is_far_by_what_it_says_for_certain(typed, far):
    limits = Limits(Decimal("25.0"), Decimal("40.0"))
    assert is_far_outside(read_number(typed, decimals=1), limits, 1) is far


def test_no_interval_or_another_unit_is_never_far():
    reading = read_number("900.0", decimals=1)
    assert not is_far_outside(reading, None, 1)
    assert not is_far_outside(reading, Limits(Decimal("25.0"), Decimal("40.0"), unit_id=2), 1)


def test_each_numeric_line_shows_its_interval_or_that_none_matches(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0", is_demo=True)
    client.force_login(tech)
    page = client.get(reverse("results:enter", args=[order.pk])).content.decode()
    assert "Reference interval 25.0 to 40.0 g/L (demonstration values), for Dog." in page
    assert 'data-low="25.0" data-high="40.0" data-far-low="12.5" data-far-high="80.0"' in page
    assert "No interval: No reference interval matches this animal." in page
    assert page.count("data-vr-interval-flag") == 1
    assert "Values far outside the reference interval" not in page


def test_a_far_value_is_drawn_again_for_confirmation_then_saved(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    asked = client.post(url, post_data(order, {"ALB": "90.0", "GLU": "5.00"}))
    assert asked.status_code == 200
    assert not Result.objects.filter(order=order).exists()
    assert FAR_CONFIRM in asked.context["form"].errors["confirm_far"]
    page = asked.content.decode()
    assert "Values far outside the reference interval" in page
    assert 'value="90.0"' in page  # what was typed stays in the form
    saved = client.post(
        url, post_data(order, {"ALB": "90.0", "GLU": "5.00"}, **confirming(order, ALB="90.0"))
    )
    assert saved.status_code == 302
    result = Result.objects.get(order=order, component__code="ALB")
    assert result.flag == Flag.HIGH  # the flag is still worked out by the save


def test_a_value_outside_but_not_far_saves_without_asking(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    assert client.post(url, post_data(order, {"ALB": "45.0"})).status_code == 302
    assert Result.objects.get(order=order, component__code="ALB").flag == Flag.HIGH


def test_the_critical_limit_decides_far_where_one_is_set(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0", critical_high="50.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    asked = client.post(url, post_data(order, {"ALB": "55.0"}))
    assert asked.status_code == 200 and "confirm_far" in asked.context["form"].errors
    assert not Result.objects.filter(order=order).exists()


def test_a_saved_far_value_is_not_asked_about_again(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    client.post(url, post_data(order, {"ALB": "90.0"}, **confirming(order, ALB="90.0")))
    again = client.post(url, post_data(order, {"ALB": "90.0", "GLU": "5.00"}))
    assert again.status_code == 302
    assert Result.objects.filter(order=order, component__code="GLU").exists()


def test_a_line_not_done_is_not_asked_about(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    data = post_data(order, {"GLU": "5.00"})
    page = client.get(url)
    name = next(f for f in page.context["form"].fields if f.endswith("-not-done"))
    data[name] = "Specimen haemolysed"
    assert client.post(url, data).status_code == 302


def test_a_tick_confirms_only_the_values_it_was_given_for(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    for ticked in (
        {"confirm_far": "on"},  # a tick with no values asked about
        confirming(order, ALB="85.0"),  # a tick given for another value
    ):
        asked = client.post(url, post_data(order, {"ALB": "90.0"}, **ticked))
        assert asked.status_code == 200 and "confirm_far" in asked.context["form"].errors
        page = asked.content.decode()
        assert f'name="far_shown" value="{lines_of(order)["ALB"]}=90.0"' in page
        assert not asked.context["form"]["confirm_far"].value()  # drawn again unticked
    assert not Result.objects.filter(order=order).exists()


def test_two_qualifiers_are_refused_by_the_save_not_asked_about(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    ids = lines_of(order)
    data = post_data(order, {"ALB": ">90.0"}, **{f"line-{ids['ALB']}-qualifier": ">"})
    refused = client.post(reverse("results:enter", args=[order.pk]), data)
    assert refused.status_code == 200
    assert "confirm_far" not in refused.context["form"].errors
    assert not Result.objects.filter(order=order).exists()


def test_an_interval_ended_while_saving_is_said_not_silent(
    client, tech, order, interval, monkeypatch
):
    from results import views

    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    real, calls = views.entry_intervals, []

    def ended_after_the_check(order, lines):
        calls.append(1)
        found = real(order, lines)
        return found if len(calls) == 1 else dict.fromkeys(found)

    monkeypatch.setattr(views, "entry_intervals", ended_after_the_check)
    asked = client.post(
        reverse("results:enter", args=[order.pk]), post_data(order, {"ALB": "90.0"})
    )
    assert asked.status_code == 200
    assert FAR_CHANGED in asked.context["form"].non_field_errors()
    assert not Result.objects.filter(order=order).exists()


def test_the_page_carries_the_saved_value_for_the_preview(client, tech, order, interval):
    interval("ALB", low="25.0", high="40.0")
    client.force_login(tech)
    url = reverse("results:enter", args=[order.pk])
    client.post(url, post_data(order, {"ALB": "90.0"}, **confirming(order, ALB="90.0")))
    assert 'data-saved="90.0"' in client.get(url).content.decode()
