"""The method register against concurrent changes, with real PostgreSQL connections: an approval
against an edit, a retirement against the ordering question, an evidence withdrawal against an
approval, two approvals of one test, and the isolation refusal. Every change holds the test first
(catalog.methods, lock order steps 2 and 2a), so each pair is serialized and the second decides from
what the first committed. Synthetic data only."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction

from catalog import methods
from catalog.intervals import today
from catalog.lab_tests import create_test
from catalog.method_models import Method, MethodEvidence
from catalog.models import TestRevision
from core.models import AuditEvent

from . import method_helpers as helpers
from .method_helpers import (
    Holder,
    add_evidence,
    approved,
    ask,
    blocked,
    db_today,
    developing,
    other_thread,
    raw,
    raw_evidence,
    raw_method,
    record,
)

reg = helpers.reg
pytestmark = pytest.mark.django_db(transaction=True)

STALE = "This method changed"
ROUNDS = 6


def a_test(reg, n):
    """Another test of the laboratory, for a round of a race."""
    base = reg.test
    return create_test(
        actor=reg.keeper,
        code=f"RACE{n}",
        name=f"Race test {n}",
        section=base.section,
        specimen_types=list(base.specimen_types.all()),
    )


def race(first, second):
    """Run two functions at once on their own connections, released together; each outcome is the
    value returned or the exception raised."""
    start = threading.Barrier(2)

    def run(function):
        start.wait(15)
        try:
            return function()
        except (ValidationError, PermissionDenied, IntegrityError) as refused:
            return refused

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [other_thread(pool, lambda f=f: run(f)) for f in (first, second)]
        return [future.result(60) for future in futures]


def approve_call(actor, method, revision=None, replaces=None):
    return lambda: methods.approve_method(
        actor=actor,
        method_id=method.pk,
        expected_revision=method.revision if revision is None else revision,
        replaces_shown=replaces,
    )


def edit_call(actor, method, revision=None, name="Edited name"):
    return lambda: methods.update_method(
        actor=actor,
        method_id=method.pk,
        expected_revision=method.revision if revision is None else revision,
        reason="Edited",
        name=name,
    )


def withdraw_call(actor, evidence, revision):
    return lambda: methods.withdraw_evidence(
        actor=actor, evidence_id=evidence.pk, expected_revision=revision, reason="Wrong report"
    )


def retire_call(actor, method):
    return lambda: methods.retire_method(
        actor=actor, method_id=method.pk, expected_revision=method.revision, reason="Retired"
    )


def approvals(method):
    return AuditEvent.objects.filter(
        action="method.approved", object_type="catalog.method", object_id=str(method.pk)
    ).count()


# 5a. An approval against an edit ---------------------------------------------------------------


def test_an_approval_waits_for_an_edit_and_is_refused_as_stale(reg):
    method = developing(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        editing = other_thread(pool, holder(edit_call(reg.keeper, method)))
        assert holder.held.wait(15)
        approving = other_thread(pool, approve_call(reg.approver, method))
        assert blocked(approving)  # one waits for the other
        holder.release()
        editing.result(15)
        with pytest.raises(ValidationError, match=STALE):
            approving.result(30)
    after = Method.objects.get(pk=method.pk)
    assert after.status == "development" and after.name == "Edited name"
    assert after.revision == method.revision + 1 and not approvals(method)


def test_an_edit_waits_for_an_approval_and_is_refused_as_stale(reg):
    method = developing(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        approving = other_thread(pool, holder(approve_call(reg.approver, method)))
        assert holder.held.wait(15)
        editing = other_thread(pool, edit_call(reg.keeper, method))
        assert blocked(editing)
        holder.release()
        approving.result(15)
        with pytest.raises(ValidationError, match=STALE):
            editing.result(30)
    after = Method.objects.get(pk=method.pk)
    assert after.status == "approved" and after.name == method.name and approvals(method) == 1


def test_an_approval_decides_from_what_the_edit_committed(reg):
    """The approver is the one who edits: whoever changed a method in development is one of its
    authors. An approval started against the revision the edit makes, waiting for it, reads the
    authors after the wait and refuses."""
    method = developing(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        editing = other_thread(pool, holder(edit_call(reg.keeper2, method)))
        assert holder.held.wait(15)
        approving = other_thread(
            pool, approve_call(reg.keeper2, method, revision=method.revision + 1)
        )
        assert blocked(approving)
        holder.release()
        editing.result(15)
        with pytest.raises(PermissionDenied, match="another supervisor or pathologist"):
            approving.result(30)
    assert Method.objects.get(pk=method.pk).status == "development"


def test_an_approval_and_an_edit_at_once_leave_one_winner(reg):
    for n in range(ROUNDS):
        method = developing(reg, a_test(reg, n))
        approving, editing = race(approve_call(reg.approver, method), edit_call(reg.keeper, method))
        after = Method.objects.get(pk=method.pk)
        if after.status == "approved":
            assert isinstance(editing, ValidationError) and STALE in str(editing)
            assert after.name == method.name and after.revision == method.revision + 1
        else:
            assert isinstance(approving, ValidationError) and STALE in str(approving)
            assert after.status == "development" and after.name == "Edited name"
            assert after.revision == method.revision + 1
        assert approvals(method) == (after.status == "approved")


# 5b. A retirement against the ordering question -----------------------------------------------


def test_a_retirement_waits_while_the_ordering_question_holds_its_locks(reg):
    method = approved(reg)
    asking = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ordering = other_thread(pool, asking(lambda: methods.orderable(reg.test)))
        assert asking.held.wait(15)
        retiring = other_thread(pool, retire_call(reg.keeper, method))
        assert blocked(retiring)  # the order's transaction holds the method
        asking.release()
        answer = ordering.result(15)
        assert answer.allowed and answer.method.pk == method.pk  # decided before the retirement
        retiring.result(30)
    assert Method.objects.get(pk=method.pk).status == "retired"
    later = ask(reg.test)
    assert not later.allowed and "retired" in later.reason


def test_a_replacement_waits_while_the_ordering_question_holds_its_locks(reg):
    first = approved(reg)
    second = developing(reg)
    asking = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        ordering = other_thread(pool, asking(lambda: methods.orderable(reg.test)))
        assert asking.held.wait(15)
        replacing = other_thread(pool, approve_call(reg.approver, second, replaces=first.pk))
        assert blocked(replacing)
        asking.release()
        assert ordering.result(15).method.pk == first.pk
        replacing.result(30)
    assert ask(reg.test).method.pk == second.pk


def test_the_ordering_question_waits_for_a_retirement_and_answers_retired(reg):
    method = approved(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        retiring = other_thread(pool, holder(retire_call(reg.keeper, method)))
        assert holder.held.wait(15)
        ordering = other_thread(pool, lambda: ask(reg.test))
        assert blocked(ordering)  # starts after the retirement holds its lock: waits for it
        holder.release()
        retiring.result(15)
        answer = ordering.result(30)
    assert not answer.allowed and "retired" in answer.reason and answer.method is None


def test_the_ordering_question_waits_for_an_approval_and_answers_the_new_method(reg):
    first = approved(reg)
    second = developing(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        replacing = other_thread(
            pool, holder(approve_call(reg.approver, second, replaces=first.pk))
        )
        assert holder.held.wait(15)
        ordering = other_thread(pool, lambda: ask(reg.test))
        assert blocked(ordering)
        holder.release()
        replacing.result(15)
        answer = ordering.result(30)
    assert answer.allowed and answer.method.pk == second.pk
    assert Method.objects.get(pk=first.pk).status == "retired"


# 5c. An evidence withdrawal against an approval -------------------------------------------------


def a_method_with_one_evidence(reg):
    method = record(reg.keeper, reg.test)
    evidence = add_evidence(reg.keeper, method)
    method.refresh_from_db()
    return method, evidence


@pytest.mark.parametrize(
    ("claimed", "message"),
    [(0, STALE), (1, "Record at least one piece of evidence")],
    ids=["against the revision shown", "against the revision the withdrawal makes"],
)
def test_an_approval_never_succeeds_with_the_only_evidence_withdrawn(reg, claimed, message):
    method, evidence = a_method_with_one_evidence(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        withdrawing = other_thread(
            pool, holder(withdraw_call(reg.keeper2, evidence, method.revision))
        )
        assert holder.held.wait(15)
        approving = other_thread(
            pool, approve_call(reg.approver, method, revision=method.revision + claimed)
        )
        assert blocked(approving)
        holder.release()
        withdrawing.result(15)
        with pytest.raises(ValidationError, match=message):
            approving.result(30)
    assert Method.objects.get(pk=method.pk).status == "development"
    assert MethodEvidence.objects.get(pk=evidence.pk).withdrawn_at is not None


@pytest.mark.parametrize(
    ("claimed", "message"),
    [(0, STALE), (1, "kept as it was approved")],
    ids=["against the revision shown", "against the revision the approval makes"],
)
def test_a_withdrawal_waits_for_an_approval_and_is_refused(reg, claimed, message):
    method, evidence = a_method_with_one_evidence(reg)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        approving = other_thread(pool, holder(approve_call(reg.approver, method)))
        assert holder.held.wait(15)
        withdrawing = other_thread(
            pool, withdraw_call(reg.keeper2, evidence, method.revision + claimed)
        )
        assert blocked(withdrawing)
        holder.release()
        approving.result(15)
        with pytest.raises(ValidationError, match=message):
            withdrawing.result(30)
    assert Method.objects.get(pk=method.pk).status == "approved"
    assert MethodEvidence.objects.get(pk=evidence.pk).withdrawn_at is None


def test_an_approval_and_a_withdrawal_at_once_never_leave_an_approved_method_without_evidence(reg):
    for n in range(ROUNDS):
        test = a_test(reg, n)
        method = record(reg.keeper, test)
        evidence = add_evidence(reg.keeper, method)
        method.refresh_from_db()
        approving, withdrawing = race(
            approve_call(reg.approver, method),
            withdraw_call(reg.keeper2, evidence, method.revision),
        )
        after = Method.objects.get(pk=method.pk)
        if after.status == "approved":
            assert methods.current_evidence(after).exists()
            assert isinstance(withdrawing, ValidationError)
        else:
            assert isinstance(approving, ValidationError)
            assert not methods.current_evidence(after).exists()


# 5d. Two approvals of two methods of one test ----------------------------------------------------


def two_developing(reg, test):
    """Two methods in development of one test (the services allow one at a time, so the second is
    written with SQL), each with evidence."""
    first = developing(reg, test)
    second_id = raw_method(reg, test=test, version=2)
    raw_evidence(reg, second_id)
    return first, Method.objects.get(pk=second_id)


def test_two_approvals_of_two_methods_of_one_test_approve_at_most_one(reg):
    for n in range(ROUNDS):
        first, second = two_developing(reg, a_test(reg, n))
        outcomes = race(approve_call(reg.approver, first), approve_call(reg.approver2, second))
        states = sorted(Method.objects.filter(test=first.test).values_list("status", flat=True))
        assert states.count("approved") == 1, states
        refused = [outcome for outcome in outcomes if isinstance(outcome, ValidationError)]
        assert len(refused) == 1 and "changed while this page was open" in str(refused[0])
        assert not any(isinstance(outcome, IntegrityError) for outcome in outcomes)
        assert Method.objects.get(test=first.test, status="approved").approved_by_id in {
            reg.approver.pk,
            reg.approver2.pk,
        }
        # The revision the test points at names the approved method (one revision, not two).
        winner = Method.objects.get(test=first.test, status="approved")
        assert TestRevision.objects.get(pk=winner.test.current_revision_id).method_id == winner.pk


def test_two_replacements_of_the_approved_method_approve_at_most_one(reg):
    for n in range(ROUNDS):
        test = a_test(reg, n)
        current = approved(reg, test)
        second_id, third_id = (raw_method(reg, test=test, version=v) for v in (2, 3))
        for pk in (second_id, third_id):
            raw_evidence(reg, pk)
        second, third = Method.objects.get(pk=second_id), Method.objects.get(pk=third_id)
        outcomes = race(
            approve_call(reg.approver, second, replaces=current.pk),
            approve_call(reg.approver2, third, replaces=current.pk),
        )
        states = list(
            Method.objects.filter(test=test).order_by("version").values_list("status", flat=True)
        )
        assert states.count("approved") == 1 and states[0] == "retired", states
        assert sum(isinstance(outcome, ValidationError) for outcome in outcomes) == 1
        assert not any(isinstance(outcome, IntegrityError) for outcome in outcomes)


APPROVE_SQL = (
    "UPDATE catalog_method SET status = 'approved', approved_on = %s, approved_at = now(), "
    "approved_by_id = %s WHERE id = %s"
)


def test_the_unique_index_alone_keeps_one_approved_method_against_raw_sql(reg):
    """Past the services (no lock but the index): two writes approving two methods of one test at
    once; the index waits for the first and refuses the second, as a database error the service
    never reaches."""
    for n in range(3):
        test = a_test(reg, n)
        first, second = (raw_method(reg, test=test, version=v) for v in (1, 2))
        for pk in (first, second):
            raw_evidence(reg, pk)
        outcomes = race(
            lambda pk=first: raw(APPROVE_SQL, [db_today(), reg.approver.pk, pk]),
            lambda pk=second: raw(APPROVE_SQL, [db_today(), reg.approver2.pk, pk]),
        )
        refused = [outcome for outcome in outcomes if isinstance(outcome, IntegrityError)]
        assert len(refused) == 1 and "method_one_approved" in str(refused[0])
        assert Method.objects.filter(test=test, status="approved").count() == 1


# 5e. The isolation refusal -----------------------------------------------------------------------

LEVELS = ["REPEATABLE READ", "SERIALIZABLE"]
CALLS = {
    "record_method": lambda reg, m: methods.record_method(
        actor=reg.keeper, test_id=reg.test2.pk, name="Another", procedure_ref="SOP-2"
    ),
    "update_method": lambda reg, m: methods.update_method(
        actor=reg.keeper,
        method_id=m["dev"].pk,
        expected_revision=m["dev"].revision,
        reason="Edit",
        name="Edited",
    ),
    "correct_method": lambda reg, m: methods.correct_method(
        actor=reg.keeper,
        method_id=m["approved"].pk,
        expected_revision=m["approved"].revision,
        reason="Correct",
        name="Corrected",
    ),
    "record_evidence": lambda reg, m: methods.record_evidence(
        actor=reg.keeper,
        method_id=m["dev"].pk,
        expected_revision=m["dev"].revision,
        kind="other",
        title="More",
        report_ref="R-2",
        completed_on=today(),  # the laboratory's day: the service's rule
        statement="Shows it",
    ),
    "withdraw_evidence": lambda reg, m: methods.withdraw_evidence(
        actor=reg.keeper,
        evidence_id=m["dev"].evidence.get().pk,
        expected_revision=m["dev"].revision,
        reason="Wrong",
    ),
    "approve_method": lambda reg, m: methods.approve_method(
        actor=reg.approver,
        method_id=m["dev"].pk,
        expected_revision=m["dev"].revision,
        replaces_shown=None,
    ),
    "retire_method": lambda reg, m: methods.retire_method(
        actor=reg.keeper,
        method_id=m["approved"].pk,
        expected_revision=m["approved"].revision,
        reason="Retire",
    ),
    "orderable": lambda reg, m: methods.orderable(reg.test2),
}


def state():
    return (
        list(Method.objects.order_by("pk").values()),
        list(MethodEvidence.objects.order_by("pk").values()),
        AuditEvent.objects.count(),
        TestRevision.objects.count(),
    )


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("service", sorted(CALLS))
def test_every_service_refuses_a_stricter_isolation_and_writes_nothing(reg, service, level):
    found = {"dev": developing(reg), "approved": approved(reg, reg.test2)}
    before = state()
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")
        with pytest.raises(ValidationError, match=f"READ COMMITTED isolation, not {level}"):
            CALLS[service](reg, found)
    assert state() == before
