"""Round-four verification of the round-three rulings on reference intervals: the unit claim on
every redraw of the add page, the service's typed claim, contradictory units_shown, the date
conversion a database refusal gets, and the interval_for contract. Synthetic data only."""

import datetime
from html.parser import HTMLParser

import pytest
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.urls import reverse
from django.utils import timezone

from catalog import intervals, selectors
from catalog.interval_forms import parse_units_shown
from catalog.interval_models import ReferenceInterval
from catalog.models import Component, Unit
from core.models import AuditEvent

from . import test_interval_database_rules as rules
from . import test_round2_interval_forms as forms
from . import test_round3_interval_claim as claim
from .test_interval_review_fixes import units_shown_from

setting = rules.setting
pytestmark = pytest.mark.django_db
URL = "catalog:interval-create"


class ComponentOptions(HTMLParser):
    """The add page's component options as drawn: {value: label}, and the selected value."""

    def __init__(self):
        super().__init__()
        self.inside, self.current, self.options, self.selected = False, None, {}, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "select":
            self.inside = attrs.get("name") == "component"
        if self.inside and tag == "option":
            self.current = attrs.get("value")
            self.options[self.current] = ""
            if "selected" in attrs:
                self.selected = self.current

    def handle_data(self, data):
        if self.inside and self.current is not None:
            self.options[self.current] += data

    def handle_endtag(self, tag):
        if tag == "option":
            self.current = None
        if tag == "select":
            self.inside = False


def drawn(response):
    parser = ComponentOptions()
    parser.feed(response.content.decode())
    return parser


def landing_during_save(monkeypatch, *changes):
    """Make `changes` commit after the post's form is built and before the service's locks."""
    save = intervals.create_interval

    def changed_first(**kwargs):
        for change in changes:
            change()
        return save(**kwargs)

    monkeypatch.setattr(intervals, "create_interval", changed_first)


# R3-01 / R3-06: no redraw claims a wording its page did not show.


def test_a_redraw_claims_only_the_wordings_its_labels_show(client, setting, monkeypatch):
    """The selected unit and another offered unit are corrected while the save waits: the page is
    drawn again with the unit-changed error. Whatever it then claims for the other unit must be
    the wording its option label shows, or numbers typed beside that label save under another."""
    unit = setting["unit"]
    other_unit = Unit.objects.create(code="OTHER", symbol="other/L")
    other = claim.another(setting, other_unit)
    posted, _ = claim.rendered_data(client, setting, setting["wbc"])
    with monkeypatch.context() as patch:
        landing_during_save(
            patch,
            lambda: claim.correct(setting, unit, "corrected/L"),
            lambda: claim.correct(setting, other_unit, "recorrected/L"),
        )
        refused = client.post(reverse(URL), posted)
    forms.assert_refused(refused, posted)
    other_unit.refresh_from_db()
    page = drawn(refused)
    label = page.options[f"{other.pk}:{other_unit.pk}"]
    shown = parse_units_shown(units_shown_from(refused))
    # The person now chooses the other component, with limits typed beside its label.
    resubmitted = client.post(
        reverse(URL),
        posted
        | {"component": f"{other.pk}:{other_unit.pk}", "units_shown": units_shown_from(refused)},
    )
    saved = list(ReferenceInterval.objects.values_list("component__code", "unit__symbol"))
    label_is_current = "recorrected/L" in label
    claims_current = shown.get(other_unit.pk) == other_unit.revision
    assert label_is_current == claims_current, (label, shown, resubmitted.status_code, saved)


def test_a_redraw_after_a_replacement_during_save_can_be_resubmitted(client, setting, monkeypatch):
    """R3-06 for a unit replaced (not corrected) while the save waits: the error says the unit is
    now alternate/L; choosing the component again on the redrawn page and saving must save."""
    component = setting["wbc"]
    alternate = Unit.objects.create(code="ALT", symbol="alternate/L")
    posted, _ = claim.rendered_data(client, setting, component)

    def replace():
        forms.change(setting, Component.objects.get(pk=component.pk), unit=alternate)

    with monkeypatch.context() as patch:
        landing_during_save(patch, replace)
        refused = client.post(reverse(URL), posted)
    forms.assert_refused(refused, posted)
    assert "alternate/L" in str(refused.context["form"].errors["component"])
    page = drawn(refused)
    (choice,) = [value for value in page.options if value.startswith(f"{component.pk}:")]
    resubmitted = client.post(
        reverse(URL), posted | {"component": choice, "units_shown": units_shown_from(refused)}
    )
    assert resubmitted.status_code == 302, (
        page.options,
        units_shown_from(refused),
        resubmitted.context["form"].errors.as_data() if resubmitted.context else None,
    )
    assert ReferenceInterval.objects.get().unit == alternate


