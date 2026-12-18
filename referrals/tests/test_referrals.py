import json
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.urls import reverse

from accessions.days import laboratory_today
from accessions.order_models import OrderStatus
from accessions.tests.order_fixtures import cancel
from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from attachments.selectors import files_of
from attachments.services import attach, withdraw_attachment
from authorizations.tests.helpers import authorize
from core.models import AccessRecord, AuditEvent
from referrals.models import Laboratory, Referral, ResultSource, ReviewSource
from referrals.services import save_laboratory, withdraw_report
from reports.content import read_accession
from reports.tests.conftest import finish, pdf_text, release
from reports.tests.test_amendments import amend
from results.tests.conftest import complete, enter, grant_review, review

from .conftest import DATA, NAME, NUMBER, TRACKING, assign, receive_file, ship, shown_now

pytestmark = pytest.mark.django_db

VALUE = {"RESULT": "Synthetic reading"}


def edit(actor, lab, **kwargs):
    return save_laboratory(
        actor=actor,
        laboratory_id=lab.pk,
        expected_revision=lab.revision,
        name=kwargs.pop("name", lab.name),
        deadline_days=kwargs.pop("deadline_days", lab.deadline_days),
        is_active=kwargs.pop("is_active", lab.is_active),
        reason=kwargs.pop("reason", "Register updated"),
        **kwargs,
    )


def withdraw(actor, order, row, **kwargs):
    return withdraw_report(
        actor=actor,
        order_id=order.pk,
        source_id=row.pk,
        reason="Wrong file",
        shown=kwargs.pop("shown", shown_now(order)),
        **kwargs,
    )


def test_laboratory_identity_retirement_and_deadlines(cs, sup, outside, second, order):
    assert outside.code == "EXAMPLE" and outside.deadline_days is None
    for days in (-1, True, 1.2, "2", 32768):
        with pytest.raises(ValidationError):
            edit(sup, outside, deadline_days=days)
    with pytest.raises(PermissionDenied):
        edit(cs, outside, is_active=False)
    with pytest.raises(ValidationError):
        edit(sup, outside, deadline_days=2, reason="  ")
    with pytest.raises(ValidationError):
        edit(sup, outside, code="CHANGE")
    with pytest.raises(ValidationError):
        save_laboratory(actor=sup, code="OTHER", name=NAME.upper(), deadline_days=2)
    row = assign(cs, second, outside)
    new = edit(sup, outside, deadline_days=0, is_active=False, name="New name")
    with pytest.raises(ValidationError, match="changed"):
        edit(sup, outside, deadline_days=1)
    with pytest.raises(ValidationError):
        assign(cs, order, new)
    # Already assigned orders can still be shipped and received under the frozen name.
    assert ship(cs, second).laboratory_name == row.laboratory_name == NAME
    assert receive_file(cs, second).laboratory == new
    assert edit(sup, new, is_active=True).code == "EXAMPLE"


def test_scope_revision_and_cancellation(cs, sup, tech, outside, second, order, clinic, make_user):
    portal = make_user("customer", client=clinic)
    for actor in (tech, portal, make_user("none"), make_user("billing", "billing")):
        with pytest.raises(PermissionDenied):
            assign(actor, order, outside)
    with pytest.raises(ValidationError):
        assign(cs, second, outside, shown=shown_now(order))
    with pytest.raises(ValidationError):
        ship(cs, second)
    with pytest.raises(ValidationError):
        receive_file(cs, second)
    old = shown_now(second)
    assign(cs, second, outside)
    with pytest.raises(ValidationError, match="changed"):
        ship(cs, second, shown=old)
    cs.groups.clear()
    with pytest.raises(PermissionDenied):
        ship(cs, second)
    cancel(sup, second)
    with pytest.raises(ValidationError, match="cancelled"):
        ship(sup, second)
    assert Referral.objects.count() == 1


