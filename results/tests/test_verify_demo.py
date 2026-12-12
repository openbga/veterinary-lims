"""Fresh demonstration seed, with independent expectations for the invented numbers."""

from collections import Counter
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from accessions.order_models import OrderedTest, OrderStatus
from accounts.models import User
from catalog.intervals import UnitShown, create_interval
from catalog.services import update_unit
from core.models import AuditEvent
from results import seed
from results.models import OrderComment, Result, ResultRevision
from results.tests.conftest import enter
from results.tests.test_seed import run_seed

# Ruled (26): the results seed's examples as it left them, before independent review moved the
# chemistry profile to reviewed and the blood count on (results.review_seed).
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("seed_before_review")]


# All numeric entries in the dog chemistry and cat blood count examples, including the
# first (superseded) value for albumin. Expected limits come from the example catalog.
NUMBERS = {
    ("CHEM", "GLU", "104"): ("70", "135", "mg/dL", ""),
    ("CHEM", "BUN", "18"): ("8", "28", "mg/dL", ""),
    ("CHEM", "CREA", "2.3"): ("0.5", "1.6", "mg/dL", "high"),
    ("CHEM", "ALT", "<10"): (None, "110", "U/L", ""),
    ("CHEM", "ALP", "62"): ("15", "140", "U/L", ""),
    ("CHEM", "TP", "5.0"): ("5.4", "7.6", "g/dL", "low"),
    ("CHEM", "ALB", "31"): ("2.6", "4.0", "g/dL", "high"),
    ("CHEM", "ALB", "3.1"): ("2.6", "4.0", "g/dL", ""),
    ("CBC", "WBC", "21.40"): ("5.00", "18.50", "×10³/µL", "high"),
    ("CBC", "HCT", "24.0"): ("29.0", "47.0", "%", "low"),
}


def test_every_seeded_number_and_its_revisions_use_the_seeded_limits(monkeypatch):
    run_seed(monkeypatch)
    current = Counter()
    revisions = Counter()
    for collection, seen in (
        (Result.objects.select_related("order__test", "component"), current),
        (
            ResultRevision.objects.select_related("result__order__test", "result__component"),
            revisions,
        ),
    ):
        for row in collection.select_related("interval__species", "interval__unit"):
            assert row.is_demo
            if row.value_decimal is None:
                assert row.interval_id is None and row.judgement == "not_judged" and not row.flag
                continue
            line = row if isinstance(row, Result) else row.result
            key = line.order.test.code, line.component.code, row.value_text
            if key == ("UA", "USG", "1.025"):
                # Ruled (seed): the demonstration shows one result with no matching interval,
                # the urinalysis's specific gravity (the example catalog keeps none for urine).
                assert row.interval_id is None and (row.judgement, row.flag) == ("no_interval", "")
                continue
            if key[0] == "DEMO-CALC":
                assert row.interval_id is None and (row.judgement, row.flag) == ("no_interval", "")
                assert key[2] == {"PART": "5.00", "TOTAL": "8.00", "SHARE": "0.62"}[key[1]]
                assert bool(row.calculation) == (key[1] == "SHARE")
                continue
            seen[key] += 1
            low, high, unit, flag = NUMBERS[key]
            interval = row.interval
            assert interval and interval.species.code == ("CAT" if key[0] == "CBC" else "DOG")
            assert interval.component_id == line.component_id
            assert row.unit_id == interval.unit_id
            assert (row.unit_symbol, row.interval_unit_symbol) == (unit, unit)
            assert (row.interval_low, row.interval_high) == (
                Decimal(low) if low else None,
                Decimal(high),
            )
            assert (interval.low, interval.high) == (row.interval_low, row.interval_high)
            assert row.interval_revision == interval.revision
            assert row.interval_is_demo and interval.is_demo
            assert (row.judgement, row.flag) == ("judged", flag), key
    assert revisions == Counter(NUMBERS.keys())
    assert current == revisions - Counter({("CHEM", "ALB", "31"): 1})
    assert Result.objects.filter(order__test__code="DEMO-CALC").count() == 3
    assert ResultRevision.objects.filter(result__order__test__code="DEMO-CALC").count() == 3


