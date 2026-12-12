"""Calculation settings are the supervisor's and belong to one test revision."""

from copy import deepcopy

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.urls import reverse

from catalog.lab_tests import add_component, create_test, update_component
from catalog.models import Component, TestRevision
from catalog.revisions import revision_components
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def number(keeper, test, code, **settings):
    return add_component(
        actor=keeper,
        test_id=test.pk,
        code=code,
        name=f"Example {code}",
        kind="numeric",
        decimals=2,
        **settings,
    )


def change(keeper, component, **settings):
    return update_component(
        actor=keeper,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Check the invented calculation.",
        **settings,
    )


@pytest.fixture
def pair(keeper, antibody_test, mmol):
    first = antibody_test.components.get(code="TITRE-IDX")
    second = number(keeper, antibody_test, "READING", unit=mmol)
    antibody_test.refresh_from_db()
    return dict(
        operation="difference", first_input=first, second_input=second, rounding="half_even"
    )


def test_settings_are_frozen_and_changes_are_attributed(keeper, antibody_test, pair, mmol, client):
    old = antibody_test.current_revision
    assert all(line.calculation is None for line in revision_components(old))
    result = number(keeper, antibody_test, "DIFF", unit=mmol, **pair)
    frozen = result.revision_made
    expected = {
        "first": pair["first_input"].pk,
        "second": pair["second_input"].pk,
        "operation": "difference",
        "rounding": "half_even",
    }
    assert result.calculation == expected
    assert frozen.content["components"][:-1] == old.content["components"]
    changed = change(keeper, result, operation="sum", rounding="half_up", decimals=3)
    assert changed.revision_made.number == frozen.number + 1
    frozen.refresh_from_db()
    assert revision_components(frozen)[-1].calculation == expected
    event = AuditEvent.objects.get(action="component.updated", object_id=str(result.pk))
    assert (event.actor, event.reason) == (keeper, "Check the invented calculation.")
    assert (event.before["calculation"], event.after["calculation"]) == (
        expected,
        changed.calculation,
    )
    with pytest.raises(ValidationError, match="component changed"):
        change(keeper, result, operation="product")
    client.force_login(keeper)
    previous = client.get(reverse("catalog:test-revision", args=[antibody_test.pk, frozen.number]))
    assert "TITRE-IDX − READING · Half to even" in previous.content.decode()
    current = client.get(reverse("catalog:test-detail", args=[antibody_test.pk])).content.decode()
    assert "TITRE-IDX + READING · Half away from zero" in current
    assert "TITRE-IDX − READING · Half to even" in current
    manual = change(keeper, changed, operation="", first_input=None, second_input=None, rounding="")
    assert "calculation" not in manual.revision_made.content["components"][-1]


def test_reject_bad_references_partial_settings_and_incompatible_units(
    keeper, antibody_test, pair, mmol, serum, serology
):
    other = create_test(
        actor=keeper, code="OTHER", name="Other test", section=serology, specimen_types=[serum]
    )
    foreign = number(keeper, other, "READING", unit=mmol)
    retired = change(keeper, number(keeper, antibody_test, "RETIRED", unit=mmol), is_active=False)
    note = antibody_test.components.get(code="NOTE")
    count = TestRevision.objects.count()
    for field, value in (
        ("first_input", None),
        ("first_input", foreign),
        ("first_input", mmol),
        ("first_input", True),
        ("second_input", note),
        ("second_input", retired),
        ("second_input", 0),
        ("operation", "sqrt"),
        ("rounding", ""),
        ("rounding", "unknown"),
    ):
        with pytest.raises(ValidationError) as err:
            number(keeper, antibody_test, "BAD", unit=mmol, **(pair | {field: value}))
        assert field in err.value.message_dict
    with pytest.raises(ValidationError, match="same unit"):
        number(keeper, antibody_test, "BAD", **pair)
    with pytest.raises(ValidationError, match="Only a numeric"):
        add_component(
            actor=keeper, test_id=antibody_test.pk, code="BAD", name="Bad", kind="text", **pair
        )
    assert TestRevision.objects.count() == count
    assert not Component.objects.filter(code="BAD").exists()


def test_graph_rechecks_dependants_and_reactivation(keeper, antibody_test, pair, mmol):
    output = number(keeper, antibody_test, "D", unit=mmol, **pair)
    end = number(keeper, antibody_test, "E", unit=mmol, **(pair | {"first_input": output}))
    source = pair["first_input"]
    with pytest.raises(ValidationError, match="cannot use its own"):
        change(keeper, source, **(pair | {"first_input": end}))
    with pytest.raises(ValidationError, match="cannot use its own"):
        change(keeper, output, first_input=output)
    with pytest.raises(ValidationError, match="uses this component"):
        change(keeper, output, is_active=False)
    with pytest.raises(ValidationError, match="same unit"):
        change(keeper, source, unit=None)
    inactive = change(keeper, end, is_active=False)
    change(keeper, output, is_active=False)
    with pytest.raises(ValidationError, match="active numeric"):
        change(keeper, inactive, is_active=True)
    assert inactive.calculation == end.calculation