def test_shipping_return_and_audit_are_atomic(cs, second, assigned):
    for values in [
        {"tracking_number": "\t"},
        {"shipped_on": laboratory_today() + timedelta(days=1)},
        {"shipped_on": laboratory_today() - timedelta(days=2)},
    ]:
        with pytest.raises(ValidationError):
            ship(cs, second, **values)
    first = ship(cs, second)
    with pytest.raises(ValidationError):
        ship(cs, second, tracking_number="Corrected")
    fixed = ship(cs, second, tracking_number="Corrected", reason="Typo")
    assert first.tracking_number == TRACKING and fixed.number == first.number + 1
    for values in [
        {"confirmed": 1},
        {"confirmed": False},
        {"outside_accession": "\u2003"},
        {"files": []},
        {"files": [inspect_bytes("copy.txt", DATA)] * 2},
        {"received_on": laboratory_today() - timedelta(days=1)},
        {"received_on": laboratory_today() + timedelta(days=1)},
        {"files": [replace(inspect_bytes("copy.txt", DATA), data=b"<html>invalid")]},
    ]:
        with pytest.raises(ValidationError):
            receive_file(cs, second, **values)
    with (
        patch("referrals.services.record_event", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        receive_file(cs, second)
    assert not Attachment.objects.exists()
    assert not AuditEvent.objects.filter(action="attachment.added").exists()
    assert Referral.objects.first() == fixed
    receipt = receive_file(cs, second)
    events = AuditEvent.objects.filter(action="referral.received", actor=cs)
    assert events.get().after["attachment"] == files_of(receipt).get().pk
    assert NUMBER not in str(events.get().after)


def test_original_order_review_and_release(
    cs, sup, tech, reviewer, accession, second, assigned, outside, serology
):
    with pytest.raises(ValidationError, match="report"):
        enter(tech, second, VALUE)
    ship(cs, second)
    second.refresh_from_db()
    old = second.revision
    source = receive_file(cs, second)
    with pytest.raises(ValidationError, match="changed"):
        enter(tech, second, VALUE, expected_revision=old)
    enter(tech, second, VALUE)
    assert ResultSource.objects.get().source == source
    assert NAME not in str(read_accession(accession.pk).content)
    complete(tech, second)
    # The entrant holds a review grant too, so only independence refuses the review.
    authorize(sup, grant_review(tech), serology, action="review")
    with pytest.raises(ValidationError, match="someone else"):
        review(tech, second)
    accepted = review(reviewer, second).review
    assert ReviewSource.objects.get(review=accepted).source == source
    with pytest.raises(ValidationError, match="locked"):
        withdraw(sup, second, source)
    edit(sup, outside, name="Later name", is_active=False)
    released = release(reviewer, accession).version
    assert released.is_final
    test = json.loads(released.content)["specimens"][0]["tests"][0]
    assert test["performing_laboratory"] == NAME
    text = " ".join(pdf_text(released.pdf))
    assert f"Performed by {NAME}" in text
    for private in (TRACKING, NUMBER, "Later name", "sample-source.txt", DATA.decode()):
        assert private not in text and private not in released.content


def test_withdrawal_and_replacement(client, make_user, clinic, cs, sup, tech, second, received):
    file = files_of(received).get()
    url = reverse("attachments:download", args=[file.pk])
    portal = make_user("portal", client=clinic)
    client.force_login(portal)
    assert client.get(url).status_code == 404
    client.force_login(tech)
    assert client.get(url).content == DATA
    assert AccessRecord.objects.filter(account=tech, kind="file", object_id=str(file.pk)).exists()
    with pytest.raises(PermissionDenied):
        withdraw_attachment(actor=sup, attachment_id=file.pk, reason="Test")
    with pytest.raises(PermissionDenied):
        attach(actor=cs, owner=received, files=[inspect_bytes("copy.txt", DATA)])
    with pytest.raises(PermissionDenied):
        withdraw(cs, second, received)
    withdraw(sup, second, received)
    assert client.get(url).status_code == 403
    client.force_login(sup)
    assert client.get(url).content == DATA
    with pytest.raises(ValidationError, match="withdrawn"):
        enter(tech, second, VALUE)
    new = receive_file(cs, second, reason="Replace unreadable original")
    assert files_of(new).get().pk != file.pk
    enter(tech, second, VALUE)
    assert ResultSource.objects.get().source == new


def test_replace_before_review_reopens_completion_and_stales_review(
    cs, tech, second, received, reviewer
):
    enter(tech, second, VALUE)
    old = complete(tech, second).revision
    with pytest.raises(ValidationError):
        receive_file(cs, second, reason="No change")
    newer = receive_file(cs, second, b"Corrected copy", reason="New source")
    second.refresh_from_db()
    assert second.status == OrderStatus.IN_PROGRESS
    with pytest.raises(ValidationError, match="changed"):
        review(reviewer, second, expected_revision=old)
    with pytest.raises(ValidationError, match="Check the saved"):
        complete(tech, second)
    with pytest.raises(ValidationError, match="why"):
        enter(tech, second, VALUE)
    enter(tech, second, VALUE, reason="Confirmed against the replacement")
    assert list(
        ResultSource.objects.order_by("revision_id").values_list("source_id", flat=True)
    ) == [received.pk, newer.pk]
    complete(tech, second)
    review(reviewer, second)


def test_source_only_amendment_retains_both_copies(
    cs, sup, tech, reviewer, second, received, accession
):
    finish(second, tech, reviewer, values=VALUE)
    original = release(reviewer, accession).version
    old_bytes = bytes(original.pdf)
    lab = save_laboratory(actor=sup, code="OTHER", name="Other Example Laboratory", deadline_days=3)
    amend(sup, accession, second.results.get())
    new = receive_file(
        cs,
        second,
        b"Replacement",
        reason="Correct the credited laboratory",
        laboratory_id=lab.pk,
        laboratory_revision=lab.revision,
    )
    with pytest.raises(ValidationError):
        complete(tech, second)
    enter(tech, second, VALUE, reason="Checked identical result on the corrected copy")
    complete(tech, second)
    review(reviewer, second)
    amended = release(reviewer, accession).version
    original.refresh_from_db()
    assert NAME in original.content and lab.name not in original.content
    assert lab.name in amended.content and NAME not in amended.content
    assert bytes(original.pdf) == old_bytes
    assert set(ReviewSource.objects.values_list("source_id", flat=True)) == {new.pk, received.pk}


def test_history_stays_fixed(tech, reviewer, received, second, outside):
    finish(second, tech, reviewer, values=VALUE)
    for operation in (
        lambda: Laboratory.objects.update(code="ALTERED"),
        lambda: Referral.objects.update(outside_accession="ALTERED"),
        lambda: ResultSource.objects.update(source=received),
        lambda: ReviewSource.objects.all().delete(),
    ):
        with pytest.raises(DatabaseError), transaction.atomic():
            operation()
