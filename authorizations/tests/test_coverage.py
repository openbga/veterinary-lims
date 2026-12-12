"""Cutover coverage follows the work remaining, including on retired tests."""

from datetime import timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.utils import timezone

from accounts.models import CapabilityEnd
from authorizations.management.commands.check_authorizations import coverage
from authorizations.services import grant, withdraw
from authorizations.tests.helpers import authorize
from catalog.lab_tests import update_test
from results.tests.conftest import complete, enter, review

pytestmark = pytest.mark.django_db
VALUES = {"K": "Example A", "NA": "Example B"}
MISSING_REVIEW = {("CHEM", "outstanding order with missing independent review coverage"): 1}
MISSING_ENTRY = {("CHEM", "outstanding order with missing entry coverage"): 1}


def retire(sup, chem):
    update_test(
        actor=sup,
        test_id=chem.pk,
        expected_revision=chem.revision,
        reason="Test retired",
        is_active=False,
    )


def test_non_author_can_complete_then_review_but_new_work_needs_two_people(
    sup, tech, reviewer, clinpath, chem, order
):
    former = authorize(sup, tech, clinpath)
    enter(tech, order, VALUES)
    withdraw(actor=sup, authorization=former, reason="Assignment ended")
    combined = authorize(sup, reviewer, clinpath, action="both")
    # The catalog still needs two people for new orders. This existing order has all its lines.
    assert coverage() == (1, 1, {("CHEM", "missing independent review coverage"): 1})
    retire(sup, chem)
    assert coverage() == (0, 1, {})
    output = StringIO()
    call_command("check_authorizations", stdout=output)
    assert "No gaps found" in output.getvalue()
    complete(reviewer, order)
    withdraw(actor=sup, authorization=combined, reason="Review work only")
    authorize(sup, reviewer, clinpath, action="review")
    assert coverage() == (0, 1, {})
    review(reviewer, order)
    assert coverage() == (0, 0, {})


def test_missing_line_still_needs_an_entrant_distinct_from_the_reviewer(
    sup, tech, reviewer, clinpath, chem, order
):
    former = authorize(sup, tech, clinpath)
    enter(tech, order, {"K": "Example"})
    withdraw(actor=sup, authorization=former, reason="Assignment ended")
    retire(sup, chem)
    authorize(sup, reviewer, clinpath, action="both")
    assert coverage() == (0, 1, MISSING_REVIEW)
    authorize(sup, sup, clinpath)
    assert coverage() == (0, 1, {})


@pytest.mark.parametrize("original_author", [True, False])
def test_no_value_author_can_review_even_after_someone_else_changed_every_line(
    sup, tech, reviewer, clinpath, chem, order, original_author
):
    authorize(sup, reviewer, clinpath, action="both")
    former = authorize(sup, tech, clinpath)
    if original_author:
        enter(reviewer, order, VALUES)
    else:
        enter(tech, order, {"K": "Original", "NA": "Original"})
        enter(reviewer, order, VALUES, reason="Correction")
    enter(tech, order, {"K": "Revised", "NA": "Revised"}, reason="Correction")
    withdraw(actor=sup, authorization=former, reason="Assignment ended")
    retire(sup, chem)
    assert coverage() == (0, 1, MISSING_REVIEW)
    complete(reviewer, order)
    assert coverage() == (0, 1, MISSING_REVIEW)


def test_ready_order_needs_a_current_entry_grant_and_role_until_complete(
    sup, tech, reviewer, clinpath, chem, order, day
):
    former = authorize(sup, tech, clinpath)
    enter(tech, order, VALUES)
    withdraw(actor=sup, authorization=former, reason="Assignment ended")
    retire(sup, chem)
    authorize(sup, reviewer, clinpath, action="review")
    grant(
        actor=sup,
        user=tech,
        section=clinpath,
        action="entry",
        reference="Past assignment",
        starts_on=day - timedelta(days=2),
        ends_on=day - timedelta(days=1),
    )
    assert coverage() == (0, 1, MISSING_ENTRY)
    authorize(sup, tech, clinpath, ends_on=day)
    assert coverage() == (0, 1, {})
    tech.groups.clear()
    assert coverage() == (0, 1, MISSING_ENTRY)
    authorize(sup, sup, clinpath)
    complete(sup, order)
    assert coverage() == (0, 1, {})
    CapabilityEnd.objects.create(
        user=reviewer,
        permission=Permission.objects.get(
            content_type__app_label="accounts", codename="review_results"
        ),
        ends_at=timezone.now() - timedelta(days=1),
    )
    assert coverage() == (0, 1, MISSING_REVIEW)
