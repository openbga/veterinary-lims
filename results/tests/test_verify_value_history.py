"""Value validation and the explanation kept with a superseded measurement."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags

from catalog.intervals import UnitShown, create_interval
from catalog.lab_tests import update_component
from results.models import Result
from results.tests.conftest import enter
from results.tests.test_review_integrity import record_revision

pytestmark = pytest.mark.django_db


def test_validating_a_model_before_saving_still_refuses_a_float(tech, order):
    """A representable fraction isolates the input-type rule from numeric roundoff."""
    enter(tech, order, {"ALB": "1.0"})
    row = Result.objects.get(order=order)
    row.value_decimal = 0.5
    row.value_text = "0.5"
    row.revision += 1
    row.changed_at = timezone.now()
    with pytest.raises((TypeError, ValidationError)), transaction.atomic():
        row.full_clean()
        row.save()
        record_revision(row, actor=tech, reason="Synthetic second reading.")


def test_history_explains_a_superseded_result_was_in_another_unit(
    order, tech, sup, dog, mmol, client
):
    component = order.test.components.get(code="ALB")
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Synthetic change for subsequent orders.",
        unit=mmol,
    )
    create_interval(
        actor=sup,
        component=component.pk,
        species=dog.pk,
        valid_from=date(2000, 1, 1),
        unit_shown=UnitShown(mmol.pk, mmol.revision),
        low="0.4",
        high="0.7",
        source="Synthetic reference interval.",
    )
    enter(tech, order, {"ALB": "5.0"})
    client.force_login(tech)
    url = reverse("results:order", args=[order.pk])
    page = client.get(url)
    assert page.status_code == 200
    assert "not compared" in strip_tags(page.content.decode()).lower()
    enter(tech, order, {"ALB": ("not done", "Unsuitable sample.")}, reason="Review of sample.")
    first = Result.objects.get(order=order).revisions.get(number=1)
    assert first.judgement == "other_unit" and first.flag == ""
    page = client.get(url)
    assert page.status_code == 200
    html = page.content.decode()
    history = strip_tags(
        html.split('<ol class="vr-timeline"', 1)[1].split(">", 1)[1].split("</ol>")[0]
    ).lower()
    assert "0.4 to 0.7 mmol/l" in history and "5.0 g/l" in history
    assert "not compared" in history or "another unit" in history