@pytest.mark.parametrize(
    "invalid",
    [
        {"species": ""},
        {"low": "abc"},
        {"low": "", "high": ""},
        {"valid_from": ""},
        {"age_from": "3"},
        {"source": "", "species": "", "low": "", "high": "", "valid_from": ""},
    ],
    ids=["species", "low", "no-limits", "valid-from", "age-without-unit", "all-else"],
)
def test_every_post_compares_the_claim_whatever_else_fails(client, setting, invalid):
    unit = setting["unit"]
    posted, _ = claim.rendered_data(client, setting, setting["wbc"])
    corrected = claim.correct(setting, unit, "corrected/L")
    response = client.post(reverse(URL), posted | invalid)
    assert response.status_code == 200
    form = response.context["form"]
    assert form.has_error("component", code=intervals.UNIT_CHANGED_CODE), form.errors.as_data()
    assert "corrected/L" in str(form.errors["component"])
    assert parse_units_shown(units_shown_from(response)) == {unit.pk: corrected.revision}
    for field, value in (posted | invalid).items():
        if field not in ("units_shown", "component"):
            assert str(form[field].value() or "") == str(value), field
    assert not ReferenceInterval.objects.exists()


def _equal_match(setting):
    rules.interval(setting, low="0.50", high="2.50")


def _not_offered(setting):
    from animals.models import Species, TaxonomicGroup

    horse = Species.objects.create(code="HORSE", common_name="Horse", group=TaxonomicGroup.EQUINE)
    return {"species": horse.pk}


@pytest.mark.parametrize("cause", ["equal-match", "species-not-offered", "deadlock", "source"])
def test_any_other_redraw_keeps_the_posted_claim_byte_for_byte(client, setting, monkeypatch, cause):
    posted, _ = claim.rendered_data(client, setting, setting["wbc"])
    posted["units_shown"] = posted["units_shown"] + " 999999:4  "
    if cause == "equal-match":
        _equal_match(setting)
    elif cause == "species-not-offered":
        posted |= _not_offered(setting)
    elif cause == "deadlock":

        class Cause(Exception):
            sqlstate = "40P01"

        def fail(**kwargs):
            raise DatabaseError("simulated") from Cause()

        monkeypatch.setattr(intervals, "create_interval", fail)
    else:
        posted["source"] = ""
    response = client.post(reverse(URL), posted)
    assert response.status_code == 200
    form = response.context["form"]
    assert form.errors and not form.has_error("component", code=intervals.UNIT_CHANGED_CODE)
    assert units_shown_from(response) == posted["units_shown"]
    assert ReferenceInterval.objects.count() == int(cause == "equal-match")


def test_the_round3_redraw_after_correction_during_save_saves_on_resubmission(
    client, setting, monkeypatch
):
    """R3-06 as a browser would resubmit: the selected option and units_shown as drawn."""
    component, unit = setting["wbc"], setting["unit"]
    posted, _ = claim.rendered_data(client, setting, component)
    with monkeypatch.context() as patch:
        landing_during_save(patch, lambda: claim.correct(setting, unit, "corrected/L"))
        refused = client.post(reverse(URL), posted)
    forms.assert_refused(refused, posted)
    page = drawn(refused)
    resubmitted = client.post(
        reverse(URL),
        posted | {"component": page.selected, "units_shown": units_shown_from(refused)},
    )
    assert resubmitted.status_code == 302
    unit.refresh_from_db()
    saved = ReferenceInterval.objects.get()
    assert (saved.unit_id, saved.unit.symbol, str(saved.low)) == (unit.pk, "corrected/L", "0.50")


# R3-03: the service on its own accepts only a typed, complete claim.


