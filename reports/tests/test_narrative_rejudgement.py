"""A corrected collection date preserves every section and needs a new approval."""

from dataclasses import replace
from datetime import timedelta

import pytest
from django.core.exceptions import ValidationError

from core import signoffs
from reports.tests.conftest import release
from reports.tests.test_amendments import REASON, amend, line
from reports.tests.test_database import row_of
from results.narrative import PrintMode
from results.tests.conftest import complete, enter
from results.tests.test_narrative import (
    DRAFT,
    PRIVATE,
    approval,
    approve,
    page,
    pathology,  # noqa: F401
)

pytestmark = pytest.mark.django_db
FULL = replace(DRAFT, print_mode=PrintMode.FULL)


@pytest.mark.parametrize(
    "value",
    [DRAFT, FULL, ("not done", "No record supplied")],
    ids=["diagnosis-only", "full", "not-done"],
)
def test_rejudging_a_narrative_keeps_its_sections_and_print_choice(
    pathology,  # noqa: F811
    accession,
    tech,
    sup,
    releaser,
    client,
    value,
):
    enter(tech, pathology, {"NAR": value, "NOTE": "Other example"})
    complete(tech, pathology)
    stale = approval(client, pathology, releaser)
    first = approve(client, pathology, releaser)
    previous = release(releaser, accession).version
    frozen = row_of(previous)
    result = line(pathology, "NAR")
    original = result.revisions.get()
    corrected = accession.collected_on - timedelta(days=1)
    amend(sup, accession, result, details={"collected_on": corrected})
    result.refresh_from_db()
    assert result.revision == 2 and result.revisions.get(number=2).reason == REASON
    assert result.narrative == original.narrative
    assert result.value_text == original.value_text
    assert result.not_done_reason == original.not_done_reason
    complete(tech, pathology)
    assert client.post(page(pathology), stale).status_code == 200
    assert pathology.reviews.count() == 1
    with pytest.raises(ValidationError):
        release(releaser, accession)
    second = approve(client, pathology, releaser)
    assert second.sign_off_id != first.sign_off_id
    signed = signoffs.signed(second.sign_off)["record"]
    assert signed["collected"] == corrected.isoformat()
    assert signed["lines"][0]["narrative"] == original.narrative
    updated = release(releaser, accession).version
    assert updated.amendment_id and updated.is_final
    assert row_of(previous) == frozen
    for version in (previous, updated):
        assert all((marker in version.content) == (value == FULL) for marker in PRIVATE)
