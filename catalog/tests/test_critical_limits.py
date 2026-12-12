"""Optional, exact, revision-bound limits for the staff call queue."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from catalog.interval_models import ReferenceInterval
from catalog.intervals import UnitShown, create_interval, update_interval
from catalog.tests.test_interval_database_rules import raw_insert, setting  # noqa: F401
from catalog.tests.test_interval_views import main, new_interval, numeric  # noqa: F401
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def _create(actor, component, dog, **limits):
    return create_interval(
        actor=actor,
        component=component,
        species=dog,
        unit_shown=UnitShown(component.unit_id, component.unit.revision),
        source="Invented interval",
        valid_from=date(2001, 1, 1),
        low="1.00",
        **limits,
    )


def test_critical_limits_are_optional_and_fixed_at_their_written_scale(keeper, numeric, dog):  # noqa: F811
    interval = _create(keeper, numeric, dog, critical_low="-0.1000", critical_high="2.000000")
    interval.refresh_from_db()
    assert str(interval.critical_low) == "-0.1000"
    assert str(interval.critical_high) == "2.000000"
    assert interval.critical_display == "Critical below -0.1000 or above 2.000000 mmol/L"
    event = AuditEvent.objects.get(action="referenceinterval.created")
    assert event.after["critical_low"] == "-0.1000"
    with pytest.raises(ValidationError, match="never change"):
        update_interval(
            actor=keeper,
            interval_id=interval.pk,
            expected_revision=1,
            reason="A different limit.",
            critical_high=Decimal("2.1"),
        )
    for values in [{"critical_high": None}, {"critical_low": Decimal("-0.1")}]:
        with pytest.raises(IntegrityError, match="Critical limits"), transaction.atomic():
            ReferenceInterval.objects.filter(pk=interval.pk).update(**values)


@pytest.mark.parametrize(
    "limits",
    [
        {"critical_high": "NaN"},
        {"critical_high": "1.1234567"},
        {"critical_low": "1000000000000"},
        {"critical_low": "3", "critical_high": "2"},
    ],
)
def test_limits_are_finite_bounded_and_ordered(keeper, numeric, dog, limits):  # noqa: F811
    with pytest.raises(ValidationError):
        _create(keeper, numeric, dog, **limits)
    with pytest.raises(TypeError, match="float"):
        _create(keeper, numeric, dog, critical_low=0.1)
    assert not ReferenceInterval.objects.exists()


def test_configuration_and_visibility_through_the_form(
    client,
    keeper,
    make_user,
    numeric,  # noqa: F811
    dog,  # noqa: F811
):
    url = reverse("catalog:interval-create")
    data = new_interval(numeric, dog, critical_low="0.00", critical_high="-0.10")
    reader = make_user("reader", "technologist")
    client.force_login(reader)
    assert client.post(url, data).status_code == 403
    with pytest.raises(PermissionDenied):
        _create(reader, numeric, dog, critical_high="1.20")
    client.force_login(keeper)
    invalid = client.post(url, data)
    assert "critical_high" in invalid.context["form"].errors
    assert invalid.context["form"]["critical_low"].value() == "0.00"
    assert not ReferenceInterval.objects.exists()
    saved = client.post(url, data | {"critical_high": ""})
    assert saved.status_code == 302
    interval = ReferenceInterval.objects.get()
    assert interval.critical_high is None
    assert "Critical below 0.00" in main(client.get(reverse("catalog:interval-list")))
    shown = client.get(reverse("catalog:interval-edit", args=[interval.pk]))
    assert "Critical below 0.00" in main(shown)
    assert "critical_low" not in shown.context["form"].fields
    client.force_login(reader)
    assert "Critical low limit" in main(client.get(saved["Location"]))
    preview = client.get(
        reverse("catalog:interval-preview"),
        {"species": dog.pk, "test": numeric.test_id, "on": data["valid_from"]},
    )
    assert "Critical below 0.00" in main(preview)


def test_raw_limits_must_have_the_same_scale_size_and_order(setting):  # noqa: F811
    for limits in (
        {"critical_low": "NaN"},
        {"critical_high": "Infinity"},
        {"critical_high": "-Infinity"},
        {"critical_high": "0.0000001"},
        {"critical_low": "1000000000000"},
        {"critical_low": "4.0", "critical_high": "3.0"},
    ):
        with pytest.raises(IntegrityError, match="refinterval_critical"):
            raw_insert(setting, **limits)
    raw_insert(setting, critical_low="-1.0000")
    assert str(ReferenceInterval.objects.get().critical_low) == "-1.0000"
