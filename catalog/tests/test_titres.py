"""Invented reporting formats and species rules. No laboratory defaults."""

from copy import deepcopy

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from catalog.lab_tests import add_component, update_component
from catalog.models import Component, ResultKind, TestRevision
from catalog.revisions import revision_components
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def add(keeper, test, **overrides):
    fields = dict(
        actor=keeper,
        test_id=test.pk,
        code="ENDPOINT",
        name="Reported titre",
        kind=ResultKind.TITRE,
        titre_series="1:11 1:37 1:83 1:141",
        titre_cutoffs="DOG 1:11 1:83",
    )
    return add_component(**(fields | overrides))


def test_settings_belong_to_one_component_and_freeze_with_its_test(
    keeper, antibody_test, cat, client
):
    before = antibody_test.current_revision
    assert all("titre" not in line for line in before.content["components"])
    assert all(line.titre is None for line in revision_components(before))
    line = add(keeper, antibody_test, titre_cutoffs="dog 1:11 1:83\nCAT 1:37 1:141")
    frozen = line.revision_made
    assert frozen.number == before.number + 1
    assert frozen.content["components"][:-1] == before.content["components"]
    settings = revision_components(frozen)[-1].titre
    assert settings == {
        "series": ["1:11", "1:37", "1:83", "1:141"],
        "cutoffs": {
            "CAT": {"negative": "1:37", "positive": "1:141"},
            "DOG": {"negative": "1:11", "positive": "1:83"},
        },
        "is_demo": False,
    }
    assert settings == line.titre
    changed = update_component(
        actor=keeper,
        component_id=line.pk,
        expected_revision=line.revision,
        reason="New invented settings",
        titre_series="1:11 1:37",
        titre_cutoffs="DOG 1:11 1:37",
    )
    assert changed.revision_made.number == frozen.number + 1
    assert changed.titre["series"] == ["1:11", "1:37"]
    frozen.refresh_from_db()
    assert revision_components(frozen)[-1].titre == settings
    event = AuditEvent.objects.get(action="component.updated", object_id=str(line.pk))
    assert (event.actor, event.reason) == (keeper, "New invented settings")
    assert (event.before["titre"], event.after["titre"]) == (settings, changed.titre)
    client.force_login(keeper)
    old = client.get(reverse("catalog:test-revision", args=[antibody_test.pk, frozen.number]))
    assert "CAT negative through 1:37, positive from 1:141" in old.content.decode()
    edit = client.get(reverse("catalog:component-edit", args=[antibody_test.pk, line.pk]))
    assert edit.context["form"].initial["titre_cutoffs"] == "DOG 1:11 1:37"
    assert {"unit", "decimals", "choice_list"}.isdisjoint(edit.context["form"].fields)
    with pytest.raises(ValidationError, match="component changed"):
        update_component(
            actor=keeper,
            component_id=line.pk,
            expected_revision=line.revision,
            reason="Outdated settings",
            titre_cutoffs="",
        )
    with pytest.raises(ValidationError):
        update_component(
            actor=keeper,
            component_id=line.pk,
            expected_revision=changed.revision,
            reason="",
            titre_cutoffs="",
        )
    assert not TestRevision.objects.filter(
        test=antibody_test, number__gt=frozen.number + 1
    ).exists()


def test_reject_inconsistent_settings_without_partial_writes(keeper, antibody_test, mmol, pos_neg):
    before = TestRevision.objects.count()
    for field, values in (
        ("titre_series", {"titre_series": ""}),
        ("titre_series", {"titre_series": "1:37 1:11"}),
        ("titre_series", {"titre_series": "1:11 1:11"}),
        ("titre_series", {"titre_series": "1:11 1:12.5"}),
        ("titre_series", {"titre_series": "1:０"}),
        ("titre_series", {"titre_series": [1, 2]}),
        ("titre_cutoffs", {"titre_cutoffs": "OTHER 1:11 1:37"}),
        ("titre_cutoffs", {"titre_cutoffs": "DOG 1:11 1:37\ndog 1:11 1:141"}),
        ("titre_cutoffs", {"titre_cutoffs": "DOG 1:11"}),
        ("titre_cutoffs", {"titre_cutoffs": "DOG 1:11 1:11"}),
        ("titre_cutoffs", {"titre_cutoffs": "DOG 1:83 1:11"}),
        ("titre_cutoffs", {"titre_cutoffs": "DOG 1:11 1:3.7"}),
        ("titre_cutoffs", {"kind": ResultKind.TEXT}),
        ("unit", {"unit": mmol}),
        ("decimals", {"decimals": 0}),
        ("choice_list", {"choice_list": pos_neg}),
    ):
        with pytest.raises(ValidationError) as caught:
            add(keeper, antibody_test, **values)
        assert field in caught.value.message_dict, values
    assert TestRevision.objects.count() == before
    assert not Component.objects.filter(code="ENDPOINT").exists()


