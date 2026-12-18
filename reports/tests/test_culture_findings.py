"""Reviewed supplied records in a frozen preliminary, amendment and final."""

import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from accessions.order_models import OrderedTest
from catalog.choice_lists import update_choice_value
from reports.amendments import correction_of
from reports.content import read_accession
from reports.display import pending_summary
from reports.models import Kind, ReportVersion
from reports.report_data import AMENDMENT_SCHEMA, SCHEMA
from reports.tests.conftest import claim_now, pdf_text, release
from reports.tests.test_amendments import amend
from reports.tests.test_database import next_row, refused, row_of
from reports.tests.test_portal import portal_account
from reports.tests.test_report_data_downloads import csv_rows, route
from results.findings import NO_GROWTH, PENDING, Reference
from results.selectors import entry_progress
from results.tests.conftest import complete, review
from results.tests.test_derived_specimens import derive  # noqa: F401
from results.tests.test_findings import example, posting, save  # noqa: F401

pytestmark = pytest.mark.django_db
PENDING_REASON = "A reviewed finding has a pending identification."


def test_reviewed_pending_then_two_supervised_amendments(
    example,  # noqa: F811
    accession,
    tech,
    releaser,
    sup,
    client,
    make_user,
    other,
    site,
    authorize_review,
):
    x = example
    row = save(tech, x, Reference(x.first.pk, x.amount.pk))
    assert x.first.code in json.dumps(read_accession(accession.pk).content)
    assert x.amount.code not in json.dumps(read_accession(accession.pk).content)
    with pytest.raises(ValidationError):
        release(releaser, accession)
    complete(tech, x.order)
    with pytest.raises(ValidationError):
        release(releaser, accession)
    assert not ReportVersion.objects.exists()
    review(releaser, x.order)
    client.force_login(releaser)
    preview = client.get(reverse("reports:release", args=[accession.pk])).content.decode()
    assert "Preliminary" in preview and PENDING in preview
    assert PENDING_REASON in preview and "A specimen decision is pending." not in preview
    panel = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert "no pending identification" in panel
    assert x.amount.label in preview and x.initial.label not in preview
    preliminary = release(releaser, accession).version
    frozen = row_of(preliminary)
    assert preliminary.kind == Kind.PRELIMINARY
    text = " ".join(" ".join(pdf_text(preliminary.pdf)).split())
    assert PENDING in text and PENDING_REASON in text
    assert "Tests pending: 0." in text
    assert "a specimen is not decided" not in text and "A specimen decision is pending." not in text
    assert "not reviewed yet" not in text and "awaiting review" not in text
    html = client.get(reverse("reports:version", args=[preliminary.pk])).content.decode()
    assert PENDING in html and PENDING_REASON in html
    refused(next_row(preliminary, kind="final"), match="final exactly when")
    old_claim = claim_now(accession)
    with pytest.raises(PermissionDenied):
        amend(tech, accession, row)
    instruction = amend(sup, accession, row, reason="Later supplied entry.")
    assert instruction.base == preliminary
    assert not entry_progress(OrderedTest.objects.all()).get().is_ready
    with pytest.raises(ValidationError):
        complete(tech, x.order)
    client.force_login(tech)
    entry = reverse("results:enter", args=[x.order.pk])
    page = client.get(entry)
    assert x.first.code in page.content.decode()
    data = posting(x)
    assert client.post(entry, data).status_code == 200
    private = "Local correction history."
    assert client.post(entry, data | {"reason": private}).status_code == 302
    assert entry_progress(OrderedTest.objects.all()).get().is_ready
    complete(tech, x.order)
    with pytest.raises(ValidationError):
        release(releaser, accession)
    # The entrant holds a review grant too, so only independence refuses the review.
    with pytest.raises(ValidationError, match="entered or changed"):
        review(authorize_review(tech), x.order)
    accepted = review(releaser, x.order).review
    with pytest.raises(ValidationError):
        release(releaser, accession, shown=old_claim)
    final = release(releaser, accession).version
    assert final.is_final and final.reported_orders.get().review_id == accepted.pk
    assert final.amendment == instruction
    assert x.initial.label in " ".join(pdf_text(final.pdf))
    assert PENDING not in " ".join(pdf_text(final.pdf))
    original_final = row_of(final)
    amend(sup, accession, row)
    save(tech, x, Reference(x.first.pk, x.amount.pk, x.replacement.pk), reason=private)
    complete(tech, x.order)
    review(releaser, x.order)
    replacement = release(releaser, accession).version
    assert replacement.is_final
    assert json.loads(replacement.release)["replaces"] == [preliminary.code, final.code]
    assert row_of(preliminary) == frozen and row_of(final) == original_final

    # Read every retained release after renaming the underlying list entries.
    update_choice_value(
        actor=sup,
        choice_value_id=x.amount.pk,
        expected_revision=1,
        reason="Rename local code.",
        label="A later label",
    )
    for account in (
        portal_account(make_user, "wrong-organization", other, whole=True),
        portal_account(make_user, "only-one-site", accession.submitter, sites=[site]),
    ):
        client.force_login(account)
        assert client.get(route("portal", "json", replacement.pk)).status_code == 404
    portal = portal_account(make_user, "own", accession.submitter, whole=True)
    client.force_login(portal)
    public = client.get(reverse("portal_reports:accession", args=[accession.pk])).content.decode()
    assert "a test, specimen decision or identification was pending at release" in public
    client.force_login(tech)
    original_html = client.get(reverse("reports:version", args=[preliminary.pk])).content.decode()
    assert PENDING_REASON in original_html
    current_html = client.get(reverse("reports:version", args=[replacement.pk])).content.decode()
    assert PENDING_REASON not in current_html
    for version, expected, schema in (
        (preliminary, PENDING, SCHEMA),
        (final, x.initial.label, AMENDMENT_SCHEMA),
        (replacement, x.replacement.label, AMENDMENT_SCHEMA),
    ):
        client.force_login(portal)
        data = client.get(route("portal", "json", version.pk))
        csv = client.get(route("portal", "csv", version.pk)).content
        assert data.json()["schema"] == schema
        note = csv_rows(csv)[0]["note"]
        assert x.first.code in note and expected in note and x.amount.label in note
        assert note == data.json()["specimens"][0]["tests"][0]["lines"][0]["note"]
        for hidden in ("identification_pending", "A later label", private, "choice_id"):
            assert hidden.encode() not in data.content and hidden.encode() not in csv
        client.force_login(tech)
        assert client.get(route("staff", "json", version.pk)).content == data.content
        assert client.get(route("staff", "csv", version.pk)).content == csv


