"""PostgreSQL review of the interval services' lock order and ordinary catalog saves."""

import re
from datetime import timedelta

import pytest
from django.db import DatabaseError, connection
from django.urls import reverse

from accounts.models import User
from animals.models import Breed, Species
from catalog import intervals
from catalog.interval_models import ReferenceInterval
from catalog.lab_tests import update_component, update_test
from catalog.models import Component, Unit
from catalog.models import Test as LabTest

from . import test_interval_database_rules as db_rules
from .test_lab_test_views import component_data, posted_test

setting = db_rules.setting
pytestmark = pytest.mark.django_db(transaction=True)
ROW_LOCK = re.compile(
    r'\bFROM "(?P<table>\w+)".*\bFOR (?P<mode>NO KEY UPDATE|KEY SHARE|UPDATE|SHARE)'
)
BY_ID = re.compile(r'ORDER BY (?:"catalog_referenceinterval"\.)?"id"(?: ASC)? FOR')


def add_interval(setting, **changes):
    options = {
        "actor": setting["keeper"],
        "component": setting["wbc"],
        "species": setting["dog"],
        "unit_shown": intervals.UnitShown(setting["unit"].pk, setting["unit"].revision),
        "source": "Synthetic study",
        "valid_from": intervals.today() + timedelta(days=14),
        "low": "0.50",
        **changes,
    }
    return intervals.create_interval(**options)


@pytest.mark.parametrize("operation", ["add", "end", "correct source"])
def test_interval_lock_sql_order_with_multiple_rows(setting, operation):
    actor, dog, wbc, unit = (setting[key] for key in ("keeper", "dog", "wbc", "unit"))
    breed = Breed.objects.create(species=dog, name="Beagle")
    first = add_interval(setting, sex="male")
    target = add_interval(setting, sex="female", breed=breed)
    add_interval(setting, species=setting["cat"])
    last = add_interval(setting, sex="")
    statements = []

    def trace(execute, sql, params, many, context):
        if row_lock := ROW_LOCK.search(sql):
            statements.append((*row_lock.group("table", "mode"), sql, params))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(trace):
        if operation == "add":
            add_interval(setting, sex="male_castrated", breed=breed)
        else:
            changes = (
                {"valid_to": target.valid_from}
                if operation == "end"
                else {"source": "Corrected study"}
            )
            intervals.update_interval(
                actor=actor,
                interval_id=target.pk,
                expected_revision=target.revision,
                reason="Synthetic correction",
                **changes,
            )

    tables = [model._meta.db_table for model in (User, Component, ReferenceInterval)]
    if operation == "add":
        tables.extend(model._meta.db_table for model in (Species, Breed, Unit))
    # The acting gate also holds role/grant rows. Keep the actual locks on the models in the
    # contract, including an unexpected Test lock or any reference locks during update.
    relevant = {
        model._meta.db_table
        for model in (User, Component, ReferenceInterval, LabTest, Species, Breed, Unit)
    }
    actual = [
        (table, mode, sql, params) for table, mode, sql, params in statements if table in relevant
    ]
    if operation == "add":
        modes = ["KEY SHARE", "NO KEY UPDATE", "SHARE", "SHARE", "SHARE", "SHARE"]
    else:
        modes = ["KEY SHARE", "NO KEY UPDATE", "NO KEY UPDATE"]
    assert [(table, mode) for table, mode, _, _ in actual] == list(zip(tables, modes, strict=True))
    assert actual[0][3] == (actor.pk,)
    assert actual[1][2].endswith('FOR NO KEY UPDATE OF "catalog_component"')
    assert actual[1][3] == (wbc.pk,)
    assert BY_ID.search(actual[2][2])
    if operation == "add":
        assert actual[2][3] == [[first.pk, target.pk, last.pk]]
        assert [params for _, _, _, params in actual[3:]] == [
            [[dog.pk]],
            [[breed.pk]],
            [[unit.pk]],
        ]
    else:
        assert actual[2][2].endswith('FOR NO KEY UPDATE OF "catalog_referenceinterval"')
        assert actual[2][3] == (wbc.pk, dog.pk)


# R3-07, ruled not this item's: the test catalog's update_component and update_test at faaf455
# lock a reference record before the test. Fixed on its branch (219703d); expected to fail here
# until the coming rebase brings that in. Neither skipped nor marked xfail, on purpose.
@pytest.mark.parametrize("operation", ["component", "test"])
def test_related_catalog_saves_obey_same_parent_first_order(setting, operation):
    component = setting["wbc"]
    parent = component.test
    observed = []

    def trace(execute, sql, params, many, context):
        if match := ROW_LOCK.search(sql):
            observed.append(match.group("table"))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(trace):
        if operation == "component":
            update_component(
                actor=setting["keeper"],
                component_id=component.pk,
                unit=setting["unit"],
                name="Revised numeric reading",
                expected_revision=component.revision,
                reason="Synthetic correction",
            )
            reference = Unit._meta.db_table
        else:
            update_test(
                actor=setting["keeper"],
                test_id=parent.pk,
                section=parent.section,
                turnaround="Two business days",
                expected_revision=parent.revision,
                reason="Synthetic correction",
            )
            reference = parent.section._meta.db_table
    assert observed.index(parent._meta.db_table) < observed.index(reference), observed


# R3-08, ruled not this item's: the test catalog's component and test edit pages at faaf455
# answer a retryable database error with a server error. Fixed on its branch (219703d);
# expected to fail here until the coming rebase. Neither skipped nor marked xfail, on purpose.
@pytest.mark.parametrize("state", ["40P01", "40001"])
@pytest.mark.parametrize("page", ["component", "test"])
def test_catalog_edit_keeps_the_form_on_retryable_database_errors(
    setting, client, monkeypatch, state, page
):
    from catalog import lab_tests

    class DatabaseCause(Exception):
        sqlstate = state

    def retry(**kwargs):
        raise DatabaseError("Synthetic write interrupted") from DatabaseCause()

    component = setting["wbc"]
    client.force_login(setting["keeper"])
    if page == "component":
        url = reverse("catalog:component-edit", args=[component.test_id, component.pk])
        data = component_data(component, name="Typed numeric reading", reason="Typed reason")
    else:
        parent = component.test
        url = reverse("catalog:test-edit", args=[parent.pk])
        data = posted_test(
            parent, parent.section, parent.specimen_types.get(), name="Typed test name"
        )
    monkeypatch.setattr(lab_tests, f"update_{page}", retry)
    client.raise_request_exception = False
    response = client.post(url, data)
    assert response.status_code == 200
    form = response.context["form"]
    assert form.non_field_errors()
    assert form["name"].value() == data["name"]
    assert form["reason"].value() == data["reason"]


def test_ordinary_operations_with_fields_sent_by_catalog_forms(setting, make_user, monkeypatch):
    from . import test_interval_lock_order_stress as stress

    def component_form_save(**data):
        component = Component.objects.select_related("unit").get(pk=data["component_id"])
        data.setdefault("unit", component.unit)
        return update_component(**data)

    def test_form_save(**data):
        record = LabTest.objects.select_related("section").get(pk=data["test_id"])
        data.setdefault("section", record.section)
        return update_test(**data)

    monkeypatch.setattr(stress, "update_component", component_form_save)
    monkeypatch.setattr(stress, "update_test", test_form_save)
    stress.test_ordinary_operations_never_deadlock(setting, make_user)
