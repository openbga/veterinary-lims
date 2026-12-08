"""Round-two checks at the form and selector boundaries of the review rulings."""

from html.parser import HTMLParser

import pytest
from django.urls import reverse

from animals.models import Breed
from catalog import intervals
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import add_component, update_component
from catalog.models import ResultKind, Unit
from catalog.services import update_unit
from core.models import AuditEvent

from . import test_interval_database_rules as db_rules
from .test_interval_review_fixes import units_shown_from

setting = db_rules.setting
pytestmark = pytest.mark.django_db


class ComponentOptions(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_component = False
        self.selected = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "select":
            self.in_component = attrs.get("name") == "component"
        if self.in_component and tag == "option" and "selected" in attrs:
            self.selected = attrs["value"]

    def handle_endtag(self, tag):
        if tag == "select":
            self.in_component = False


def open_form(client, setting, component):
    client.force_login(setting["keeper"])
    response = client.get(reverse("catalog:interval-create"), {"component": component.pk})
    parser = ComponentOptions()
    parser.feed(response.content.decode())
    assert parser.selected == f"{component.pk}:{component.unit_id or ''}"
    return {
        "component": parser.selected,
        # Round 3: the post carries units_shown as the page draws it (no session fallback).
        "units_shown": units_shown_from(response),
        "source": "Synthetic calibration",
        "low": "0.50",
        "high": "2.50",
        "valid_from": "2026-01-01",
        "species": setting["dog"].pk,
    }


def change(setting, component, **updates):
    return update_component(
        actor=setting["keeper"],
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Synthetic change",
        **updates,
    )


def assert_refused(response, posted):
    assert response.status_code == 200
    form = response.context["form"]
    assert "component" in form.errors
    for field in ("low", "high", "source"):
        assert form[field].value() == posted[field]
    assert not ReferenceInterval.objects.exists()
    assert not AuditEvent.objects.filter(action="referenceinterval.created").exists()


@pytest.mark.parametrize(
    "case,accept",
    [
        ("same", True),
        ("different", False),
        ("removed", False),
        ("added", False),
        ("still-none", True),
        ("restored", True),
        ("retired", False),
        ("other-component", False),
    ],
)
def test_component_claim_on_the_rendered_form(client, setting, case, accept):
    component, original = setting["wbc"], setting["unit"]
    other = Unit.objects.create(code="ALTERNATE", symbol="mol/L")
    if case in {"added", "still-none"}:
        component = change(setting, component, unit=None)
    posted = open_form(client, setting, component)
    if case in {"different", "restored", "added"}:
        component = change(setting, component, unit=other)
    if case == "restored":
        component = change(setting, component, unit=original)
    if case == "removed":
        component = change(setting, component, unit=None)
    if case == "retired":
        component = change(setting, component, is_active=False)
    if case == "other-component":
        second = add_component(
            actor=setting["keeper"],
            test_id=component.test_id,
            code="SECOND",
            name="Second synthetic component",
            kind=ResultKind.NUMERIC,
            decimals=2,
            unit=other,
        )
        posted["component"] = f"{second.pk}:{original.pk}"
    response = client.post(reverse("catalog:interval-create"), posted)
    if accept:
        assert response.status_code == 302
        kept = ReferenceInterval.objects.get()
        assert (kept.component_id, kept.unit_id, str(kept.low)) == (
            component.pk,
            component.unit_id,
            "0.50",
        )
    else:
        assert_refused(response, posted)


def test_id_only_submission_cannot_relabel_previously_entered_limits(client, setting):
    component = setting["wbc"]
    shown = Unit.objects.create(code="MMOL", symbol="mmol/L")
    component = change(setting, component, unit=shown)
    posted = open_form(client, setting, component)
    # The id-only representation accepted by this very endpoint and emitted by the earlier form.
    posted["component"] = str(component.pk)
    other = Unit.objects.create(code="OTHER", symbol="mol/L")
    change(setting, component, unit=other)
    response = client.post(reverse("catalog:interval-create"), posted)
    saved = list(ReferenceInterval.objects.values_list("low", "high", "unit__symbol"))
    assert not saved, saved
    assert_refused(response, posted)


def test_changed_unit_symbol_and_ucum_code_require_review_on_open_form(client, setting):
    component = setting["wbc"]
    unit = Unit.objects.create(code="CONC", symbol="mmol/L", ucum_code="mmol/L")
    component = change(setting, component, unit=unit)
    posted = open_form(client, setting, component)
    update_unit(
        actor=setting["keeper"],
        unit_id=unit.pk,
        expected_revision=unit.revision,
        reason="Correct unit of measurement",
        symbol="mol/L",
        ucum_code="mol/L",
    )
    response = client.post(reverse("catalog:interval-create"), posted)
    saved = list(ReferenceInterval.objects.values_list("low", "high", "unit__symbol"))
    assert not saved, saved
    assert_refused(response, posted)


@pytest.mark.parametrize("revision", ["١", "1.0", "+1"])
def test_non_ascii_or_non_digit_edit_revision_cannot_commit(client, setting, revision):
    # Ruled (R2-07): a revision written 1.0, +1 or in other digits is still revision 1; the edit
    # is saved, and the stale check still holds (a different number is refused).
    row = db_rules.interval(setting)
    assert row.revision == 1
    client.force_login(setting["keeper"])
    response = client.post(
        reverse("catalog:interval-edit", args=[row.pk]),
        {
            "source": "Changed study",
            "reason": "Synthetic correction",
            "expected_revision": revision,
        },
    )
    row.refresh_from_db()
    assert (response.status_code, row.revision) == (302, 2)
    stale = client.post(
        reverse("catalog:interval-edit", args=[row.pk]),
        {"source": "Again", "reason": "Synthetic correction", "expected_revision": revision},
    )
    row.refresh_from_db()
    assert (stale.status_code, row.revision, row.source) == (200, 2, "Changed study")


def test_all_retired_records_are_identified_in_a_historical_preview(client, setting):
    component, species = setting["wbc"], setting["dog"]
    breed = Breed.objects.create(species=species, name="Example hound")
    row = db_rules.interval(setting, breed=breed)
    for record in (component, component.test, species, breed):
        type(record).objects.filter(pk=record.pk).update(is_active=False)
    client.force_login(setting["keeper"])
    response = client.get(
        reverse("catalog:interval-preview"),
        {
            "test": component.test_id,
            "species": species.pk,
            "breed": breed.pk,
            "on": row.valid_from,
        },
    )
    assert response.status_code == 200
    (winner,) = response.context["rows"]
    assert (
        winner["applies"]
        == intervals.interval_for(component, species=species, breed=breed, on=row.valid_from)
        == row
    )
    assert "(retired)" in winner["label"]
    page = response.content.decode()
    for record in (component.test, species, breed):
        assert (
            f"{record} (retired)" in page or f"{getattr(record, 'name', record)} (retired)" in page
        )


def test_integer_parser_handles_ids_outside_the_interpreter_conversion_range():
    import sys

    from catalog.interval_forms import whole_number

    max_digits = sys.get_int_max_str_digits()
    if max_digits == 0:
        pytest.skip("The interpreter has no decimal integer conversion limit")
    assert whole_number("9" * (max_digits + 1)) is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("direction", ["replace", "remove", "assign"])
def test_unit_claim_is_rechecked_after_waiting_for_a_unit_change(setting, make_user, direction):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue

    from django.core.exceptions import ValidationError
    from django.db import connection, transaction

    from .test_unapply_race import in_thread, waiting_on_a_lock

    component = setting["wbc"]
    if direction == "assign":
        component = change(setting, component, unit=None)
    # Round 3 (R3-03): a claim is complete, the unit with the revision of its wording, or no unit.
    shown = (
        intervals.UnitShown(component.unit_id, component.unit.revision)
        if component.unit_id
        else intervals.NO_UNIT
    )
    actor = make_user("second-interval-keeper", "supervisor")
    alternate = Unit.objects.create(code="OTHER", symbol="mol/L")
    pids = Queue()

    def save():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            pids.put(cursor.fetchone()[0])
        return intervals.create_interval(
            actor=actor,
            component=component,
            unit_shown=shown,
            species=setting["dog"],
            valid_from=db_rules.DAY,
            low="0.50",
            source="Synthetic study",
        )

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            change(setting, component, unit=None if direction == "remove" else alternate)
            saved = in_thread(pool, save)
            assert waiting_on_a_lock(pids.get(timeout=10))
        failure = saved.exception(timeout=10)
    assert not ReferenceInterval.objects.exists()
    assert not AuditEvent.objects.filter(action="referenceinterval.created").exists()
    assert isinstance(failure, ValidationError), repr(failure)
    expected = "no unit" if direction == "remove" else alternate.symbol
    assert f"unit is now {expected}" in failure.message_dict["component"][0]


@pytest.mark.parametrize("column", ["low", "high", "age_from_days", "age_under_days"])
@pytest.mark.parametrize("number", ["Infinity", "-Infinity", "NaN"])
def test_raw_numeric_bounds_must_all_be_finite(setting, column, number):
    from django.db import DataError, IntegrityError

    columns = {"low": None, "high": None, column: number}
    if column.startswith("age_"):
        columns[column.replace("days", "unit")] = "days"
        columns["low"] = "1"
    with pytest.raises((IntegrityError, DataError)):
        db_rules.raw_insert(setting, **columns)
