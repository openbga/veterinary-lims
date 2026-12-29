"""Synthetic calculations, corrected inputs and the immutable working behind each result."""

import json
from copy import deepcopy
from decimal import ROUND_CEILING, Decimal, localcontext

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.urls import reverse

from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import race
from authorizations.tests.helpers import authorize
from catalog.lab_tests import add_component, update_component
from catalog.revisions import revision_components
from catalog.services import update_unit
from core.models import AuditEvent
from reports.content import read_accession
from reports.tests.conftest import laboratory, pdf_text, release  # noqa: F401
from results import bulk, calculations, services
from results.models import Result, ResultRevision
from results.tests.conftest import claim_now, complete, enter, grant_review, review
from results.tests.test_concurrency import entering
from results.tests.test_review_integrity import record_revision
from results.tests.test_verify_interval_upgrade import study
from results.tests.test_views import lines_of, post_data

pytestmark = pytest.mark.django_db


# The shared entry team holds Clinical pathology grants. This module's test belongs to serology,
# so the people who work on it here hold that section's grants as well.
@pytest.fixture
def sup(sup, serology):
    authorize(sup, sup, serology)
    return sup


@pytest.fixture
def tech(tech, sup, serology):
    authorize(sup, tech, serology)
    return tech


@pytest.fixture
def reviewer(reviewer, sup, serology):
    authorize(sup, reviewer, serology, action="review")
    return reviewer


@pytest.fixture
def calculated(sup, tech, specimen, make_test, serology, serum, grams):
    test = make_test("MATH", "Invented numbers", serology, [], [serum], components=[])

    def number(code, position, **settings):
        return add_component(
            actor=sup,
            test_id=test.pk,
            name=f"Example {code}",
            code=code,
            order=position,
            kind="numeric",
            decimals=settings.pop("decimals", 2),
            **settings,
        )

    # Reverse print order. Two descendants share the first calculated line.
    a = number("A", 5, decimals=6)
    b = number("B", 4, decimals=6)
    ratio = number("R", 3, operation="ratio", first_input=a, second_input=b, rounding="half_even")
    number("S", 2, operation="sum", first_input=ratio, second_input=b, rounding="half_up")
    number(
        "P",
        1,
        operation="product",
        first_input=ratio,
        second_input=b,
        rounding="half_up",
        unit=grams,
    )
    return place(tech, specimen, test)[0]


def by_code(order):
    return {row.component.code: row for row in order.results.select_related("component")}


def test_wait_then_save_and_correct_through_a_rounded_tie(calculated, tech, sup, dog, grams):
    ids = lines_of(calculated)
    components = revision_components(calculated.test_revision)
    assert [line.code for line in components] == ["P", "S", "R", "B", "A"]
    assert [line.code for line in calculations.descendants(components, [ids["A"]])] == [
        "R",
        "P",
        "S",
    ]
    interval = study(sup, calculated.test.components.get(code="P"), dog, grams)
    before = calculated.revision
    enter(tech, calculated, {"A": "5.00"})
    assert set(by_code(calculated)) == {"A"}
    with pytest.raises(ValidationError, match="Still to enter.*B") as refusal:
        complete(tech, calculated)
    assert "P, S, R" not in str(refusal.value)
    first = enter(tech, calculated, {"B": "8.00"})
    assert first.order.revision == before + 2
    assert [row.component.code for row in first.results] == ["P", "S", "R", "B"]
    rows = by_code(calculated)
    assert {key: row.value_text for key, row in rows.items()} == {
        "A": "5.00",
        "B": "8.00",
        "R": "0.62",
        "P": "4.96",
        "S": "8.62",
    }
    assert rows["P"].interval == interval
    assert rows["P"].unit_symbol == "g/L" and rows["P"].flag == "low"
    assert rows["P"].calculation["inputs"][0]["value"] == "0.62"
    assert rows["R"].calculation == {
        "version": 1,
        "decimals": 2,
        "formula": {
            "operation": "ratio",
            "first": ids["A"],
            "second": ids["B"],
            "rounding": "half_even",
        },
        "inputs": [
            {
                "component": ids[code],
                "code": code,
                "result": rows[code].pk,
                "revision": 1,
                "value": value,
                "unit": "",
                "not_done": "",
                "is_demo": False,
            }
            for code, value in [("A", "5.00"), ("B", "8.00")]
        ],
    }
    reason = "Checked the first input."
    with pytest.raises(ValidationError, match="why"):
        enter(sup, calculated, {"A": "4.96"})
    corrected = enter(sup, calculated, {"A": "4.96"}, reason=reason)
    assert corrected.order.revision == before + 3
    assert len(corrected.results) == 4
    now = by_code(calculated)
    assert now["B"].revision == 1
    for code in ("R", "P", "S"):
        result = now[code]
        original, changed = result.revisions.order_by("number")
        assert original.calculation == rows[code].calculation
        assert changed.calculation == result.calculation != original.calculation
        assert [item["revision"] for item in changed.calculation["inputs"]] == [2, 1]
        assert original.value_text == changed.value_text
        assert original.changed_by == tech and changed.changed_by == sup
        assert changed.reason == reason and changed.changed_at == now["A"].changed_at
        for revision in (original, changed):
            with localcontext() as caller:
                caller.prec = 1
                caller.rounding = ROUND_CEILING
                replay = calculations.replay(revision.calculation)
            assert replay.reading.text == revision.value_text
        event = AuditEvent.objects.get(action="result.changed", object_id=str(result.pk))
        assert event.actor == sup and event.reason == reason
        assert event.after["revision"] == 2 and "calculation" not in event.after
    with pytest.raises(ValidationError, match="Nothing changed"):
        enter(sup, calculated, {"A": "4.96000"})
    assert ResultRevision.objects.count() == 9
    changed = enter(tech, calculated, {"A": "8", "B": "4"}, reason="Both checked.")
    assert len(changed.results) == 5
    assert by_code(calculated)["R"].value_text == "2.00"