def test_catalog_access_form_validation_and_retired_species(
    keeper, make_user, clinic, antibody_test, cat, dog, client
):
    url = reverse("catalog:component-create", args=[antibody_test.pk])
    for actor in (make_user("reader", "technologist"), make_user("portal", client=clinic)):
        with pytest.raises(PermissionDenied):
            add(actor, antibody_test)
        client.force_login(actor)
        assert client.post(url, {}).status_code == 403
    client.force_login(keeper)
    data = dict(
        code="ENDPOINT",
        name="Reported titre",
        kind="titre",
        order="7",
        titre_series="1:11 1:37",
        titre_cutoffs="DOG 1:37 1:11",
    )
    refused = client.post(url, data)
    assert "titre_cutoffs" in refused.context["form"].errors
    assert "DOG 1:37 1:11" in refused.content.decode()
    data["titre_cutoffs"] = "DOG 1:11 1:37"
    assert client.post(url, data).status_code == 302
    component = Component.objects.get(code="ENDPOINT")
    type(dog).objects.filter(pk__in=[cat.pk, dog.pk]).update(is_active=False)
    with pytest.raises(ValidationError, match="active species"):
        update_component(
            actor=keeper,
            component_id=component.pk,
            expected_revision=component.revision,
            reason="Add retired code",
            titre_cutoffs="CAT 1:11 1:37",
        )
    changed = update_component(
        actor=keeper,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Rename component",
        name="Saved titre",
    )
    assert changed.titre == component.titre


def test_database_rejects_invalid_config(keeper, antibody_test):
    component = add(keeper, antibody_test)
    for broken in (
        None,
        {},
        {"series": []},
        {"series": ["1:37", "1:11"]},
        {"series": ["1:0"]},
        {"cutoffs": {"OTHER": {"negative": "1:11", "positive": "1:37"}}},
        {"cutoffs": {"DOG": {"negative": "1:37", "positive": "1:11"}}},
    ):
        settings = component.titre | broken if broken else broken
        with pytest.raises(IntegrityError), transaction.atomic():
            Component.objects.filter(pk=component.pk).update(titre=settings)


@pytest.mark.parametrize(
    "change", ["omitted", "duplicate", "wrong_kind", "different_series", "wrong_unit"]
)
def test_revision_keeps_each_active_titre_exactly_once(keeper, antibody_test, change):
    component = add(keeper, antibody_test)
    content = deepcopy(component.revision_made.content)
    lines = content["components"]
    if change == "omitted":
        lines.pop()
    elif change == "duplicate":
        lines.append(deepcopy(lines[-1]))
    elif change == "wrong_kind":
        lines[-1]["kind"] = "text"
        del lines[-1]["titre"]
    elif change == "different_series":
        lines[-1]["titre"]["series"] = ["1:37"]
    else:
        lines[-1]["unit"] = {"id": 1, "symbol": "invented"}
    with pytest.raises(IntegrityError, match="titre settings"), transaction.atomic():
        TestRevision.objects.create(
            test=antibody_test,
            number=component.revision_made.number + 1,
            content=content,
            created_by=keeper,
        )


def test_retiring_a_titre_removes_only_the_new_revision_line(keeper, antibody_test):
    component = add(keeper, antibody_test)
    original = component.revision_made
    retired = update_component(
        actor=keeper,
        component_id=component.pk,
        expected_revision=component.revision,
        reason="Retire the invented example.",
        is_active=False,
    )
    assert all(line.titre is None for line in revision_components(retired.revision_made))
    original.refresh_from_db()
    assert revision_components(original)[-1].titre == component.titre
