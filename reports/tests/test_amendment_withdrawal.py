"""A supervisor withdraws an amendment opened in error, before anything is corrected under it."""

import json
from functools import partial

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.urls import reverse

from accessions.order_models import OrderStatus
from accessions.services import correct_accession
from accessions.tests.test_order_concurrency import race
from core.models import AuditEvent
from reports import amendments
from reports.models import Amendment, AmendmentWithdrawal, ReportVersion
from reports.tests.conftest import release
from reports.tests.test_amendments import REASON, amend, line
from reports.tests.test_database import refused, row_of
from reports.tests.test_portal import portal_account
from results.models import Result
from results.review_selectors import reviewed_by
from results.selectors import order_history
from results.tests.conftest import complete, enter, review

WITHDRAWN = "Opened on the wrong accession; the released results are correct."
INSERT = (
    "INSERT INTO reports_amendmentwithdrawal (amendment_id, withdrawn_by_id, withdrawn_at, reason) "
    "VALUES (%s, %s, now(), 'Opened in error')"
)


@pytest.fixture
def original(accession, reviewed_order, releaser):
    return release(releaser, accession).version


def withdraw(actor, accession, instruction, reason=WITHDRAWN):
    return amendments.withdraw_amendment(
        actor=actor, accession_id=accession.pk, amendment_id=instruction.pk, reason=reason
    )


def status_of(order):
    order.refresh_from_db()
    return order.status


class Checked(Exception):
    """Rolls back the savepoint in which the deferred checks ran."""


def immediate():
    """Run every pending deferred check now, as a commit would. A failing check raises. The
    savepoint is then rolled back, which restores the deferred mode for the rest of the test:
    later statements, such as a new result before its revision, are checked at commit again."""
    with pytest.raises(Checked), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        raise Checked


def test_withdraw_an_amendment_opened_in_error_then_release_new_work_and_correct_details(
    client, second, original, accession, reviewed_order, tech, sup, releaser, cs
):
    order = reviewed_order
    stored = row_of(original)
    accepted = reviewed_by([order])[order.pk]
    instruction = amend(sup, accession, line(order))
    accession.refresh_from_db()
    with pytest.raises(ValidationError, match="amendment is open"):
        correct_accession(
            actor=cs,
            accession_id=accession.pk,
            expected_revision=accession.revision,
            reason="Desk correction",
            client_reference="Held",
        )
    order.refresh_from_db()
    reopened_at = order.revision

    withdrawal = withdraw(sup, accession, instruction)
    immediate()

    assert (withdrawal.amendment, withdrawal.withdrawn_by, withdrawal.reason) == (
        instruction,
        sup,
        WITHDRAWN,
    )
    assert Amendment.objects.get().reason == REASON
    order.refresh_from_db()
    assert order.status == OrderStatus.REVIEWED and order.revision == reopened_at + 1
    assert reviewed_by([order]) == {order.pk: accepted}
    assert order.reviews.count() == 1
    assert amendments.open_instruction(accession.pk) is None
    assert amendments.correction_of(order.pk) is None
    assert ReportVersion.objects.get() == original and row_of(original) == stored
    assert AuditEvent.objects.get(action="amendment.withdrawn").reason == WITHDRAWN
    event = AuditEvent.objects.get(action="orderedtest.amendment_withdrawn")
    assert event.reason == WITHDRAWN and event.after["report"] == original.code
    history = [e for e in order_history(order) if e.title == "Amendment withdrawn"]
    assert [(e.actor, e.reason) for e in history] == [(sup, WITHDRAWN)]
    assert original.code in history[0].detail
    client.force_login(releaser)
    html = client.get(reverse("results:order", args=[order.pk])).content.decode()
    assert "Amendment withdrawn" in html and WITHDRAWN in html
    html = client.get(reverse("accessions:detail", args=[accession.pk])).content.decode()
    assert "Withdrawn amendments" in html and WITHDRAWN in html
    assert reverse("reports:amend-withdraw", args=[accession.pk]) not in html

    # Another amendment can be opened on the same version again.
    assert amendments.proposal(accession.pk) is not None
    enter(tech, second, {"RESULT": "Synthetic titre"})
    complete(tech, second)
    review(releaser, second)
    final = release(releaser, accession).version
    assert final.number == 2 and final.is_final and final.amendment_id is None
    assert "amendment" not in json.loads(final.content)
    assert final.reported_orders.get(order=order).review_id == accepted.pk
    accession.refresh_from_db()
    correct_accession(
        actor=cs,
        accession_id=accession.pk,
        expected_revision=accession.revision,
        reason="Desk correction",
        client_reference="Corrected at the desk",
    )
    again = amend(sup, accession, line(order))
    assert again.base == final and again != instruction


@pytest.mark.parametrize("correction", ["result", "reverted", "details"])
def test_withdrawal_is_refused_once_something_was_corrected(
    client, correction, original, accession, reviewed_order, tech, sup
):
    order = reviewed_order
    if correction == "details":
        instruction = amend(sup, accession, details={"client_reference": "Corrected reference"})
    else:
        instruction = amend(sup, accession, line(order))
        enter(tech, order, {"ALB": "32.0"}, reason="Transposed digits")
        if correction == "reverted":
            enter(tech, order, {"ALB": "31.5"}, reason="Back to the worksheet value")
    assert amendments.withdrawal_refusal(instruction) == amendments.CORRECTED
    with pytest.raises(ValidationError, match="release it instead"):
        withdraw(sup, accession, instruction)
    assert not AmendmentWithdrawal.objects.exists()
    assert amendments.open_instruction(accession.pk) == instruction
    client.force_login(sup)
    detail = reverse("accessions:detail", args=[accession.pk])
    url = reverse("reports:amend-withdraw", args=[accession.pk])
    assert url not in client.get(detail).content.decode()
    response = client.get(url, follow=True)
    assert response.redirect_chain[-1][0].startswith(detail)
    assert amendments.CORRECTED in response.content.decode()
    response = client.post(url, {"amendment": instruction.pk, "reason": WITHDRAWN}, follow=True)
    assert amendments.CORRECTED in response.content.decode()
    assert not AmendmentWithdrawal.objects.exists()


