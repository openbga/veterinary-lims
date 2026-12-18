"""Second verification of source and approval claims on the method register's HTML forms."""

import pytest
from django.db import transaction
from django.test import Client
from django.urls import reverse

from catalog import methods
from catalog.lab_tests import update_test
from catalog.method_models import MethodStatus
from core.models import AuditEvent
from core.page_docs import document_for_route

from . import method_helpers as helpers
from .test_independent_method_forms import FormControls, expire_and_submit
from .test_verify_method_forms import become_reader, commit_elsewhere

reg = helpers.reg
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("case", ["open-form", "restored-form", "still-reader"])
def test_method_create_refuses_a_newest_source_change_when_both_revisions_still_match(
    reg, client, case
):
    source = helpers.approved(reg, name="Original reading", procedure_ref="SYN-A")
    url = reverse("catalog:method-create", args=[reg.test.pk])
    client.force_login(reg.keeper)
    first = FormControls(client.get(url)).values
    assert first["copied_from"] == str(source.pk)
    assert first["copied_revision"] == str(source.revision)
    typed = {"summary": "Alternate reading of procedure SYN-A.", "reason": "Review of SYN-A."}
    posted = first | typed
    if case == "restored-form":
        expire_and_submit(client, reg.keeper, url, posted)

    def retire_a_later_draft():
        later = helpers.record(reg.keeper2, reg.test, name="Later reading", procedure_ref="SYN-B")
        helpers.add_evidence(reg.keeper2, later)
        retired = helpers.retire(
            reg.keeper2, later, reason="The alternate draft is no longer needed."
        )
        if case == "still-reader":
            become_reader(reg.keeper)
        return retired

    later = commit_elsewhere(retire_a_later_draft)
    source.refresh_from_db()
    assert (source.status, later.status) == (MethodStatus.APPROVED, MethodStatus.RETIRED)
    assert source.revision == later.revision == int(first["copied_revision"])
    if case == "restored-form":
        client.force_login(reg.keeper)
        posted = FormControls(client.get(url)).values
        for key in (*typed, "copied_from", "copied_revision", "procedure_ref"):
            assert posted[key] == (first | typed)[key]

    # A different keeper opens a fresh form without consuming or changing the first keeper's copy.
    colleague = Client()
    colleague.force_login(reg.keeper2)
    newest = FormControls(colleague.get(url)).values
    assert newest["copied_from"] == str(later.pk)
    assert newest["procedure_ref"] == "SYN-B"

    response = client.post(url, posted)
    assert (response.status_code, reg.test.methods.count()) == (200, 2)
    assert response.context["form"].errors
    assert all(FormControls(response).values[key] == value for key, value in typed.items())


@pytest.mark.parametrize(
    "missing", [("copied_from",), ("copied_revision",), ("copied_from", "copied_revision")]
)
def test_method_create_post_with_incomplete_source_keeps_typed_text(reg, client, missing):
    source = helpers.approved(reg)
    client.force_login(reg.keeper)
    url = reverse("catalog:method-create", args=[reg.test.pk])
    posted = FormControls(client.get(url)).values
    assert posted["copied_claim"] == f"{source.pk}:{source.revision}"
    for key in missing:
        del posted[key]
    posted["summary"] = "Draft wording to keep on screen."
    response = client.post(url, posted)
    assert (response.status_code, reg.test.methods.count()) == (200, 1)
    assert response.context["form"].errors
    assert FormControls(response).values["summary"] == posted["summary"]


def test_method_approval_recovers_original_predecessor_after_its_retirement(reg, client):
    predecessor = helpers.approved(reg)
    candidate = helpers.developing(reg)
    client.force_login(reg.approver)
    url = reverse("catalog:method-approve", args=[candidate.pk])
    original = FormControls(client.get(url)).values
    note = "Reviewed alongside the previous synthetic procedure."
    expire_and_submit(client, reg.approver, url, original | {"note": note})
    commit_elsewhere(lambda: helpers.retire(reg.keeper2, predecessor))
    client.force_login(reg.approver)
    recovered = FormControls(client.get(url)).values
    assert recovered["replaces_shown"] == original["replaces_shown"]
    assert recovered["expected_revision"] == original["expected_revision"]
    assert recovered["note"] == note
    response = client.post(url, recovered)
    candidate.refresh_from_db()
    assert (response.status_code, candidate.status) == (200, MethodStatus.DEVELOPMENT)
    assert response.context["form"].errors
    assert FormControls(response).values["note"] == note
    help_page = document_for_route("catalog:method-approve")
    guidance = " ".join(
        item["description"]
        for section in help_page["sections"]
        for item in section.get("items", [])
    )
    assert "the note is given back when you sign in again" in guidance
    assert "the method and the approved method it replaces as the page showed them" in guidance