def test_seeded_values_and_limits_are_marked_on_all_result_surfaces(client, monkeypatch):
    run_seed(monkeypatch)
    client.force_login(User.objects.get(username="demo_technologist"))
    for test, value, limits in (
        ("CHEM", "3.1 g/dL", "2.6 to 4.0 g/dL"),
        ("CBC", "21.40 ×10³/µL", "5.00 to 18.50 ×10³/µL"),
        ("HW-AG", "Negative", None),
    ):
        order = OrderedTest.objects.get(test__code=test)
        for route in (
            "results:order",
            "results:enter",
            "results:complete",
            "accessions:order-detail",
        ):
            response = client.get(reverse(route, args=[order.pk]))
            assert response.status_code == 200, (test, route)
            html = response.content.decode()
            assert f"{value} (demonstration value)" in html, (test, route)
            if limits is not None:
                mark = f"Interval {limits} (demonstration values)"
                assert mark in html, (test, route)
                if route == "results:order":
                    # Once in the results table and once per value revision in history.
                    assert html.count(mark) >= (3 if test == "CHEM" else 2), test
            if test == "CHEM":
                assert "Not done: Demonstration seed:" in html
                assert "potassium is not reported. (demonstration value)" in html
                if route == "results:order":
                    assert "31 g/dL (demonstration value)" in html
        response = client.get(reverse("accessions:detail", args=[order.accession_id]))
        assert response.status_code == 200
        rows = response.content.decode().split("<tr>")
        summary = next(
            row.split("</tr>")[0]
            for row in rows
            if reverse("results:order", args=[order.pk]) in row
        )
        assert "Demonstration values" in summary


def test_changed_unit_claim_on_a_fresh_seed_leaves_the_example_out(monkeypatch):
    # A previous installation has no new organizations, so its seed never reaches this
    # case. Inject the catalog correction at the service boundary on a fresh installation.
    original_save = seed.save_results
    corrections = []

    def save_after_correction(**kwargs):
        order = OrderedTest.objects.get(pk=kwargs["order_id"])
        if order.test_code == "CHEM" and not corrections:
            unit = order.test.components.get(code="GLU").unit
            assert unit.symbol == "mg/dL"
            assert kwargs["shown"].units[unit.pk] == unit.revision
            changed = update_unit(
                actor=User.objects.get(username="demo_supervisor"),
                unit_id=unit.pk,
                expected_revision=unit.revision,
                reason="Synthetic verification of a changed symbol.",
                symbol="mg/L",
            )
            corrections.append((changed.symbol, changed.revision))
            assert changed.revision != kwargs["shown"].units[unit.pk]
        return original_save(**kwargs)

    monkeypatch.setattr(seed, "save_results", save_after_correction)
    output = run_seed(monkeypatch)
    assert len(corrections) == 1
    assert_chemistry_left_out(output)


def test_late_unit_mismatch_rolls_back_first_values_comment_and_history(monkeypatch):
    # The initial entries and comment succeed. Only the unit stated for the later
    # albumin correction differs from the catalog. The example must roll back whole.
    examples = tuple(
        (test, kind, values, complete, ("ALB", ("3.1", "g/L")) if test == "CHEM" else change)
        for test, kind, values, complete, change in seed.EXAMPLES
    )
    monkeypatch.setattr(seed, "EXAMPLES", examples)
    output = run_seed(monkeypatch)
    assert_chemistry_left_out(output)


def assert_chemistry_left_out(output):
    assert "Left out 1 example result" in output
    chem = OrderedTest.objects.get(test__code="CHEM")
    assert chem.status == OrderStatus.ORDERED and chem.revision == 1
    assert not chem.results.exists()
    assert not OrderComment.objects.filter(order=chem).exists()
    assert not AuditEvent.objects.filter(
        object_type="accessions.orderedtest",
        object_id=str(chem.pk),
        action="orderedtest.results_started",
    ).exists()
    assert OrderedTest.objects.get(test__code="HW-AG").status == OrderStatus.COMPLETE
    assert OrderedTest.objects.get(test__code="CBC").status == OrderStatus.IN_PROGRESS


def test_accession_flag_identifies_demo_limits_for_an_ordinary_measurement(
    client, tech, sup, order, dog
):
    component = order.test.components.get(code="ALB")
    create_interval(
        actor=sup,
        component=component,
        species=dog,
        valid_from=date(2000, 1, 1),
        high="40.0",
        source="Invented upper limit for this synthetic example.",
        unit_shown=UnitShown(component.unit_id, component.unit.revision),
        is_demo=True,
    )
    enter(tech, order, {"ALB": "41.0"})
    stored = Result.objects.get(order=order)
    assert stored.flag == "high" and stored.interval_is_demo and not stored.is_demo
    client.force_login(tech)
    detail = client.get(reverse("results:order", args=[order.pk]))
    assert detail.status_code == 200
    assert "Interval up to 40.0 g/L (demonstration values)" in detail.content.decode()
    assert "41.0 g/L (demonstration value)" not in detail.content.decode()

    accession = client.get(reverse("accessions:detail", args=[order.accession_id]))
    assert accession.status_code == 200
    row = next(
        candidate.split("</tr>")[0]
        for candidate in accession.content.decode().split("<tr>")
        if "ALB high" in candidate
    )
    assert "demonstration" in row.casefold(), "ALB high is shown without its demonstration limits"
