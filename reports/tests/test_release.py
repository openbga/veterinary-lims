"""Releasing preliminary and final versions (reports.services.release_report)."""

import hashlib
import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from accessions.order_models import OrderedTest
from accessions.services import cancel_accession
from core.models import AuditEvent, Lab
from reports import services
from reports.models import Kind, ReportedOrder, ReportVersion
from reports.services import ReleaseClaim, release_report
from reports.tests.conftest import claim_now, finish, pdf_text, release
from results.review_models import Review
from results.tests.conftest import grant_review


def messages(exc):
    return " ".join(exc.value.messages)


def test_a_preliminary_version_reports_the_reviewed_test_and_lists_the_pending_one(
    accession, reviewed_order, second, releaser
):
    done = release(releaser, accession)
    version = ReportVersion.objects.get(pk=done.version.pk)
    assert (version.number, version.code, version.kind) == (
        1,
        f"{accession.number}-R1",
        "preliminary",
    )
    assert done.replaced == []
    assert version.released_by_id == releaser.pk
    content = json.loads(version.content)
    tests = {test["code"]: test for test in content["specimens"][0]["tests"]}
    assert tests["BIOPANEL"]["state"] == "reviewed"
    assert [line["code"] for line in tests["BIOPANEL"]["lines"]] == [
        "ALB",
        "GLU",
        "RATIO",
        "HW",
        "NOTE",
    ]
    assert tests["TITRE"] == {
        "order": second.pk,
        "code": "TITRE",
        "name": "Antibody titre",
        "state": "pending",
    }
    states = dict(ReportedOrder.objects.filter(version=version).values_list("order_id", "state"))
    assert states == {reviewed_order.pk: "reviewed", second.pk: "pending"}
    assert ReportedOrder.objects.get(order=reviewed_order).review_id == (
        Review.objects.get(order=reviewed_order).pk
    )
    assert version.pdf_sha256 == hashlib.sha256(bytes(version.pdf)).hexdigest()
    assert version.pdf_size == len(bytes(version.pdf))
    event = AuditEvent.objects.get(action="reportversion.released")
    assert event.object_type == "reports.reportversion"
    assert event.object_id == str(version.pk)
    assert event.actor_id == releaser.pk
    assert event.after["code"] == version.code
    assert event.after["kind"] == "preliminary"
    assert event.after["orders"] == {"reviewed": 1, "pending": 1, "cancelled": 0}
    assert event.after["pdf_sha256"] == version.pdf_sha256


def test_the_final_version_names_the_preliminary_one_it_replaces(
    accession, reviewed_order, second, releaser, tech
):
    first = release(releaser, accession).version
    finish(second, tech, releaser)
    done = release(releaser, accession)
    final = ReportVersion.objects.get(pk=done.version.pk)
    assert (final.number, final.kind) == (2, Kind.FINAL)
    assert done.replaced == [first.code]
    assert json.loads(final.release)["replaces"] == [first.code]
    text = "\n".join(pdf_text(final.pdf))
    assert f"This final report replaces the preliminary version {first.code}." in text


def test_a_test_ordered_after_the_final_version_is_reported_once_it_is_reviewed(
    accession, reviewed_order, releaser, tech, specimen, titre, make_test, clinpath, dog
):
    """Ruled (F2, Q3): after a final version, a next version follows only once a test ordered
    since is reviewed; preliminary while another test ordered since is pending, final once none
    is."""
    from accessions.tests.order_fixtures import place

    final = release(releaser, accession).version
    assert final.kind == Kind.FINAL
    refusal = services.NOTHING_NEW.format(code=final.code)
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert refusal in refused.value.messages
    first = place(tech, specimen, titre)[0]
    other = make_test("QA4", "Fourth test", clinpath, [dog], [specimen.specimen_type])
    second = place(tech, specimen, other)[0]
    with pytest.raises(ValidationError) as refused:  # both pending: nothing newly reviewed
        release(releaser, accession)
    assert refusal in refused.value.messages
    finish(first, tech, releaser)
    reopened = release(releaser, accession).version
    assert (reopened.number, reopened.kind) == (2, Kind.PRELIMINARY)
    assert json.loads(ReportVersion.objects.get(pk=reopened.pk).release)["replaced_kinds"] == [
        "final"
    ]
    finish(second, tech, releaser)
    last = ReportVersion.objects.get(pk=release(releaser, accession).version.pk)
    assert (last.number, last.kind) == (3, Kind.FINAL)
    text = "\n".join(pdf_text(last.pdf))
    replaced = f"{final.code} (final), {reopened.code} (preliminary)"
    assert f"This final report replaces {replaced}." in text