@pytest.mark.parametrize("demoted", [False, True], ids=["still-keeper", "still-reader"])
def test_first_method_form_keeps_typing_when_another_keeper_records_the_first_method(
    reg, client, demoted
):
    client.force_login(reg.keeper)
    url = reverse("catalog:method-create", args=[reg.test.pk])
    first = FormControls(client.get(url)).values
    assert not first["copied_from"] and not first["copied_revision"]
    typed = {
        "name": "Draft first method",
        "procedure_ref": "SYN-FIRST",
        "summary": "Draft for a test without a recorded method.",
    }

    def record_first_method():
        method = helpers.record(reg.keeper2, reg.test, name="Colleague's first method")
        if demoted:
            become_reader(reg.keeper)
        return method

    actual = commit_elsewhere(record_first_method)
    assert client.get(reverse("catalog:method-detail", args=[actual.pk])).status_code == 200
    response = client.post(url, first | typed)
    assert (response.status_code, reg.test.methods.count()) == (200, 1)
    assert response.context["form"].errors
    assert all(FormControls(response).values[key] == value for key, value in typed.items())


@pytest.mark.parametrize("decision", ["retired", "approved"])
def test_the_first_method_is_checked_again_after_the_form_validates(
    reg, client, monkeypatch, decision
):
    """A colleague commits after the page checks its blank source but before the test lock."""
    client.force_login(reg.keeper)
    url = reverse("catalog:method-create", args=[reg.test.pk])
    form = FormControls(client.get(url)).values
    assert not form["copied_from"] and not form["copied_revision"]
    typed = {
        "name": "Intended first record",
        "procedure_ref": "SYN-A",
        "summary": "Synthetic example.",
        "reason": "Review the first record.",
    }
    record = methods.record_method

    def colleague():
        with transaction.atomic():
            method = record(
                actor=reg.keeper2,
                test_id=reg.test.pk,
                name="Earlier record",
                procedure_ref="SYN-B",
            )
            if decision == "retired":
                return helpers.retire(reg.keeper2, method)
            helpers.add_evidence(reg.keeper2, method)
            return helpers.approve(reg.approver, method)

    def after_validation(**kwargs):
        assert kwargs["copied_from"] is None
        assert commit_elsewhere(colleague).status == decision
        return record(**kwargs)

    monkeypatch.setattr(methods, "record_method", after_validation)
    response = client.post(url, form | typed)
    assert response.status_code == 200 and response.context["form"].errors
    assert all(FormControls(response).values[key] == value for key, value in typed.items())
    assert reg.test.methods.get().status == decision
    assert not AuditEvent.objects.filter(actor=reg.keeper, action="method.recorded").exists()
    # A service call that never claimed to be the first can still record the next method.
    later = record(actor=reg.keeper, test_id=reg.test.pk, name="Next record", procedure_ref="SYN-C")
    assert later.version == 2 and later.is_development


@pytest.mark.parametrize("when", ["open", "recovered", "after-validation"])
def test_approval_requires_review_again_after_a_test_edit(reg, client, monkeypatch, when):
    candidate = helpers.developing(reg)
    url = reverse("catalog:method-approve", args=[candidate.pk])
    client.force_login(reg.approver)
    original = FormControls(client.get(url)).values
    note = "Review of the original test name."
    posted = original | {"note": note}

    def rename():
        return update_test(
            actor=reg.keeper,
            test_id=reg.test.pk,
            expected_revision=reg.test.revision,
            name="New synthetic test name",
            reason="Correct the synthetic test label.",
        )

    if when == "recovered":
        expire_and_submit(client, reg.approver, url, posted)
        commit_elsewhere(rename)
        client.force_login(reg.approver)
        posted = FormControls(client.get(url)).values
        assert posted["note"] == note
        assert posted["test_revision_shown"] == original["test_revision_shown"]
    elif when == "after-validation":
        approve = methods.approve_method

        def after_validation(**kwargs):
            commit_elsewhere(rename)
            return approve(**kwargs)

        monkeypatch.setattr(methods, "approve_method", after_validation)
    else:
        commit_elsewhere(rename)

    response = client.post(url, posted)
    assert response.status_code == 200 and response.context["form"].errors
    assert methods.APPROVAL_TEST_CHANGED in response.context["form"].non_field_errors()
    assert "New synthetic test name" in response.content.decode()
    redrawn = FormControls(response).values
    assert redrawn["note"] == note
    assert redrawn["test_revision_shown"] != original["test_revision_shown"]
    candidate.refresh_from_db()
    assert candidate.is_development
    assert not AuditEvent.objects.filter(action="method.approved").exists()
    if when != "after-validation":
        assert client.post(url, redrawn).status_code == 302
        candidate.refresh_from_db()
        assert candidate.is_approved


@pytest.mark.parametrize("value", ["", "wrong", "0"])
def test_approval_refuses_a_missing_or_invalid_test_revision(reg, client, value):
    candidate = helpers.developing(reg)
    url = reverse("catalog:method-approve", args=[candidate.pk])
    client.force_login(reg.approver)
    original = FormControls(client.get(url)).values
    submitted = original | {"test_revision_shown": value, "note": "Review before proceeding."}
    response = client.post(url, submitted)
    assert response.status_code == 200 and response.context["form"].errors
    assert FormControls(response).values["note"] == submitted["note"]
    candidate.refresh_from_db()
    assert candidate.is_development