@pytest.mark.parametrize(
    "make",
    [
        lambda unit: unit.pk,
        lambda unit: None,
        lambda unit: intervals.UnitShown(unit.pk),
        lambda unit: intervals.UnitShown(None, unit.revision),
        lambda unit: f"{unit.pk}:{unit.revision}",
        lambda unit: (unit.pk, unit.revision),
        lambda unit: {"unit_id": unit.pk, "revision": unit.revision},
        lambda unit: unit,
    ],
    ids=[
        "bare-id",
        "none",
        "no-revision",
        "revision-without-unit",
        "text",
        "tuple",
        "dict",
        "unit",
    ],
)
@pytest.mark.parametrize("corrected", [False, True])
def test_the_service_refuses_each_untyped_claim_with_a_type_error(setting, make, corrected):
    unit = setting["unit"]
    if corrected:
        unit = claim.correct(setting, unit, "corrected/L")
    with pytest.raises(TypeError):
        intervals.create_interval(
            actor=setting["keeper"],
            component=setting["wbc"],
            species=setting["dog"],
            source="Synthetic",
            valid_from=rules.DAY,
            low="0.50",
            unit_shown=make(unit),
        )
    assert not ReferenceInterval.objects.exists()
    assert not AuditEvent.objects.filter(action="referenceinterval.created").exists()


@pytest.mark.parametrize("claim_of", ["none", "bare-none-id"])
def test_a_unitless_component_takes_only_no_unit_as_its_claim(setting, claim_of):
    component = forms.change(setting, setting["wbc"], unit=None)
    with pytest.raises(TypeError):
        intervals.create_interval(
            actor=setting["keeper"],
            component=component,
            species=setting["dog"],
            source="Synthetic",
            valid_from=rules.DAY,
            low="0.50",
            unit_shown=None if claim_of == "none" else intervals.UnitShown(None, 1),
        )
    saved = intervals.create_interval(
        actor=setting["keeper"],
        component=component,
        species=setting["dog"],
        source="Synthetic",
        valid_from=rules.DAY,
        low="0.50",
        unit_shown=intervals.NO_UNIT,
    )
    assert saved.unit is None


# R3-04: one unit given two revisions is no claim, at the parser and on the page.


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("5:1 5:2 5:1", {}),
        ("05:1 5:2", {}),
        ("5:01 5:1", {5: 1}),
        ("5:2 6:1 5:1 6:1", {6: 1}),
        ("5:1\t5:2", {}),
    ],
)
def test_the_parser_drops_a_contradicted_unit(value, shown):
    assert parse_units_shown(value) == shown


@pytest.mark.parametrize("order", ["stale-first", "current-first"])
def test_a_page_post_with_two_revisions_of_the_unit_is_refused_and_redrawn(client, setting, order):
    posted, _ = claim.rendered_data(client, setting, setting["wbc"])
    unit = claim.correct(setting, setting["unit"], "corrected/L")
    stale, current = posted["units_shown"], f"{unit.pk}:{unit.revision}"
    posted["units_shown"] = f"{stale} {current}" if order == "stale-first" else f"{current} {stale}"
    response = client.post(reverse(URL), posted)
    forms.assert_refused(response, posted)
    form = response.context["form"]
    assert form.has_error("component", code=intervals.UNIT_CHANGED_CODE)
    assert units_shown_from(response) == current


# The R3-13 consequence: the service still turns the database's first-end refusal into a field
# error (the branch the earlier two-days-apart oracle reached).


def test_the_service_turns_the_databases_first_end_refusal_into_a_field_error(setting, monkeypatch):
    """The application's clock two days behind the database's UTC date (clock skew): the service
    allows the laboratory's today as an end, the database (rule: not before its yesterday)
    refuses, and the person gets END_TOO_EARLY on the end field, nothing saved."""
    kept = rules.interval(setting)
    lab_today = rules.db_today() - datetime.timedelta(days=2)
    monkeypatch.setattr(intervals, "today", lambda: lab_today)
    with pytest.raises(ValidationError) as refused:
        intervals.update_interval(
            actor=setting["keeper"],
            interval_id=kept.pk,
            expected_revision=1,
            reason="Synthetic end",
            valid_to=lab_today,
        )
    assert refused.value.message_dict == {"valid_to": [intervals.END_TOO_EARLY]}
    kept.refresh_from_db()
    assert (kept.valid_to, kept.revision) == (None, 1)
    assert not AuditEvent.objects.filter(action="referenceinterval.updated").exists()


