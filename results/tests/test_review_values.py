"""Independent checks of result reading, frozen lines and the catalog values shown at entry."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from html import escape

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError, connection, transaction
from django.urls import reverse
from django.utils import timezone

from accessions.order_models import OrderedTest
from accessions.tests.order_fixtures import place
from accessions.tests.test_order_concurrency import in_thread
from catalog.choice_lists import add_choice_value, create_choice_list
from catalog.lab_tests import add_component, update_component
from catalog.models import ResultKind
from catalog.services import update_unit
from core import seeding
from results import seed
from results.models import Result, ResultRevision
from results.selectors import order_results
from results.services import Line, ShownClaim, save_results
from results.tests.conftest import claim_now, enter
from results.tests.test_seed import run_seed
from results.tests.test_views import lines_of, post_data
from results.values import flag, read_number


@pytest.mark.parametrize(
    ("typed", "number", "qualifier"),
    [
        ("-0", "0", ""),
        ("-0.000000", "0.000000", ""),
        ("\u3000> 0.000001\t", "0.000001", ">"),
        ("<-5", "-5", "<"),
        ("< -0.50", "-0.50", "<"),
        (">999999999999.999999", "999999999999.999999", ">"),
        ("2.000000", "2.000000", ""),
    ],
)
def test_reading_preserves_writing_and_exact_decimal(typed, number, qualifier):
    reading = read_number(typed, decimals=6)
    assert reading.text == typed.strip()
    assert reading.qualifier == qualifier
    assert isinstance(reading.number, Decimal)
    assert reading.number.as_tuple() == Decimal(number).as_tuple()


@pytest.mark.parametrize(
    "typed",
    (
        "+1",
        "00",
        "-00.01",
        ".1",
        "1.",
        "1e0",
        "1E-6",
        "1,20",
        "1,000.0",
        "١٢",
        "१",
        "１２",
        "－1",
        "＋1",
        "＜5",
        "−2",
        "3\u200b",
        "2\ufeff0",
        "1\u20662",
        "1\u00a02",
        "1\t2",
        "1 2",
        "1\n2",
        "<",
        " > ",
        "<<4",
        ">>3",
        "><4",
        ">= 5",
        "<=2",
        "≤2",
        "≥5",
        "-.5",
        "+0",
        "1234567890123",
        "1.0000001",
        "9" * 10000,
    ),
    ids=lambda value: value if len(value) < 50 else "long-input",
)
def test_numbers_outside_the_entry_grammar_are_refused(typed):
    with pytest.raises(ValidationError):
        read_number(typed, decimals=6)


@pytest.mark.parametrize(
    ("low", "high", "number", "qualifier", "expected"),
    [
        ("3", "10", "3", "", ""),
        ("3", "10", "10", "", ""),
        ("3", "10", "2.999999", "", "low"),
        ("3", "10", "10.000001", "", "high"),
        ("3", "10", "3", "<", "low"),
        ("3", "10", "10", ">", "high"),
        ("3", "10", "6", "<", ""),
        ("3", "10", "6", ">", ""),
        (None, "10", "-5", "<", ""),
        (None, "10", "10", ">", "high"),
        (None, "10", "100", "<", ""),
        ("3", None, "3", "<", "low"),
        ("3", None, "100", ">", ""),
        ("3", None, "-50", ">", ""),
    ],
)
def test_one_and_two_sided_flags(low, high, number, qualifier, expected):
    assert (
        flag(
            Decimal(number),
            qualifier,
            low=None if low is None else Decimal(low),
            high=None if high is None else Decimal(high),
        )
        == expected
    )


@pytest.mark.django_db
def test_decimal_from_entry_to_database_history_and_screen(client, tech, sup, specimen, panel):
    glu = panel.components.get(code="GLU")
    update_component(
        actor=sup,
        component_id=glu.pk,
        expected_revision=glu.revision,
        reason="Report six places.",
        decimals=6,
    )
    order = place(tech, specimen, panel)[0]
    typed = "999999999999.000001"
    client.force_login(tech)
    response = client.post(
        reverse("results:enter", args=[order.pk]), post_data(order, {"GLU": typed})
    )
    assert response.status_code == 302
    line = next(line for line in order_results(order) if line.component.code == "GLU")
    for row in (line.result, line.result.revisions.get()):
        assert row.value_decimal == Decimal(typed) and isinstance(row.value_decimal, Decimal)
        assert row.value_text == typed
    assert typed in client.get(reverse("results:order", args=[order.pk])).content.decode()


@pytest.mark.django_db
def test_model_write_refuses_binary_float(tech, order):
    """Exercise both ordinary model save paths, including the commit-time consistency check."""
    component = order.test.components.get(code="GLU")
    at = timezone.now()
    values = dict(
        kind=ResultKind.NUMERIC,
        value_decimal=0.1,
        value_text="0.1",
        unit=component.unit,
        unit_symbol=component.unit.symbol,
        judgement="no_interval",
        collected_on=order.specimen.collection_date,
        changed_at=at,
        changed_by=tech,
    )
    try:
        with transaction.atomic():
            result = Result.objects.create(
                order=order, component=component, entered_at=at, entered_by=tech, **values
            )
            ResultRevision.objects.create(result=result, number=1, **values)
            with connection.cursor() as cursor:
                cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    except ValidationError, TypeError, DatabaseError:
        return
    result.refresh_from_db()
    pytest.fail(f"Float accepted through the ordinary model write, stored {result.value_decimal!r}")


@pytest.mark.django_db
def test_entry_uses_ordered_lines_after_test_changes(tech, sup, order, mmol, grams, posneg):
    component = order.test.components.get(code="ALB")
    update_component(
        actor=sup,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Use new method on future orders.",
        unit=mmol,
        decimals=0,
        is_active=False,
    )
    new_line = add_component(
        actor=sup,
        test_id=order.test_id,
        code="LATER",
        name="Later line",
        kind=ResultKind.TEXT,
    )
    new_value = add_choice_value(
        actor=sup, choice_list_id=posneg.pk, code="ND", label="Indeterminate"
    )
    assert [line.component.code for line in order_results(order)] == [
        "ALB",
        "GLU",
        "RATIO",
        "HW",
        "NOTE",
    ]
    with pytest.raises(ValidationError):
        save_results(
            actor=tech,
            order_id=order.pk,
            expected_revision=order.revision,
            shown=claim_now(order),
            lines={new_line.pk: Line("Unavailable on older order")},
        )
    enter(tech, order, {"ALB": "4.5", "HW": new_value})
    saved = Result.objects.get(component=component, order=order)
    assert (saved.value_decimal, saved.unit_id) == (Decimal("4.5"), grams.pk)
    assert Result.objects.get(order=order, choice=new_value).value_text == "Indeterminate"


@pytest.mark.django_db
def test_wrong_choice_list_and_wrong_service_argument_types(tech, sup, order, grams):
    other = create_choice_list(actor=sup, code="COLOUR", name="Colour")
    foreign = add_choice_value(actor=sup, choice_list_id=other.pk, code="BLUE", label="Blue")
    valid = claim_now(order)
    valid.values[foreign.pk] = foreign.revision
    for bad_choice in (foreign, grams, True, 0.5, str(foreign.pk)):
        with pytest.raises(ValidationError):
            enter(tech, order, {"HW": bad_choice}, shown=valid)
    ids = lines_of(order)
    args = dict(
        actor=tech,
        order_id=order.pk,
        expected_revision=order.revision,
        lines={ids["NOTE"]: Line("Ready.")},
        shown=valid,
    )
    for invalid in (
        {"demo": 1},
        {"demo": "False"},
        {"expected_revision": True},
        {"order_id": grams},
        {"lines": {True: Line("Ready.")}},
        {"lines": {ids["ALB"]: Line(Decimal("0.1"))}},
        {"lines": {ids["NOTE"]: Line(b"abc")}},
        {"lines": {ids["NOTE"]: Line(not_done=1)}},
        {"shown": ShownClaim({grams.pk: True}, {})},
        {"shown": ShownClaim({}, {False: 1})},
    ):
        with pytest.raises(ValidationError):
            save_results(**(args | invalid))
    assert not Result.objects.exists()


@pytest.mark.django_db
def test_text_blankness_length_and_markup_on_result_surfaces(client, tech, order):
    for invalid in ("", "\u00a0\u2007\u202f\u3000", "x" * 2001):
        with pytest.raises(ValidationError):
            enter(tech, order, {"NOTE": invalid})
    typed = "<sample-note>Example & counterexample</sample-note>"
    enter(tech, order, {"NOTE": typed})
    assert Result.objects.get(order=order).value_text == typed
    client.force_login(tech)
    for address in (
        "results:enter",
        "results:complete",
        "results:order",
        "accessions:order-detail",
    ):
        html = client.get(reverse(address, args=[order.pk])).content.decode()
        assert escape(typed) in html and typed not in html, address


@pytest.mark.django_db(transaction=True)
def test_demo_number_uses_the_unit_checked_for_that_number(monkeypatch, make_user):
    """Upgrade a demo with orders, then correct its unit while the new seed reads it."""
    with monkeypatch.context() as predecessor:
        predecessor.setattr(
            seeding, "SEED_APPS", tuple(a for a in seeding.SEED_APPS if a != "results")
        )
        run_seed(predecessor)
    chem = OrderedTest.objects.get(test__code="CHEM")
    glucose = chem.test.components.get(code="GLU")
    unit = glucose.unit
    assert unit.symbol == "mg/dL" and not Result.objects.exists()
    supervisor = make_user("seed-unit-correction", "supervisor")
    original_lines = seed._lines

    def correct():
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '10s'")
                    cursor.execute("SET LOCAL statement_timeout = '20s'")
                update_unit(
                    actor=supervisor,
                    unit_id=unit.pk,
                    expected_revision=unit.revision,
                    reason="Correct the unit on this demonstration.",
                    symbol="mg/L",
                )
        except DatabaseError as exc:
            # A seed already holding the unit may finish in the original unit.
            if getattr(exc.__cause__, "sqlstate", None) != "55P03":
                raise

    def read_then_correct(order, values):
        result = original_lines(order, values)
        if order.pk == chem.pk:
            with ThreadPoolExecutor(max_workers=1) as pool:
                in_thread(pool, correct).result(timeout=45)
        return result

    monkeypatch.setattr(seed, "_lines", read_then_correct)
    run_seed(monkeypatch)
    stored = list(
        Result.objects.filter(order=chem, component=glucose).values_list(
            "value_text", "unit_symbol"
        )
    )
    assert stored in ([], [("104", "mg/dL")]), stored


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["value", "not_done", "comment", "reason"])
def test_service_refuses_text_postgresql_cannot_store(tech, order, field):
    enter(tech, order, {"NOTE": "Original note."}, comment="Original comment.")
    value = "Sample" + chr(0) + "note"
    if field == "value":
        values, extra = {"NOTE": value}, {"reason": "Record finding."}
    elif field == "not_done":
        values, extra = {"NOTE": ("not done", value)}, {"reason": "Insufficient sample."}
    elif field == "comment":
        values, extra = {}, {"comment": value, "reason": "Change wording."}
    else:
        values, extra = {"NOTE": "Changed note."}, {"reason": value}
    with pytest.raises(ValidationError):
        enter(tech, order, values, **extra)
    assert Result.objects.get(order=order).revision == 1
