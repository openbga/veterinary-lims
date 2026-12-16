"""Elapsed-hour case alerts follow the first recorded finding and the release of the findings."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.urls import reverse
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.specimens import correct_specimen
from accessions.tests.order_fixtures import cancel, place
from accessions.tests.test_order_upgrade import migrate
from core.models import AuditEvent, Lab
from reports.tests import test_necropsy_cases as cases
from reports.tests.conftest import release
from reports.tests.test_upgrade import rows
from results.pathology_assignments import assign_case, assignment_claim, set_preliminary_deadline
from results.pathology_forms import PATHOLOGY_CASES
from results.pathology_models import CaseAssignment, PreliminaryReportDeadline
from results.tests import test_narrative

body_type = cases.body_type
body = cases.body
body_order = cases.body_order
case = cases.case
approved = cases.approved
pathology = test_narrative.pathology

pytestmark = pytest.mark.django_db
QUEUE = {"queue": "preliminary"}


def test_reviewed_gross_remains_assignable_and_elapsed_alert_clears_at_first_release(
    client, approved, reviewer, sup, releaser, accession, make_user, monkeypatch
):
    Lab.objects.get_or_create(pk=1, defaults={"name": "Example Laboratory"})
    current = approved.order
    current.refresh_from_db()
    assignment = assign_case(
        actor=sup,
        order_id=current.pk,
        shown=assignment_claim(sup, current, None),
        pathologist_id=reviewer.pk,
    )
    assert assignment.pathologist == reviewer
    assert list(PATHOLOGY_CASES.filtered(reviewer, {"queue": "mine"})) == [current]
    assert not PATHOLOGY_CASES.filtered(reviewer, QUEUE).exists()

    set_preliminary_deadline(actor=sup, expected_number=0, hours=1)
    first = approved.first_recorded_at
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: first + timedelta(hours=1))
        assert not PATHOLOGY_CASES.filtered(reviewer, QUEUE).exists()
        clock.setattr(timezone, "now", lambda: first + timedelta(hours=1, microseconds=1))
        assert list(PATHOLOGY_CASES.filtered(reviewer, QUEUE)) == [current]
        client.force_login(reviewer)
        dashboard = client.get(reverse("dashboard"))
        alert = next(
            row
            for row in dashboard.context["figures"]
            if row["key"] == "results.late_preliminary_reports"
        )
        assert alert["count"] == 1
        assert client.get(alert["url"]).context["page_obj"].paginator.count == 1

    version = release(releaser, accession).version
    frozen = (version.content, version.release, bytes(version.pdf))
    current.refresh_from_db()
    replacement = make_user("another-pathologist", "pathologist")
    assign_case(
        actor=sup,
        order_id=current.pk,
        shown=assignment_claim(sup, current, assignment),
        pathologist_id=replacement.pk,
        reason="Reallocated after the report was issued.",
    )
    version.refresh_from_db(fields=["content", "release", "pdf"])
    assert (version.content, version.release, bytes(version.pdf)) == frozen
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: first + timedelta(hours=2))
        assert not PATHOLOGY_CASES.filtered(reviewer, QUEUE).exists()

    with pytest.raises(PermissionDenied):
        set_preliminary_deadline(actor=reviewer, expected_number=1, hours=2, reason="Case meeting.")
    with pytest.raises(ValidationError, match="deadline changed"):
        set_preliminary_deadline(actor=sup, expected_number=0, hours=2)
    set_preliminary_deadline(actor=sup, expected_number=1, hours=None, reason="Alert paused.")
    assert list(
        PreliminaryReportDeadline.objects.order_by("number").values_list("hours", flat=True)
    ) == [1, None]
    assert AuditEvent.objects.filter(action="results.preliminary_deadline_changed").count() == 2
    dashboard = client.get(reverse("dashboard"))
    assert not any(
        row["key"] == "results.late_preliminary_reports" for row in dashboard.context["figures"]
    )


def test_a_released_report_showing_the_case_as_pending_leaves_the_case_alert(
    case, reviewed_order, reviewer, sup, releaser, accession, monkeypatch
):
    set_preliminary_deadline(actor=sup, expected_number=0, hours=1)
    version = release(releaser, accession).version
    assert dict(version.reported_orders.values_list("order_id", "state")) == {
        reviewed_order.pk: "reviewed",
        case.order_id: "pending",
    }
    with monkeypatch.context() as clock:
        clock.setattr(timezone, "now", lambda: case.first_recorded_at + timedelta(hours=2))
        assert list(PATHOLOGY_CASES.filtered(reviewer, QUEUE)) == [case.order]


def test_only_pathologist_members_take_or_are_given_a_case(body_order, sup, make_user):
    from results.pathology_assignments import ASSIGNEE

    admin = make_user("case-admin", "admin")
    shown = assignment_claim(admin, body_order, None)
    with pytest.raises(PermissionDenied):
        assign_case(actor=admin, order_id=body_order.pk, shown=shown, claim=True)
    shown = assignment_claim(sup, body_order, None)
    with pytest.raises(ValidationError, match=ASSIGNEE):
        assign_case(actor=sup, order_id=body_order.pk, shown=shown, pathologist_id=admin.pk)
    assert not body_order.case_assignments.exists()


def test_an_ordinary_body_result_clears_the_candidate_queue_and_keeps_past_assignment(
    client, body_order, pathologist, sup, tech
):
    from catalog.revisions import revision_components
    from results.tests.conftest import enter

    current = body_order
    assign_case(
        actor=sup,
        order_id=current.pk,
        shown=assignment_claim(sup, current, None),
        pathologist_id=pathologist.pk,
    )
    assert list(PATHOLOGY_CASES.filtered(pathologist, {"queue": "mine"})) == [current]
    component = revision_components(current.test_revision)[0]
    enter(tech, current, {component.code: "Supplied administrative record."})
    assert not PATHOLOGY_CASES.filtered(pathologist, {"queue": "mine"}).exists()
    client.force_login(pathologist)
    response = client.get(reverse("results:order", args=[current.pk]))
    assert response.status_code == 200 and response.context["assignment"].pathologist == pathologist
    assert not response.context["can_take_case"] and not response.context["can_assign"]


def test_signed_then_reopened_summary_refuses_the_original_assignment_claim(
    client, approved, reviewer, sup, tech
):
    from results.pathology_assignments import STALE

    cases.draft(tech, approved)
    current = approved.order
    current.refresh_from_db()
    seen = assignment_claim(sup, current, None)
    cases.sign(client, approved, reviewer)
    cases.draft(tech, approved, text="Revised supplied summary.", reason="Supplied correction.")
    current.refresh_from_db()
    assert (
        PATHOLOGY_CASES.filtered(reviewer, {"queue": "unassigned"}).filter(pk=current.pk).exists()
    )
    with pytest.raises(ValidationError, match=STALE):
        assign_case(actor=sup, order_id=current.pk, shown=seen, pathologist_id=reviewer.pk)


def test_form_retains_initial_assignee_choice_when_body_order_becomes_an_ordinary_result(
    client, body_order, sup, tech, pathologist
):
    from catalog.revisions import revision_components
    from results.pathology_assignments import CLOSED
    from results.tests.conftest import enter

    client.force_login(sup)
    address = reverse("results:case-assign", args=[body_order.pk])
    shown = client.get(address).context["form"]["shown"].value()
    component = revision_components(body_order.test_revision)[0]
    enter(tech, body_order, {component.code: "Supplied administrative record."})
    result = client.post(address, {"shown": shown, "pathologist": str(pathologist.pk)})
    assert result.status_code == 200 and CLOSED in result.content.decode()
    assert result.context["form"]["pathologist"].value() == str(pathologist.pk)
    assert not body_order.case_assignments.exists()


def test_cancelled_assignment_remains_in_history_after_specimen_type_correction(
    client, body_order, pathologist, sup, serum
):
    assignment = assign_case(
        actor=pathologist,
        order_id=body_order.pk,
        shown=assignment_claim(pathologist, body_order, None),
        claim=True,
    )
    cancel(sup, body_order)
    client.force_login(sup)
    address = reverse("results:order", args=[body_order.pk])
    assert client.get(address).context["assignment"] == assignment
    specimen = body_order.specimen
    specimen.refresh_from_db()
    correct_specimen(
        actor=sup,
        specimen_id=specimen.pk,
        expected_revision=specimen.revision,
        reason="Correcting the specimen type on a cancelled example.",
        specimen_type=serum.pk,
        type_shown=serum.name,
    )
    assert not PATHOLOGY_CASES.filtered(pathologist, {}).exists()
    for actor in (sup, pathologist):
        client.force_login(actor)
        response = client.get(address)
        assert response.status_code == 200 and response.context["assignment"] == assignment
        assert "Case assigned" in response.content.decode()
        assert "Assignment closed." in response.content.decode()
        assert not response.context["can_take_case"] and not response.context["can_assign"]
    assert body_order.case_assignments.get() == assignment


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("history", ["assignment", "deadline"])
def test_rollback_cannot_drop_either_assignment_or_deadline_history(
    history, body_order, pathologist, sup
):
    if history == "assignment":
        assign_case(
            actor=pathologist,
            order_id=body_order.pk,
            shown=assignment_claim(pathologist, body_order, None),
            claim=True,
        )
    else:
        set_preliminary_deadline(actor=sup, expected_number=0, hours=8)
        set_preliminary_deadline(actor=sup, expected_number=1, hours=None, reason="Alert paused.")
    models = (CaseAssignment, PreliminaryReportDeadline, AuditEvent)
    original = rows(*models)
    try:
        with pytest.raises(IntegrityError, match="Keep the saved case assignment"):
            migrate([("results", "0011_necropsy_cases")])
    finally:
        migrate()
    assert rows(*models) == original


def test_assigned_narrative_orders_keep_oldest_receipt_when_a_newer_order_is_stat(
    client, pathology, pathologist, tech, add, receive, rex
):
    latest = receive(animals=[rex])
    earlier = timezone.now() - timedelta(days=3)
    previous = receive(animals=[rex], received_at=earlier, collected_on=laboratory_date(earlier))

    def another_order(receipt, priority):
        specimen = add(
            accession_id=receipt.pk, subject=receipt.subjects.get().pk, decision="accepted"
        )
        return place(tech, specimen, pathology.test, priority=priority)[0]

    oldest = another_order(previous, "routine")
    urgent = another_order(latest, "stat")
    for order in (pathology, oldest, urgent):
        order.refresh_from_db()
        assign_case(
            actor=pathologist,
            order_id=order.pk,
            shown=assignment_claim(pathologist, order, None),
            claim=True,
        )
    client.force_login(pathologist)
    dashboard = client.get(reverse("dashboard"))
    mine = next(row for row in dashboard.context["figures"] if row["key"] == "results.your_cases")
    assert mine["count"] == 3 and mine["oldest_at"] == earlier
    assert list(client.get(mine["url"]).context["page_obj"]) == [urgent, oldest, pathology]
    stat = next(part for part in mine["parts"] if part["key"] == "stat")
    assert stat["count"] == 1 and list(client.get(stat["url"]).context["page_obj"]) == [urgent]
    assert "results.waiting_for_review" not in {row["key"] for row in dashboard.context["figures"]}