def test_unavailable_outcomes_propagate_and_recover(calculated, tech):
    enter(tech, calculated, {"A": "5", "B": "-0.00"})
    for case, expected in (
        ({}, calculations.ZERO),
        ({"B": ">8"}, calculations.QUALIFIED),
        ({"B": ("not done", "Invented example.")}, calculations.NOT_DONE),
        ({"A": "999999999999.999999", "B": "0.000001"}, calculations.OVERFLOW),
    ):
        if case:
            enter(tech, calculated, case, reason="Checked the input.")
        rows = by_code(calculated)
        assert rows["R"].not_done_reason == expected
        for code in ("S", "P"):
            assert rows[code].not_done_reason == calculations.NOT_DONE
        for code in ("R", "S", "P"):
            row = rows[code]
            assert row.value_decimal is None and row.value_text == "" and row.unit_id is None
            assert row.judgement == "not_judged" and not row.flag
            assert calculations.replay(row.calculation).not_done == row.not_done_reason
    complete(tech, calculated)
    enter(tech, calculated, {"A": "-0.000001", "B": "2"}, reason="Corrected both inputs.")
    rows = by_code(calculated)
    assert rows["R"].value_text == "0.00" and rows["R"].value_decimal == Decimal("0.00")
    assert rows["S"].value_text == "2.00" and rows["P"].value_text == "0.00"
    assert not any(row.is_not_done for row in rows.values())


def test_a_saved_demo_input_marks_every_dependent_result_and_revision(calculated, tech):
    enter(tech, calculated, {"A": "5.00"}, demo=True)
    enter(tech, calculated, {"B": "8.00"})
    initial = by_code(calculated)
    assert {code for code, row in initial.items() if row.is_demo} == {"A", "R", "P", "S"}
    enter(tech, calculated, {"A": "7"}, reason="Correct the demonstration input.")
    assert not calculated.results.filter(is_demo=True).exists()
    for row in calculated.results.filter(calculation__isnull=False):
        before, after = row.revisions.order_by("number")
        assert before.is_demo and before.calculation["inputs"][0]["is_demo"]
        assert not after.is_demo and not after.calculation["inputs"][0]["is_demo"]


def test_no_manual_values_even_when_posted_with_valid_inputs(
    calculated, client, tech, other, make_user
):
    url = reverse("results:enter", args=[calculated.pk])
    for actor in (make_user("reader", "billing"), make_user("portal", client=other)):
        with pytest.raises(PermissionDenied):
            enter(actor, calculated, {"A": "10", "B": "20"})
        client.force_login(actor)
        assert client.post(url, post_data(calculated, {"A": "10"})).status_code == 403
    client.force_login(tech)
    name = f"line-{lines_of(calculated)['R']}"
    page = client.get(url)
    assert "Waiting for A" in page.content.decode()
    assert "A ÷ B" in page.content.decode()
    for suffix, value in (("", "0.50"), ("-not-done", "Do not use"), ("-qualifier", "<")):
        assert name + suffix not in page.context["form"].fields
        data = post_data(calculated, {"A": "10", "B": "20"})
        data[name + suffix] = value
        refused = client.post(url, data)
        assert refused.status_code == 200
        assert services.CALCULATED in refused.context["form"].non_field_errors()
    for supplied in ("0.50", ("not done", "Override"), ""):
        with pytest.raises(ValidationError, match="calculated"):
            enter(tech, calculated, {"A": "10", "B": "20", "R": supplied})
    assert not calculated.results.exists()


