"""Integrity and distinguishing power of the order form's two revision fields."""

import pytest
from django.test import override_settings

from accessions.order_forms import claim_digest
from accessions.order_models import OrderedTest
from accessions.tests.test_order_views import (
    drawn,
    is_checked,
    order_data,
    order_url,
    selected_options,
)
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]


@pytest.mark.django_db
@pytest.mark.parametrize("field", ["expected_revision", "shown"])
@pytest.mark.parametrize("change", ["omitted", "altered"])
def test_order_with_incomplete_or_changed_claim_keeps_choices_and_saves_nothing(
    client, cs, specimen, chem, cow_pcr, field, change
):
    client.force_login(cs)
    fields = drawn(client, specimen)
    if change == "omitted":
        del fields[field]
    elif field == "expected_revision":
        fields[field] = str(int(fields[field]) + 1)
    else:
        fields[field] += "x"

    reason = "Synthetic request for additional testing."
    response = client.post(
        order_url(specimen),
        order_data(fields, tests=[chem], other=[cow_pcr], priority="stat", reason=reason),
    )
    assert response.status_code == 200
    assert "out of date" in str(response.context["form"].non_field_errors())
    page = response.content.decode()
    assert is_checked(page, "tests", chem.pk)
    assert selected_options(page) == {cow_pcr.pk}
    assert is_checked(page, "priority", "stat") and reason in page
    assert not OrderedTest.objects.exists()
    assert not AuditEvent.objects.filter(action="orderedtest.ordered").exists()


@override_settings(SECRET_KEY="synthetic order review fixture")
def test_kept_revision_distinguishes_different_catalog_and_specimen_states():
    # Ruled (V-01): these ordinary form changes produce distinct digests. Other claims can collide.
    revisions = {"1": 1, "2": 1}
    claims = [
        {"s": 1, "t": revisions},
        {"s": 1, "t": {**revisions, "2": 2}},  # one test revised
        {"s": 2, "t": revisions},  # specimen revised
        {"s": 1, "t": {**revisions, "3": 1}},  # test added
        {"s": 1, "t": {"1": 1}},  # test removed
    ]
    assert len({claim_digest(claim) for claim in claims}) == len(claims)
