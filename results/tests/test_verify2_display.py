"""Round-two verification of the saved comparison and its explanation on staff pages."""

import re
from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils.html import strip_tags

from accessions.order_models import OrderedTest
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import place
from accounts.models import User
from catalog.intervals import UnitWritten, create_interval
from catalog.lab_tests import update_component
from results.models import Result
from results.tests.conftest import enter
from results.tests.test_seed import run_seed

pytestmark = pytest.mark.django_db


def page_text(client, route, pk):
    response = client.get(reverse(route, args=[pk]))
    assert response.status_code == 200
    return " ".join(strip_tags(response.content.decode()).split())


def test_completion_shows_each_age_used_after_the_collection_day_is_corrected(
    client, cs, tech, sup, panel, add, subject, value
):
    """A saved result keeps its original age, a later line uses the corrected collection day."""
    birth = subject.birth_date
    for code, symbol, limits in (
        ("ALB", "g/L", {"age_under": 11, "age_under_unit": "days"}),
        ("GLU", "mmol/L", {"age_from": 11, "age_from_unit": "days"}),
    ):
        create_interval(
            actor=sup,
            component=panel.components.get(code=code),
            species=subject.species_id,
            low="2",
            source="Synthetic age-specific comparison.",
            valid_from=birth,
            unit_shown=UnitWritten(symbol),
            **limits,
        )
    specimen = add(decision="accepted", collected_on=birth + timedelta(days=10))
    order = place(tech, specimen, panel)[0]
    enter(tech, order, {"ALB": "1.0"})
    specimen.refresh_from_db()
    correct_specimen(
        actor=cs,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        collected_on=birth + timedelta(days=12),
        collected_shown=specimen.accession.collected_on,
        reason="Correct the collection day on the synthetic requisition.",
    )
    enter(
        tech,
        order,
        {
            "GLU": "4.00",
            "RATIO": ("not done", "Insufficient synthetic material."),
            "HW": value("NEG").pk,
            "NOTE": "Synthetic panel complete.",
        },
    )
    assert Result.objects.filter(order=order).count() == 5
    readings = Result.objects.filter(order=order, judgement="judged").order_by("component__code")
    assert list(readings.values_list("component__code", "age_days", "judgement", "flag")) == [
        ("ALB", 10, "judged", "low"),
        ("GLU", 12, "judged", ""),
    ]
    client.force_login(tech)
    text = page_text(client, "results:complete", order.pk)
    assert "12 days" in text and "1.0 g/L" in text and "4.00 mmol/L" in text
    assert "10 days" in text, "The completion page omits the age used for the saved albumin."


def test_each_other_unit_history_entry_explains_its_own_comparison(
    client, tech, sup, order, dog, mmol
):
    component = order.test.components.get(code="ALB")
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Use a different unit on future synthetic orders.",
        unit=mmol,
    )
    create_interval(
        actor=sup,
        component=component,
        species=dog,
        high="0.7",
        valid_from=date(2000, 1, 1),
        source="Synthetic interval in the new unit.",
        unit_shown=UnitWritten("mmol/L"),
    )
    enter(tech, order, {"ALB": "5.0"})
    enter(sup, order, {"ALB": "6.0"}, reason="First synthetic correction.")
    enter(tech, order, {"ALB": ("not done", "Specimen withdrawn.")}, reason="Withdraw reading.")
    revisions = Result.objects.get(order=order).revisions.order_by("number")
    assert list(revisions.values_list("judgement", "flag")) == [
        ("other_unit", ""),
        ("other_unit", ""),
        ("not_judged", ""),
    ]
    client.force_login(tech)
    response = client.get(reverse("results:order", args=[order.pk]))
    assert response.status_code == 200
    timeline = (
        response.content.decode()
        .split('<ol class="vr-timeline"', 1)[1]
        .split(">", 1)[1]
        .split("</ol>")[0]
    )
    entries = [
        strip_tags(item) for item in re.split(r'<li class="vr-history-item"[^>]*>', timeline)[1:]
    ]
    compared = [entry for entry in entries if "0.7 mmol/L" in entry]
    assert len(compared) == 2
    for entry, value in zip(compared, ["6.0 g/L", "5.0 g/L"], strict=True):  # newest first
        assert value in entry
        assert "not compared" in entry.lower()


def test_flags_from_demo_limits_are_identified_on_each_page_and_after_correction(
    client, tech, sup, order, dog
):
    component = order.test.components.get(code="ALB")
    create_interval(
        actor=sup,
        component=component,
        species=dog,
        low="20",
        high="40",
        valid_from=date(2000, 1, 1),
        source="Invented two-sided limits.",
        is_demo=True,
        unit_shown=UnitWritten("g/L"),
    )
    enter(tech, order, {"ALB": "41.0"})
    enter(sup, order, {"ALB": "19.0"}, reason="Correct synthetic measurement.")
    client.force_login(tech)
    for route, pk in (
        ("results:order", order.pk),
        ("results:enter", order.pk),
        ("results:complete", order.pk),
        ("accessions:order-detail", order.pk),
        ("accessions:detail", order.accession_id),
    ):
        text = page_text(client, route, pk).lower()
        assert "low (demonstration limits)" in text, route
        assert "19.0 g/l (demonstration value)" not in text, route
        if route == "results:order":
            assert "high (demonstration limits)" in text
            assert text.count("low (demonstration limits)") >= 2


def test_seed_keeps_four_open_urinalysis_lines_and_shows_the_no_match(client, monkeypatch):
    run_seed(monkeypatch)
    order = OrderedTest.objects.get(test__code="UA")
    gravity = Result.objects.get(order=order)
    assert (gravity.component.code, gravity.value_text, gravity.flag) == ("USG", "1.025", "")
    client.force_login(User.objects.get(username="demo_technologist"))
    response = client.get(reverse("results:order", args=[order.pk]))
    assert response.status_code == 200
    assert len(response.context["missing"]) == 4
    assert {"PH", "SEDIMENT", "PROT"}.issubset(response.context["missing"])
    text = strip_tags(response.content.decode())
    assert "1.025 (demonstration value)" in text
    assert "No reference interval matches" in text