def test_component_form_rechecks_stale_inputs_and_authorization(
    keeper, make_user, clinic, client, antibody_test, pair, mmol
):
    url = reverse("catalog:component-create", args=[antibody_test.pk])
    form = {
        "code": "RATIO",
        "name": "Example ratio",
        "kind": "numeric",
        "order": "1",
        "operation": "ratio",
        "first_input": pair["first_input"].pk,
        "second_input": pair["second_input"].pk,
        "rounding": "half_even",
        "decimals": "1",
        "expected_test_revision": antibody_test.current_revision_id,
    }
    for actor in (make_user("reader", "technologist"), make_user("portal", client=clinic)):
        with pytest.raises(PermissionDenied):
            number(actor, antibody_test, "BAD", unit=mmol, **pair)
        client.force_login(actor)
        assert client.get(url).status_code == 403
        assert client.post(url, form).status_code == 403
    client.force_login(keeper)
    invalid = client.post(url, form | {"rounding": ""}).context["form"]
    assert "rounding" in invalid.errors
    assert invalid["first_input"].value() == str(pair["first_input"].pk)
    change(keeper, pair["first_input"], decimals=3)
    stale = client.post(url, form)
    assert "This test changed" in stale.content.decode()
    assert not Component.objects.filter(code="RATIO").exists()
    form["expected_test_revision"] = (
        client.get(url).context["form"].initial["expected_test_revision"]
    )
    assert client.post(url, form).status_code == 302
    component = antibody_test.components.get(code="RATIO")
    edit_url = reverse("catalog:component-edit", args=[antibody_test.pk, component.pk])
    edit = client.get(edit_url).context["form"]
    assert edit.initial["first_input"] == pair["first_input"].pk
    assert set(edit.fields["second_input"].queryset) == {pair["first_input"], pair["second_input"]}
    manual = {
        "name": component.name,
        "order": component.order,
        "decimals": component.decimals,
        "is_active": "on",
        "expected_revision": component.revision,
        "expected_test_revision": edit.initial["expected_test_revision"],
        "reason": "Switch to manual entry.",
    }
    refused = client.post(edit_url, manual)
    assert "all four calculation choices" in refused.content.decode()
    component.refresh_from_db()
    assert component.calculation["operation"] == "ratio"
    for key in ("operation", "first_input", "second_input", "rounding"):
        manual[key] = ""
    assert client.post(edit_url, manual).status_code == 302
    component.refresh_from_db()
    assert component.calculation is None


def test_database_refuses_broken_graph_and_false_snapshot(keeper, antibody_test, pair, mmol):
    output = number(keeper, antibody_test, "DIFF", unit=mmol, **pair)
    source = pair["first_input"]
    f = output.calculation
    for component, fields in (
        (source, {"is_active": False}),
        (source, {"unit": None}),
        (source, {"calculation": f | {"first": output.pk}}),
        (output, {"calculation": f | {"rounding": "up"}}),
        (output, {"calculation": f | {"operation": "power"}}),
        (output, {"calculation": f | {"second": str(source.pk)}}),
        (output, {"calculation": f | {"first": 999999}}),
        (output, {"calculation": f | {"extra": True}}),
        (output, {"calculation": {}}),
        (antibody_test.components.get(code="NOTE"), {"calculation": f}),
    ):
        with pytest.raises(IntegrityError), transaction.atomic():
            Component.objects.filter(pk=component.pk).update(**fields)
    revision = output.revision_made
    for method in ("remove", "duplicate", "change", "hide", "unit", "symbol", "precision"):
        content = deepcopy(revision.content)
        lines = content["components"]
        if method == "remove":
            del lines[0]
        elif method == "duplicate":
            lines.append(lines[-1])
        elif method == "change":
            lines[-1]["calculation"]["operation"] = "sum"
        elif method == "hide":
            del lines[-1]["calculation"]
        elif method == "unit":
            lines[0]["unit"] = None
        elif method == "symbol":
            lines[-1]["unit"]["symbol"] = "Other"
        else:
            lines[-1]["decimals"] = 5
        with pytest.raises(IntegrityError, match="ordered calculation"), transaction.atomic():
            TestRevision.objects.create(
                test=antibody_test, number=revision.number + 1, content=content, created_by=keeper
            )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("isolation", ["REPEATABLE READ", "SERIALIZABLE"])
def test_old_snapshots_cannot_change_or_publish_the_graph(
    keeper, antibody_test, pair, mmol, isolation
):
    output = number(keeper, antibody_test, "DIFF", unit=mmol, **pair)
    revision = output.revision_made
    with pytest.raises(ValidationError, match="READ COMMITTED"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            change(keeper, output, rounding="half_up")
    for publish in (False, True):
        with pytest.raises(DatabaseError, match="READ COMMITTED"):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
                if publish:
                    TestRevision.objects.create(
                        test=antibody_test,
                        number=revision.number + 1,
                        content=revision.content,
                        created_by=keeper,
                    )
                else:
                    Component.objects.filter(pk=output.pk).update(calculation=None)
    assert Component.objects.get(pk=output.pk).calculation == output.calculation
    assert antibody_test.revisions.count() == revision.number