def test_output_unit_claim_and_audit_failure_roll_back_all_values(
    calculated, tech, sup, grams, client, monkeypatch
):
    old = claim_now(calculated)
    posted = post_data(calculated, {"A": "5", "B": "8"})
    update_unit(
        actor=sup,
        unit_id=grams.pk,
        expected_revision=grams.revision,
        symbol="g/L*",
        reason="Synthetic spelling correction.",
    )
    with pytest.raises(ValidationError, match="unit was corrected"):
        enter(tech, calculated, {"A": "5", "B": "8"}, shown=old)
    client.force_login(tech)
    refused = client.post(reverse("results:enter", args=[calculated.pk]), posted)
    assert refused.status_code == 200 and "g/L*" in refused.content.decode()
    assert "unit was corrected" in refused.content.decode()
    assert not calculated.results.exists()
    real = services.record_event

    def fail(**kwargs):
        if kwargs["action"] == "result.entered" and kwargs["after"]["component_code"] == "S":
            raise RuntimeError("Failed to record the calculated line.")
        return real(**kwargs)

    monkeypatch.setattr(services, "record_event", fail)
    with pytest.raises(RuntimeError, match="calculated line"):
        enter(tech, calculated, {"A": "5", "B": "8"})
    assert not ResultRevision.objects.exists() and not Result.objects.exists()
    assert not AuditEvent.objects.filter(action="result.entered").exists()
    before = calculated.revision
    calculated.refresh_from_db()
    assert calculated.revision == before


def test_review_history_and_release_keep_the_ordered_working(
    calculated, tech, sup, serology, reviewer, client
):
    ratio = calculated.test.components.get(code="R")
    changed = update_component(
        actor=sup,
        component_id=ratio.pk,
        expected_revision=ratio.revision,
        reason="Later rule.",
        operation="product",
        rounding="half_up",
        decimals=4,
    )
    enter(tech, calculated, {"A": "5.00", "B": "8.00"})
    enter(tech, calculated, {"A": "4.96"}, reason="New reading.")
    client.force_login(tech)
    for route in ("results:enter", "results:order", "accessions:order-detail"):
        page = client.get(reverse(route, args=[calculated.pk])).content.decode()
        assert "A ÷ B · Half to even · 2 decimal places" in page
        assert "A = 4.96 (revision 2)" in page and "B = 8.00 (revision 1)" in page
        assert "A × B" not in page
    complete(tech, calculated)
    # The entrant holds a review grant too, so only independence refuses the review.
    authorize(sup, grant_review(tech), serology, action="review")
    with pytest.raises(ValidationError, match="entered or changed"):
        review(tech, calculated)
    client.force_login(reviewer)
    page = client.get(reverse("results:review", args=[calculated.pk])).content.decode()
    for text in ("A ÷ B", "A = 5.00 (revision 1)", "A = 4.96 (revision 2)", "New reading."):
        assert text in page
    assert "Example R" not in json.dumps(read_accession(calculated.accession_id).content)
    review(reviewer, calculated)
    with pytest.raises(ValidationError, match="reviewed"):
        enter(tech, calculated, {"B": "1"}, reason="Refused.")
    with pytest.raises(IntegrityError, match="reviewed"), transaction.atomic():
        calculated.results.filter(component__code="A").update(revision=F("revision") + 1)
    version = release(reviewer, calculated.accession).version
    original = (version.content, bytes(version.pdf))
    assert "0.62" in original[0] and "0.62" in " ".join(pdf_text(original[1]))
    assert "A ÷ B" not in original[0] and "calculation" not in original[0]
    update_component(
        actor=sup,
        component_id=ratio.pk,
        expected_revision=changed.revision,
        reason="Newer rule.",
        rounding="half_even",
    )
    version.refresh_from_db()
    assert (version.content, bytes(version.pdf)) == original
    assert calculations.replay(by_code(calculated)["R"].calculation).reading.text == "0.62"


@pytest.mark.django_db(transaction=True)
def test_concurrent_correction_cannot_mix_the_two_revisions(calculated, tech, sup):
    enter(tech, calculated, {"A": "5", "B": "8"})
    _, stale = race(
        entering(tech, calculated, {"A": "6"}, reason="Checked A."),
        entering(sup, calculated, {"B": "10"}, reason="Checked B."),
    )
    assert isinstance(stale, ValidationError) and services.ORDER_CHANGED in stale.messages
    rows = by_code(calculated)
    assert rows["R"].value_text == "0.75"
    assert [source["revision"] for source in rows["R"].calculation["inputs"]] == [2, 1]
    assert rows["R"].revision == rows["P"].revision == rows["S"].revision == 2


