"""The method register's services (catalog.methods): recording, evidence, approval, retirement,
corrections, and the ordering question."""

from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from catalog import methods
from catalog.intervals import today
from catalog.lab_tests import create_test
from catalog.method_models import Method, MethodStatus
from catalog.models import TestRevision


@pytest.fixture
def approver(make_user):
    return make_user("approver", "pathologist", first_name="Pat", last_name="Approver")


@pytest.fixture
def lab_test(keeper, serology, serum):
    return create_test(
        actor=keeper, code="TSTA", name="Synthetic test A", section=serology, specimen_types=[serum]
    )


def record(keeper, test, **extra):
    values = {"name": "Synthetic method A", "procedure_ref": "SOP-SER-001 rev 2", **extra}
    return methods.record_method(actor=keeper, test_id=test.pk, **values)


def evidence(keeper, method, **extra):
    method.refresh_from_db()
    values = {
        "kind": "verification",
        "title": "Synthetic verification report",
        "report_ref": "VR-2026-04 rev 1",
        "completed_on": today() - timedelta(days=3),
        "statement": "The synthetic record met the stated criteria.",
        **extra,
    }
    return methods.record_evidence(
        actor=keeper, method_id=method.pk, expected_revision=method.revision, **values
    )


def approve(actor, method, replaces=None):
    method.refresh_from_db()
    return methods.approve_method(
        actor=actor, method_id=method.pk, expected_revision=method.revision, replaces_shown=replaces
    )


def ask(test, day=None):
    with transaction.atomic():
        return methods.orderable(test, day=day)


@pytest.mark.django_db
def test_a_method_is_recorded_in_development_and_approved_by_someone_else(
    keeper, approver, lab_test
):
    method = record(keeper, lab_test)
    assert method.status == MethodStatus.DEVELOPMENT and method.version == 1
    assert not ask(lab_test).allowed
    with pytest.raises(ValidationError, match="evidence"):
        approve(approver, method)
    evidence(keeper, method)
    with pytest.raises(PermissionDenied, match="another supervisor"):
        approve(keeper, method)
    approved = approve(approver, method)
    assert approved.status == MethodStatus.APPROVED
    assert approved.approved_by == approver and approved.approved_on == today()
    lab_test.refresh_from_db()
    assert lab_test.current_revision.method_id == method.pk
    answer = ask(lab_test)
    assert answer.allowed and answer.method.pk == method.pk
    assert not ask(lab_test, today() - timedelta(days=1)).allowed


@pytest.mark.django_db
def test_a_new_method_replaces_the_approved_one_and_retiring_refuses_orders(
    keeper, approver, lab_test
):
    first = record(keeper, lab_test)
    evidence(keeper, first)
    approve(approver, first)
    second = record(keeper, lab_test, name="Synthetic method B")
    evidence(keeper, second)
    with pytest.raises(ValidationError, match="changed while this page"):
        approve(approver, second, replaces=None)
    approve(approver, second, replaces=first.pk)
    first.refresh_from_db()
    assert first.status == MethodStatus.RETIRED and first.approved_by == approver
    assert TestRevision.objects.filter(test=lab_test).count() == 3
    second.refresh_from_db()
    methods.retire_method(
        actor=keeper,
        method_id=second.pk,
        expected_revision=second.revision,
        reason="Synthetic retirement",
    )
    answer = ask(lab_test)
    assert not answer.allowed and "retired" in answer.reason
    assert Method.objects.filter(test=lab_test).count() == 2


@pytest.mark.django_db
def test_a_test_without_a_method_is_refused_even_with_the_obsolete_setting(lab_test, settings):
    assert "none has been recorded" in ask(lab_test).reason
    settings.ORDER_TESTS_WITHOUT_METHOD = True
    assert not ask(lab_test).allowed


@pytest.mark.django_db
def test_an_approved_method_is_corrected_with_a_reason(keeper, approver, lab_test):
    method = record(keeper, lab_test)
    evidence(keeper, method)
    approve(approver, method)
    method.refresh_from_db()
    with pytest.raises(ValidationError, match="Only a method in development"):
        methods.update_method(
            actor=keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="typo",
            name="X",
        )
    corrected = methods.correct_method(
        actor=keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Typo in the procedure number",
        procedure_ref="SOP-SER-001 rev 3",
    )
    correction = corrected.corrections.get()
    assert correction.before == {"procedure_ref": "SOP-SER-001 rev 2"}
    assert corrected.approved_by == approver
