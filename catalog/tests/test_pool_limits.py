"""The record limit belongs to the order's immutable test revision."""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from catalog.lab_tests import add_component, create_test, update_test
from catalog.models import Test
from core.models import AuditEvent

pytestmark = pytest.mark.django_db
LIMIT = len(("ref-A", "ref-B", "ref-C"))


def test_limit_survives_component_and_ordinary_edits_and_can_be_removed(
    keeper, serology, serum, client
):
    client.force_login(keeper)
    details = {"name": "Example register", "section": serology.pk, "specimen_types": [serum.pk]}
    created = client.post(
        reverse("catalog:test-create"),
        {
            **details,
            "code": "REG",
            "pool_member_limit": str(LIMIT),
        },
    )
    assert created.status_code == 302
    test = Test.objects.get(code="REG")
    first = test.current_revision
    assert first.pool_member_limit == LIMIT
    assert AuditEvent.objects.get(action="test.created").after["pool_member_limit"] == LIMIT
    add_component(actor=keeper, test_id=test.pk, name="Note", code="NOTE", kind="text")
    test.refresh_from_db()
    assert test.pool_member_limit == LIMIT
    url = reverse("catalog:test-edit", args=[test.pk])
    assert client.get(url).context["form"]["pool_member_limit"].value() == LIMIT
    edit = {**details, "is_active": "on", "reason": "Correct the name", "name": "Example"}
    assert client.post(url, {**edit, "expected_revision": test.revision}).status_code == 302
    test.refresh_from_db()
    assert test.pool_member_limit == LIMIT
    response = client.post(
        url,
        {
            **edit,
            "pool_member_limit": "",
            "expected_revision": test.revision,
            "reason": "Retire limit",
        },
    )
    assert response.status_code == 302
    test.refresh_from_db()
    assert test.pool_member_limit is None
    assert "pool_member_limit" not in test.current_revision.content["test"]
    first.refresh_from_db()
    assert first.pool_member_limit == LIMIT
    change = AuditEvent.objects.get(action="test.updated", reason="Retire limit")
    assert change.before["pool_member_limit"] == LIMIT
    assert change.after["pool_member_limit"] is None
    old = client.get(reverse("catalog:test-revision", args=[test.pk, first.number]))
    assert "Pool member limit" in old.content.decode()
    assert "No pool orders" in client.get(created.url).content.decode()


@pytest.mark.parametrize("invalid", [False, -1, 0, 1, 2.5, "3", 2**31])
def test_record_limit_requires_a_whole_number_of_distinct_members(keeper, serology, serum, invalid):
    with pytest.raises(ValidationError, match="pool_member_limit"):
        create_test(
            actor=keeper,
            name="Example register",
            code="REG",
            section=serology,
            specimen_types=[serum],
            pool_member_limit=invalid,
        )
    assert not Test.objects.filter(code="REG").exists()


def test_limit_alone_freezes_a_revision_and_retains_the_unconfigured_one(keeper, antibody_test):
    old = antibody_test.current_revision
    assert old.pool_member_limit is None
    updated = update_test(
        actor=keeper,
        test_id=antibody_test.pk,
        expected_revision=antibody_test.revision,
        reason="Record the supplied limit",
        pool_member_limit=LIMIT,
    )
    assert updated.pool_member_limit == LIMIT
    assert updated.current_revision.number == old.number + 1
    assert "pool_member_limit" not in old.content["test"]