def test_database_checks_inputs_output_and_revision_and_requires_recalculation(
    calculated, tech, add
):
    other = place(tech, add(decision="accepted"), calculated.test)[0]
    for order in (calculated, other):
        enter(tech, order, {"A": "5.00", "B": "8.00"})
    rows = by_code(calculated)
    ratio = rows["R"]
    with pytest.raises(IntegrityError, match="manual result"), transaction.atomic():
        calculated.results.filter(pk=rows["A"].pk).update(revision=2, calculation=ratio.calculation)
    with pytest.raises(IntegrityError, match="ordered precision"), transaction.atomic():
        calculated.results.filter(pk=rows["A"].pk).update(revision=2, value_text="5.0000000")
    with pytest.raises(IntegrityError, match="latest inputs"), transaction.atomic():
        _revise_input(rows["A"], tech)
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS results_current_calculations IMMEDIATE")
    rows = by_code(calculated)
    settings = "ordered formula and both current input revisions"
    answer_mismatch = "reproduce the ordered calculation"
    for test, message in (
        ("hide", settings),
        ("stale", settings),
        ("foreign", settings),
        ("formula", settings),
        ("rounding", settings),
        ("number", answer_mismatch),
        ("reason", answer_mismatch),
        ("history", "A revision records its result"),
    ):
        with pytest.raises(IntegrityError, match=message), transaction.atomic():
            source = calculated.results.get(pk=rows["A"].pk)
            _revise_input(source, tech)
            copy = deepcopy(ratio.calculation)
            copy["inputs"][0].update(revision=2, value="6")
            if test == "hide":
                copy = None
            elif test == "stale":
                copy = ratio.calculation
            elif test == "foreign":
                copy["inputs"][1] = by_code(other)["R"].calculation["inputs"][1]
            elif test == "formula":
                copy["formula"]["operation"] = "sum"
            elif test == "rounding":
                copy["formula"]["rounding"] = "half_up"
            answer = "0.76" if test == "number" else "0.75"
            if test == "reason":
                calculated.results.filter(pk=ratio.pk).update(
                    revision=2,
                    calculation=copy,
                    value_text="",
                    value_decimal=None,
                    not_done_reason="Made up.",
                    judgement="not_judged",
                    collected_on=None,
                )
            else:
                calculated.results.filter(pk=ratio.pk).update(
                    revision=2, calculation=copy, value_text=answer, value_decimal=Decimal(answer)
                )
            if test == "history":
                updated = calculated.results.get(pk=ratio.pk)
                record_revision(updated, actor=tech, reason="Check.", calculation=ratio.calculation)
    assert ResultRevision.objects.filter(result=ratio).count() == 1


def _revise_input(source, actor):
    source.value_text = "6"
    source.value_decimal = Decimal("6")
    source.revision += 1
    source.save()
    record_revision(source, actor=actor, reason="Independent synthetic check.")


def test_a_runs_column_saves_the_input_of_a_line_with_another_unit(
    calculated, tech, sup, grams, client
):
    """The product has a unit its inputs do not: the column says which one it was drawn with, and
    a change to that unit since is refused like a change to the line's own."""
    from accessions.tests.test_views import drawn_value
    from runs.tests.conftest import new_run

    revision, ids = calculated.test_revision, lines_of(calculated)
    run = new_run(tech, calculated.test)
    client.force_login(tech)

    def drawn(code, typed):
        path = reverse("runs:enter", args=[run.pk, revision.pk, ids[code]])
        page = client.get(path)
        (box,) = page.context["form"].names
        return path, {"shown": drawn_value(page, "shown"), box: typed}

    path, data = drawn("A", "1")
    assert client.post(path, data).status_code == 302
    path, data = drawn("B", "4")
    update_unit(
        actor=sup,
        unit_id=grams.pk,
        expected_revision=grams.revision,
        reason="Correct the synthetic unit label.",
        symbol="g/dL",
    )
    refused = client.post(path, data)
    assert refused.context["form"].non_field_errors() == [bulk.STALE]
    assert "B" not in by_code(calculated)
    path, data = drawn("B", "4")
    assert client.post(path, data).status_code == 302
    rows = by_code(calculated)
    assert (rows["R"].value_text, rows["P"].value_text) == ("0.25", "1.00")