def test_no_growth_is_final_and_one_pending_reference_keeps_whole_copy_preliminary(
    example,  # noqa: F811
    tech,
    releaser,
    accession,
    sup,
):
    x = example
    row = save(tech, x, outcome=NO_GROWTH)
    complete(tech, x.order)
    review(releaser, x.order)
    final = release(releaser, accession).version
    assert final.is_final and NO_GROWTH in final.content and PENDING not in final.content
    amend(sup, accession, row)
    save(
        tech,
        x,
        Reference(x.first.pk, x.amount.pk, x.initial.pk),
        Reference(x.second.pk, x.amount.pk),
        reason="Updated record.",
    )
    complete(tech, x.order)
    review(releaser, x.order)
    copy = release(releaser, accession).version
    assert copy.kind == Kind.PRELIMINARY
    text = " ".join(pdf_text(copy.pdf))
    assert x.initial.label in text and PENDING in text


def test_sort_only_change_does_not_turn_a_reversion_into_a_correction(
    example,  # noqa: F811
    tech,
    sup,
    releaser,
    accession,
):
    x = example
    original = Reference(x.first.pk, x.amount.pk, x.initial.pk)
    different = Reference(x.first.pk, x.amount.pk, x.replacement.pk)
    row = save(tech, x, original)
    complete(tech, x.order)
    review(releaser, x.order)
    prior = release(releaser, accession).version
    frozen = row_of(prior)
    amend(sup, accession, row)
    save(tech, x, different, reason="Check updated record.")
    for term in (x.initial, x.amount):
        update_choice_value(
            actor=sup, choice_value_id=term.pk, expected_revision=1, reason="Sort only.", order=20
        )
    restored = save(tech, x, original, reason="Restore original entry.")
    assert restored.findings[0]["identification"]["revision"] == 2
    assert restored.revisions.get(number=1).findings[0]["identification"]["revision"] == 1
    assert not correction_of(x.order.pk).changed
    assert not entry_progress(OrderedTest.objects.all()).get().is_ready
    with pytest.raises(ValidationError):
        complete(tech, x.order)
    assert row_of(prior) == frozen

    # A changed printed label on the same code still is a correction.
    save(tech, x, different, reason="Another supplied record.")
    update_choice_value(
        actor=sup,
        choice_value_id=x.initial.pk,
        expected_revision=2,
        reason="Correct the printed term.",
        label="Example IX3 updated",
    )
    save(tech, x, original, reason="Use corrected label.")
    assert correction_of(x.order.pk).changed
    assert entry_progress(OrderedTest.objects.all()).get().is_ready
    complete(tech, x.order)
    review(releaser, x.order)
    new = release(releaser, accession).version
    assert "Example IX3 updated" in new.content
    assert row_of(prior) == frozen


def test_pending_explanation_uses_the_frozen_facts_only():
    # Earlier copies don't have an identification flag. Free text is not a signal.
    line = {"value": PENDING}
    specimen = {
        "code": "EX-1",
        "decision": "pending",
        "tests": [{"state": "reviewed", "lines": [line]}],
    }
    content = {"specimens": [specimen]}
    assert pending_summary(content) == "A specimen decision is pending."
    specimen["tests"].append({"state": "pending"})
    line["identification_pending"] = True
    assert pending_summary(content) == (
        "At least one test is awaiting review. A specimen decision is pending. " + PENDING_REASON
    )