# interval_for, the contract for result entry.


def test_interval_for_docstring_states_the_contract():
    doc = " ".join(selectors.interval_for.__doc__.split())
    for phrase in (
        "Returns the one most specific interval in use on `on`",
        "Returns None, never raises, when nothing matches",
        "a string or None is a TypeError",
        "`unit`",
        "`low` and `high`",
    ):
        assert phrase in doc, phrase


@pytest.fixture
def one_interval(setting):
    from animals.models import Breed

    beagle = Breed.objects.create(species=setting["dog"], name="Beagle")
    rules.interval(
        setting,
        sex="female",
        age_from="1",
        age_from_unit="years",
        age_under="8",
        age_under_unit="years",
        breed=beagle,
        valid_to=rules.DAY + datetime.timedelta(days=100),
    )
    return {"beagle": beagle}


MATCH = {"sex": "female", "age_days": 1000}


@pytest.mark.parametrize(
    "miss",
    [
        {"species": "cat"},
        {"component": "film"},
        {"component": 999999},
        {"species": 999999},
        {"on": rules.DAY - datetime.timedelta(days=1)},
        {"on": rules.DAY + datetime.timedelta(days=100)},
        {"sex": "male"},
        {"sex": None},
        {"sex": "unknown"},
        {"age_days": None},
        {"age_days": 10},
        {"age_days": 4000},
        {"breed": None},
        {"breed": 999999},
    ],
    ids=lambda miss: "-".join(f"{key}={value}" for key, value in miss.items()),
)
def test_interval_for_returns_none_and_never_raises_when_nothing_matches(
    setting, one_interval, miss
):
    arguments = {
        "component": setting["wbc"],
        "species": setting["dog"],
        "breed": one_interval["beagle"],
        "on": rules.DAY + datetime.timedelta(days=10),
        **MATCH,
    }
    assert selectors.interval_for(**arguments) is not None
    for key, value in miss.items():
        arguments[key] = setting.get(value, value) if isinstance(value, str) else value
    assert selectors.interval_for(**arguments) is None


@pytest.mark.parametrize(
    "on",
    [
        "2026-01-11",
        None,
        20260111,
        datetime.datetime(2026, 1, 11, 12, tzinfo=datetime.UTC),
        datetime.datetime(2026, 1, 11, 12),
    ],
    ids=["text", "none", "int", "aware-datetime", "naive-datetime"],
)
@pytest.mark.parametrize("with_candidates", [True, False])
def test_interval_for_raises_type_error_when_on_is_not_a_date(
    setting, one_interval, on, with_candidates
):
    # Without candidates: a component with no interval at all.
    component = setting["wbc"] if with_candidates else setting["film"]
    with pytest.raises(TypeError):
        selectors.interval_for(
            component,
            species=setting["dog"],
            breed=one_interval["beagle"],
            on=on,
            **MATCH,
        )


def test_interval_for_reads_no_clock(setting, one_interval, monkeypatch):
    """The answer depends on `on` alone, not on the application's clock."""
    arguments = {
        "species": setting["dog"],
        "breed": one_interval["beagle"],
        "on": rules.DAY + datetime.timedelta(days=10),
        **MATCH,
    }
    found = selectors.interval_for(setting["wbc"], **arguments)
    later = timezone.now() + datetime.timedelta(days=4000)
    monkeypatch.setattr(timezone, "now", lambda: later)
    assert selectors.interval_for(setting["wbc"], **arguments) == found


# Question (not a finding): the type check runs after the component checks, so a call that is
# wrong twice gets the component's refusal, not the TypeError. Nothing is saved either way.


@pytest.mark.parametrize("component", ["none", "text"])
def test_question_an_untyped_claim_is_a_type_error_before_other_refusals(setting, component):
    with pytest.raises(TypeError):
        intervals.create_interval(
            actor=setting["keeper"],
            component=None if component == "none" else setting["film"],
            species=setting["dog"],
            source="Synthetic",
            valid_from=rules.DAY,
            low="0.50",
            unit_shown=setting["unit"].pk,
        )
