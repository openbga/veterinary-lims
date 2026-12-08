"""Round-three acceptance tests for a unit claim drawn by the add page."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from catalog import intervals
from catalog.interval_forms import IntervalForm, parse_units_shown
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import add_component
from catalog.models import ResultKind, Unit
from catalog.services import update_unit
from core.models import AuditEvent

from . import test_interval_database_rules as rules
from . import test_round2_interval_forms as forms

setting = rules.setting
pytestmark = pytest.mark.django_db


def correct(setting, unit, symbol):
    return update_unit(
        actor=setting["keeper"],
        unit_id=unit.pk,
        expected_revision=unit.revision,
        reason="Synthetic wording correction",
        symbol=symbol,
    )


def rendered_data(client, setting, component):
    posted = forms.open_form(client, setting, component)
    form = IntervalForm(posted)
    assert form.is_valid(), form.errors
    return posted, form.cleaned_data


def another(setting, unit):
    return add_component(
        actor=setting["keeper"],
        test_id=setting["wbc"].test_id,
        code="SECOND",
        name="Second numeric result",
        kind=ResultKind.NUMERIC,
        decimals=2,
        unit=unit,
    )


@pytest.mark.parametrize("path", ["post", "service"])
@pytest.mark.parametrize(
    "case",
    [
        "unchanged",
        "replaced",
        "removed",
        "added",
        "corrected",
        "corrected-back",
        "restored-assignment",
        "retired",
        "other-same-unit",
        "other-unitless",
    ],
)
def test_claim_drawn_for_this_component(client, setting, path, case):
    component, unit = setting["wbc"], setting["unit"]
    if case in ("added", "other-unitless"):
        component = forms.change(setting, component, unit=None)
    posted, cleaned = rendered_data(client, setting, component)
    if case in ("replaced", "restored-assignment", "added"):
        alternate = Unit.objects.create(code="ALT", symbol="alternate/L")
        component = forms.change(setting, component, unit=alternate)
        if case == "restored-assignment":
            component = forms.change(setting, component, unit=unit)
    elif case == "removed":
        component = forms.change(setting, component, unit=None)
    elif case in ("corrected", "corrected-back"):
        revised = correct(setting, unit, "corrected/L")
        if case == "corrected-back":
            correct(setting, revised, unit.symbol)
    elif case == "retired":
        forms.change(setting, component, is_active=False)
    elif case.startswith("other-"):
        # This component did not exist when the claim was drawn. Keep that exact units_shown.
        component = another(setting, component.unit)
        posted["component"] = f"{component.pk}:{component.unit_id or ''}"
    # Ruled (R3-02): the claim is about the unit wording shown beside the limits; the post names
    # the component, and a claim of the same unit and revision (or no unit) is true for either.
    allowed = case in ("unchanged", "restored-assignment", "other-same-unit", "other-unitless")
    if path == "post":
        response = client.post(reverse("catalog:interval-create"), posted)
        if allowed:
            assert response.status_code == 302
        else:
            forms.assert_refused(response, posted)
    else:
        cleaned["component"] = component
        if allowed:
            intervals.create_interval(actor=setting["keeper"], **cleaned)
        else:
            with pytest.raises(ValidationError):
                intervals.create_interval(actor=setting["keeper"], **cleaned)
    assert ReferenceInterval.objects.count() == int(allowed)
    assert AuditEvent.objects.filter(action="referenceinterval.created").count() == int(allowed)


@pytest.mark.parametrize("unitless", [True, False])
@pytest.mark.parametrize("value", [None, "invalid"])
def test_missing_or_unreadable_units_shown(client, setting, unitless, value):
    component = setting["wbc"]
    if unitless:
        another(setting, component.unit)
        component = forms.change(setting, component, unit=None)
    posted, _ = rendered_data(client, setting, component)
    if value is None:
        del posted["units_shown"]
    else:
        posted["units_shown"] = value
    if unitless:
        # Ruled (R3-05): a unitless choice is its own claim ("no unit" in the option value). Given
        # a unit meanwhile, the comparison refuses it; without that unit it saves, with no
        # units_shown needed.
        assignment = Unit.objects.create(code="ASSIGNED", symbol="assigned/L")
        component = forms.change(setting, component, unit=assignment)
        refused = client.post(reverse("catalog:interval-create"), posted)
        assert refused.status_code == 200
        assert "assigned/L" in str(refused.context["form"].errors["component"])
        assert not ReferenceInterval.objects.exists()
        forms.change(setting, component, unit=None)
        response = client.post(reverse("catalog:interval-create"), posted)
        assert response.status_code == 302
        assert ReferenceInterval.objects.get().unit is None
        return
    response = client.post(reverse("catalog:interval-create"), posted)
    forms.assert_refused(response, posted)


@pytest.mark.parametrize("representation", ["id", "claim-without-revision"])
def test_incomplete_service_claim_cannot_accept_corrected_wording(client, setting, representation):
    posted, cleaned = rendered_data(client, setting, setting["wbc"])
    unit = setting["unit"]
    cleaned["unit_shown"] = unit.pk if representation == "id" else intervals.UnitShown(unit.pk)
    correct(setting, unit, "corrected/L")
    with pytest.raises((TypeError, ValidationError)):
        intervals.create_interval(actor=setting["keeper"], **cleaned)
    assert not ReferenceInterval.objects.exists()
    assert not AuditEvent.objects.filter(action="referenceinterval.created").exists()


def test_a_conflicting_duplicate_revision_is_not_a_unit_claim(client, setting):
    posted, _ = rendered_data(client, setting, setting["wbc"])
    unit = correct(setting, setting["unit"], "corrected/L")
    posted["units_shown"] += f" {unit.pk}:{unit.revision}"
    response = client.post(reverse("catalog:interval-create"), posted)
    forms.assert_refused(response, posted)


def test_redraw_after_correction_during_save_can_be_resubmitted(client, setting, monkeypatch):
    component, unit = setting["wbc"], setting["unit"]
    posted, _ = rendered_data(client, setting, component)
    url = reverse("catalog:interval-create")
    save = intervals.create_interval

    def correct_before_locked_read(**kwargs):
        correct(setting, unit, "corrected/L")
        return save(**kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(intervals, "create_interval", correct_before_locked_read)
        refused = client.post(url, posted)
    forms.assert_refused(refused, posted)
    form = refused.context["form"]
    assert "corrected/L" in str(form.errors["component"])
    posted["units_shown"] = form["units_shown"].value()
    resubmitted = client.post(url, posted)
    assert resubmitted.status_code == 302, (
        parse_units_shown(posted["units_shown"]),
        resubmitted.context["form"].errors,
    )


def test_the_adopted_tests_reserve_the_explicit_opt_out_for_factories():
    # Ruled (R3-12): a test may say explicitly that it makes no claim; the static check is about
    # application modules. The scan below is the reviewer's, over the catalog app's own modules.
    import ast
    from pathlib import Path

    direct_uses = []

    class DirectCalls(ast.NodeVisitor):
        def visit_FunctionDef(self, node):
            # A nested factory is a separate caller.
            pass

        def visit_Call(self, node):
            for keyword in node.keywords:
                if (
                    keyword.arg == "unit_shown"
                    and ast.unparse(keyword.value).split(".")[-1] == "UNCLAIMED"
                ):
                    direct_uses.append(f"{path.name}:{node.lineno}")
            self.generic_visit(node)

    for path in sorted(Path(__file__).parent.parent.glob("*.py")):
        for function in ast.parse(path.read_text()).body:
            if isinstance(function, ast.FunctionDef):
                for statement in function.body:
                    DirectCalls().visit(statement)
    assert direct_uses == [], direct_uses


@pytest.mark.parametrize("invalid_field", ["source", "valid_to"])
def test_other_form_error_cannot_silently_replace_the_claim_of_a_corrected_unit(
    client, setting, invalid_field
):
    component, unit = setting["wbc"], setting["unit"]
    posted, _ = rendered_data(client, setting, component)
    correct(setting, unit, "corrected/L")
    url = reverse("catalog:interval-create")
    invalid = "" if invalid_field == "source" else posted["valid_from"]
    first = client.post(url, posted | {invalid_field: invalid})
    assert first.status_code == 200
    form = first.context["form"]
    assert invalid_field in form.errors
    assert form["low"].value() == "0.50"
    assert not ReferenceInterval.objects.exists()
    # Correct only the unrelated error using the claim returned by the page.
    retry = client.post(url, posted | {"units_shown": form["units_shown"].value()})
    saved = list(ReferenceInterval.objects.values_list("low", "unit__symbol"))
    assert "component" in form.errors or retry.status_code == 200, (form.errors.as_data(), saved)
    if "component" in form.errors:
        assert "corrected/L" in str(form.errors["component"])
