"""Two local lists and no supplied vocabulary, including historical ordered copies."""

from copy import deepcopy

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from catalog.choice_lists import create_choice_list, update_choice_list
from catalog.lab_tests import add_component, update_component
from catalog.models import Component, ResultKind, TestRevision
from catalog.revisions import revision_components
from core.models import AuditEvent

pytestmark = pytest.mark.django_db


def lists(actor):
    return (
        create_choice_list(actor=actor, code="EX-A", name="Example amounts"),
        create_choice_list(actor=actor, code="EX-I", name="Example IDs"),
    )


def test_frozen_lists_are_scoped_fixed_and_optional_only_for_other_kinds(
    client, keeper, antibody_test, make_user, clinic
):
    test = antibody_test
    amount, identification = lists(keeper)
    settings = dict(
        test_id=test.pk,
        name="Supplied result",
        code="EX-R",
        kind=ResultKind.CULTURE,
        amount_list=amount,
        identification_list=identification,
    )
    url = reverse("catalog:component-create", args=[test.pk])
    for account in (make_user("read", "technologist"), make_user("portal", client=clinic)):
        with pytest.raises(PermissionDenied):
            add_component(actor=account, **settings)
        client.force_login(account)
        assert client.get(url).status_code == 403
        assert client.post(url, {}).status_code == 403

    client.force_login(keeper)
    for override in (
        {"amount_list": None},
        {"identification_list": None},
        {"identification_list": amount},
        {"choice_list": amount},
        {"kind": "text"},
        {"decimals": 1},
        {"expected_test_revision": test.current_revision_id + 1},
    ):
        with pytest.raises(ValidationError):
            add_component(actor=keeper, **(settings | override))
    assert not Component.objects.filter(code="EX-R").exists()
    data = {
        "code": "EX-R",
        "name": "Supplied result",
        "kind": "culture",
        "order": 9,
        "amount_list": amount.pk,
        "identification_list": amount.pk,
        "expected_test_revision": test.current_revision_id,
    }
    assert "identification_list" in client.post(url, data).context["form"].errors
    data["identification_list"] = identification.pk
    assert client.post(url, data).status_code == 302
    component = Component.objects.get(code="EX-R")
    event = AuditEvent.objects.get(action="component.created", object_id=str(component.pk))
    assert event.actor == keeper and event.after["identification_list"] == identification.pk
    test.refresh_from_db()
    frozen = test.current_revision
    assert revision_components(frozen)[-1].culture == {
        "amount": {"id": amount.pk, "name": amount.name, "code": amount.code},
        "identification": {
            "id": identification.pk,
            "name": identification.name,
            "code": identification.code,
        },
    }
    assert all("culture" not in row for row in frozen.content["components"][:-1])
    edit = reverse("catalog:component-edit", args=[test.pk, component.pk])
    fields = client.get(edit).context["form"].fields
    assert fields["amount_list"].disabled and fields["identification_list"].disabled
    assert not {"unit", "decimals", "choice_list", "titre_series"}.intersection(fields)
    for choice in (amount, identification):
        used = client.get(reverse("catalog:choice-list-detail", args=[choice.pk]))
        assert "Supplied result" in used.content.decode()
    update_choice_list(
        actor=keeper,
        choice_list_id=amount.pk,
        expected_revision=1,
        reason="Correction.",
        name="Later amounts",
        is_active=False,
    )
    with pytest.raises(ValidationError, match="retired"):
        add_component(actor=keeper, **(settings | {"code": "ANOTHER", "name": "Later record"}))
    with pytest.raises(ValidationError, match="fixed"):
        update_component(
            actor=keeper,
            component_id=component.pk,
            expected_revision=1,
            reason="Change list.",
            amount_list=identification,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        Component.objects.filter(pk=component.pk).update(amount_list=identification)
    page = client.get(reverse("catalog:test-revision", args=[test.pk, frozen.number]))
    assert amount.name in page.content.decode() and "Later amounts" not in page.content.decode()
    page = client.get(reverse("catalog:test-detail", args=[test.pk]))
    assert "Later amounts" in page.content.decode()
    assert (
        client.post(
            edit,
            {
                "name": "Edited example",
                "order": 9,
                "is_active": "on",
                "expected_revision": 1,
                "reason": "Corrected the name.",
            },
        ).status_code
        == 302
    )
    component.refresh_from_db()
    assert component.amount_list_id == amount.pk
    assert component.name == "Edited example"


def test_database_keeps_each_list_bound_to_its_component(keeper, antibody_test):
    amount, identification = lists(keeper)
    line = add_component(
        actor=keeper,
        test_id=antibody_test.pk,
        code="EX-R",
        name="Supplied result",
        kind="culture",
        amount_list=amount,
        identification_list=identification,
    )
    other = create_choice_list(actor=keeper, code="EX-X", name="Example X")
    with pytest.raises(IntegrityError, match="stay with"), transaction.atomic():
        Component.objects.filter(pk=line.pk).update(amount_list=other)
    revision = line.revision_made
    for mutation in ("omitted", "duplicate", "different", "extra", "kind"):
        content = deepcopy(revision.content)
        lines = content["components"]
        if mutation == "omitted":
            lines.pop()
        elif mutation == "duplicate":
            lines.append(lines[-1])
        elif mutation == "different":
            lines[-1]["culture"]["identification"]["id"] = amount.pk
        elif mutation == "extra":
            lines[0]["culture"] = lines[-1]["culture"]
        else:
            lines[-1]["kind"] = "text"
        with pytest.raises(IntegrityError, match="local lists"), transaction.atomic():
            TestRevision.objects.create(
                test=antibody_test, number=revision.number + 1, content=content, created_by=keeper
            )