def test_only_supervisors_withdraw(
    client, original, accession, reviewed_order, tech, releaser, cs, sup, make_user, clinic
):
    instruction = amend(sup, accession, line(reviewed_order))
    detail = reverse("accessions:detail", args=[accession.pk])
    url = reverse("reports:amend-withdraw", args=[accession.pk])
    portal = portal_account(make_user, "p-withdraw", clinic, whole=True)
    for actor in (tech, releaser, cs, portal):
        with pytest.raises(PermissionDenied):
            withdraw(actor, accession, instruction)
        client.force_login(actor)
        assert client.get(url).status_code == 403
        data = {"amendment": instruction.pk, "reason": WITHDRAWN}
        assert client.post(url, data).status_code == 403
        if actor != portal:
            assert url not in client.get(detail).content.decode()
    assert not AmendmentWithdrawal.objects.exists()

    client.force_login(sup)
    assert url in client.get(detail).content.decode()
    page = client.get(url)
    assert page.status_code == 200 and REASON in page.content.decode()
    blank = client.post(url, {"amendment": instruction.pk, "reason": "  "})
    assert blank.status_code == 200 and not AmendmentWithdrawal.objects.exists()
    done = client.post(url, {"amendment": instruction.pk, "reason": WITHDRAWN})
    assert done.status_code == 302 and done.url.startswith(detail)
    assert AmendmentWithdrawal.objects.get().withdrawn_by == sup
    with pytest.raises(ValidationError, match="no longer open"):
        withdraw(sup, accession, instruction)

    again = amend(sup, accession, line(reviewed_order))
    sup.groups.clear()
    with pytest.raises(PermissionDenied):
        withdraw(sup, accession, again)
    assert client.get(url).status_code == 403


def test_a_stale_withdrawal_names_an_amendment_no_longer_open(
    client, original, accession, reviewed_order, sup
):
    first = amend(sup, accession, line(reviewed_order))
    client.force_login(sup)
    url = reverse("reports:amend-withdraw", args=[accession.pk])
    stale = {"amendment": first.pk, "reason": WITHDRAWN}
    withdraw(sup, accession, first)
    second = amend(sup, accession, line(reviewed_order))
    assert second.base == first.base == original
    for amendment_id in (first.pk, -1):
        with pytest.raises(ValidationError, match="no longer open"):
            amendments.withdraw_amendment(
                actor=sup, accession_id=accession.pk, amendment_id=amendment_id, reason=WITHDRAWN
            )
    response = client.post(url, stale, follow=True)
    assert amendments.NOT_OPEN in response.content.decode()
    assert amendments.open_instruction(accession.pk) == second
    assert AmendmentWithdrawal.objects.count() == 1
    withdraw(sup, accession, second)
    immediate()
    assert not amendments.open_instruction(accession.pk)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("first", ["correction", "withdrawal"])
def test_concurrent_withdrawal_and_correction_are_serialized(
    first, original, accession, reviewed_order, tech, sup
):
    order = reviewed_order
    instruction = amend(sup, accession, line(order))
    order.refresh_from_db()
    correction = partial(
        enter, tech, order, {"ALB": "32.0"}, reason=REASON, expected_revision=order.revision
    )
    withdrawal = partial(withdraw, sup, accession, instruction)
    result = line(order)
    if first == "correction":
        saved, refusal = race(correction, withdrawal)
        assert saved and isinstance(refusal, ValidationError)
        assert amendments.CORRECTED in refusal.messages
        assert not AmendmentWithdrawal.objects.exists()
        assert status_of(order) == OrderStatus.IN_PROGRESS
        assert Result.objects.get(pk=result.pk).revision == 2
    else:
        done, refusal = race(withdrawal, correction)
        assert isinstance(done, AmendmentWithdrawal) and isinstance(refusal, ValidationError)
        assert status_of(order) == OrderStatus.REVIEWED
        assert Result.objects.get(pk=result.pk).revision == 1


def test_database_keeps_withdrawals_and_refuses_closing_a_corrected_amendment(
    original, accession, reviewed_order, tech, sup
):
    order = reviewed_order
    reopen = "UPDATE accessions_orderedtest SET status = %s, revision = revision + 1 WHERE id = %s"
    instruction = amend(sup, accession, line(order))
    refused(reopen, ["reviewed", order.pk], match="Correct a selected result")
    refused(INSERT, [instruction.pk, sup.pk], match="returns each reopened order")
    withdrawal = withdraw(sup, accession, instruction)
    immediate()
    refused(INSERT, [instruction.pk, sup.pk], match="Only an open amendment")
    for sql in (
        "UPDATE reports_amendmentwithdrawal SET reason = 'different' WHERE id = %s",
        "DELETE FROM reports_amendmentwithdrawal WHERE id = %s",
    ):
        refused(sql, [withdrawal.pk], match="kept as recorded")
    refused(reopen, ["in_progress", order.pk], match="unless reopened")

    corrected = amend(sup, accession, line(order))
    enter(tech, order, {"ALB": "32.0"}, reason="Transposed digits")
    refused(INSERT, [corrected.pk, sup.pk], match="release it instead")
    refused(reopen, ["reviewed", order.pk], match="reviewed only by a review")
    immediate()
    assert AmendmentWithdrawal.objects.get() == withdrawal
    assert amendments.open_instruction(accession.pk) == corrected