def test_a_changed_detail_after_the_final_version_waits_for_an_amendment(
    accession, reviewed_order, releaser, laboratory
):
    """Ruled (F2): with nothing reviewed since the final version, a changed detail is refused
    with a sentence that says it waits for amended reports."""
    final = release(releaser, accession).version
    Lab.objects.filter(pk=1).update(address_line1="300 Example Way")
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.NOTHING_NEW.format(code=final.code) in refused.value.messages
    assert "amended reports" in services.NOTHING_NEW
    assert ReportVersion.objects.count() == 1


def test_nothing_new_since_the_latest_version_is_refused(
    accession, reviewed_order, second, releaser
):
    first = release(releaser, accession).version
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.NOTHING_NEW.format(code=first.code) in refused.value.messages
    assert ReportVersion.objects.count() == 1


def test_a_version_needs_something_to_report(accession, order, releaser):
    """Ruled (Q1): a reviewed order, a cancelled order or a rejected specimen."""
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.NOTHING_TO_REPORT in refused.value.messages
    assert not ReportVersion.objects.exists()


def test_a_preliminary_version_needs_a_reviewed_test(accession, order, second, releaser, cs):
    """A cancelled order is something to report, but a preliminary version reports a reviewed
    test."""
    from accessions.orders import cancel_order

    held = OrderedTest.objects.get(pk=second.pk)
    cancel_order(actor=cs, order_id=held.pk, expected_revision=held.revision, reason="Withdrawn")
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.NOTHING_REVIEWED in refused.value.messages
    assert not ReportVersion.objects.exists()


def test_an_accession_without_a_specimen_takes_no_release(accession, releaser):
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.NO_SPECIMEN in refused.value.messages


def test_a_cancelled_accession_takes_no_release(accession, reviewed_order, releaser, cs):
    claim = claim_now(accession)
    accession.refresh_from_db()
    cancel_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Synthetic cancellation",
    )
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession, shown=claim)
    assert services.CANCELLED in refused.value.messages
    assert not ReportVersion.objects.exists()


def test_the_laboratory_name_and_address_are_required(accession, reviewed_order, releaser):
    Lab.objects.filter(pk=1).update(address_line1="", city="", state="", postal_code="")
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession)
    assert services.NO_LABORATORY in refused.value.messages


def test_a_page_drawn_before_a_review_is_refused(accession, reviewed_order, second, releaser, tech):
    shown = claim_now(accession)
    finish(second, tech, releaser)
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession, shown=shown)
    assert services.CHANGED in refused.value.messages
    assert not ReportVersion.objects.exists()


def test_a_page_drawn_before_another_release_is_refused(
    accession, reviewed_order, second, releaser, tech
):
    shown = claim_now(accession)
    release(releaser, accession)
    with pytest.raises(ValidationError) as refused:
        release(releaser, accession, shown=shown)
    assert services.RELEASED_SINCE in refused.value.messages
    assert ReportVersion.objects.count() == 1


@pytest.mark.parametrize("roles", [(), ("technologist",), ("admin",), ("supervisor",)])
def test_only_a_staff_role_with_the_capability_releases(
    accession, reviewed_order, make_user, roles
):
    account = make_user("someone", *roles)
    with pytest.raises(PermissionDenied):
        release(account, accession)
    assert not ReportVersion.objects.exists()


def test_the_capability_without_a_staff_role_never_releases(accession, reviewed_order, make_user):
    account = grant_review(make_user("no-role"))
    with pytest.raises(PermissionDenied):
        release(account, accession)


def test_arguments_are_typed(accession, reviewed_order, releaser):
    shown = claim_now(accession)
    for accession_id in ("1", 1.0, None, True):
        with pytest.raises(ValidationError):
            release_report(actor=releaser, accession_id=accession_id, shown=shown)
    for claim in (None, (shown.content_sha256, 0), ReleaseClaim(shown.content_sha256, "0")):
        with pytest.raises(ValidationError):
            release_report(actor=releaser, accession_id=accession.pk, shown=claim)
    with pytest.raises(PermissionDenied):
        release_report(actor=None, accession_id=accession.pk, shown=shown)
    assert not ReportVersion.objects.exists()
    assert OrderedTest.objects.get(pk=reviewed_order.pk).status == "reviewed"


def test_a_rolled_back_release_issues_no_number(accession, reviewed_order, second, releaser):
    from django.db import transaction

    with transaction.atomic():
        rolled = release(releaser, accession).version
        assert rolled.code == f"{accession.number}-R1"
        transaction.set_rollback(True)
    assert not ReportVersion.objects.exists()
    assert not AuditEvent.objects.filter(action="reportversion.released").exists()
    assert release(releaser, accession).version.code == f"{accession.number}-R1"
