"""The method register's service boundaries (rules 10 to 12, 21 and 22 of the reviews): arguments
are typed (a bool, text or float is never an id or a revision), a save that changes nothing is
refused by comparing normalized text, an approval names the approved method the page showed, nobody
who authored a method approves it, a role taken away while a change waits refuses it, and audit
payloads hold ids and full-precision instants, never a person's name. Synthetic data only."""

import datetime
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from attachments.inspection import inspect_bytes
from attachments.models import Attachment
from catalog import methods
from catalog.intervals import today
from catalog.method_models import Method, MethodEvidence
from catalog.models import Test
from catalog.services import NO_CHANGE
from core.models import AuditEvent

from . import method_helpers as helpers
from .method_helpers import (
    Holder,
    add_evidence,
    approve,
    approved,
    ask,
    blocked,
    developing,
    other_thread,
    record,
    retired,
)

reg = helpers.reg
pytestmark = pytest.mark.django_db(transaction=True)

BAD_IDS = [True, False, "1", 1.0, Decimal(1), None, b"1"]


def calls(reg, method, evidence, **override):
    """One valid call of each service, as keyword arguments; `override` replaces some."""
    base = {
        "record_method": dict(
            actor=reg.keeper, test_id=reg.test2.pk, name="Another", procedure_ref="SOP-2"
        ),
        "update_method": dict(
            actor=reg.keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Edit",
            name="Edited",
        ),
        "correct_method": dict(
            actor=reg.keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Correct",
            name="Corrected",
        ),
        "record_evidence": dict(
            actor=reg.keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            kind="other",
            title="More",
            report_ref="R-2",
            completed_on=today(),
            statement="Shows it",
        ),
        "withdraw_evidence": dict(
            actor=reg.keeper,
            evidence_id=evidence.pk,
            expected_revision=method.revision,
            reason="Wrong",
        ),
        "approve_method": dict(
            actor=reg.approver,
            method_id=method.pk,
            expected_revision=method.revision,
            replaces_shown=None,
        ),
        "retire_method": dict(
            actor=reg.keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Retire",
        ),
    }
    return base


TYPED = {
    "record_method": ["test_id"],
    "update_method": ["method_id", "expected_revision"],
    "correct_method": ["method_id", "expected_revision"],
    "record_evidence": ["method_id", "expected_revision"],
    "withdraw_evidence": ["evidence_id", "expected_revision"],
    "approve_method": ["method_id", "expected_revision", "replaces_shown"],
    "retire_method": ["method_id", "expected_revision"],
}
CASES = [(service, name) for service, names in TYPED.items() for name in names]


@pytest.mark.parametrize(("service", "name"), CASES)
@pytest.mark.parametrize("bad", BAD_IDS, ids=repr)
def test_an_id_or_a_revision_is_an_integer_and_nothing_else(reg, service, name, bad):
    method = developing(reg)
    evidence = method.evidence.get()
    arguments = calls(reg, method, evidence)[service]
    arguments[name] = bad
    before = AuditEvent.objects.count()
    if name == "replaces_shown" and bad is None:
        # This value explicitly says the page showed no prior approval.
        confirmed = methods.approve_method(**arguments)
        assert confirmed.is_approved and confirmed.approved_by == reg.approver
        assert AuditEvent.objects.count() == before + 1
        assert AuditEvent.objects.filter(action="method.approved", actor=reg.approver).exists()
        return
    with pytest.raises(TypeError):
        getattr(methods, service)(**arguments)
    assert AuditEvent.objects.count() == before


def test_a_record_of_the_wrong_kind_is_not_an_id(reg):
    method = developing(reg)
    with pytest.raises(TypeError):
        methods.record_method(
            actor=reg.keeper, test_id=method, name="N", procedure_ref="P"
        )  # a Method for a test
    with pytest.raises(TypeError):
        methods.update_method(
            actor=reg.keeper,
            method_id=reg.test,  # a Test for a method
            expected_revision=method.revision,
            reason="r",
            name="X",
        )
    with pytest.raises(TypeError):
        methods.withdraw_evidence(
            actor=reg.keeper, evidence_id=method, expected_revision=method.revision, reason="r"
        )


def test_an_instance_or_its_id_names_a_record_alike(reg):
    first = record(reg.keeper, reg.test)
    second = record(reg.keeper, reg.test2)
    assert ask(reg.test).reason == ask(reg.test.pk).reason
    first = methods.update_method(
        actor=reg.keeper,
        method_id=first,
        expected_revision=first.revision,
        reason="By instance",
        name="One",
    )
    second = methods.update_method(
        actor=reg.keeper,
        method_id=second.pk,
        expected_revision=second.revision,
        reason="By id",
        name="Two",
    )
    assert (first.name, second.name) == ("One", "Two")


@pytest.mark.parametrize("bad", [1, "yes", None, 0, 1.0])
def test_a_demonstration_flag_is_a_real_boolean(reg, bad):
    with pytest.raises(TypeError):
        record(reg.keeper, reg.test, is_demo=bad)
    assert not Method.objects.exists()


def test_text_is_text_and_unknown_fields_are_refused(reg):
    method = developing(reg)
    for bad in (1, 5.0, b"x", ["a"]):
        with pytest.raises(TypeError):
            record(reg.keeper, reg.test2, name=bad)
        with pytest.raises(TypeError):
            methods.update_method(
                actor=reg.keeper,
                method_id=method.pk,
                expected_revision=method.revision,
                reason="r",
                summary=bad,
            )
    with pytest.raises(TypeError, match="Unknown method fields"):
        methods.update_method(
            actor=reg.keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="r",
            colour="red",
        )
    with pytest.raises(ValidationError):  # None is no text: a required field is then blank
        record(reg.keeper, reg.test2, name=None)


def test_evidence_arguments_are_typed_and_checked(reg):
    method = developing(reg)
    base = calls(reg, method, method.evidence.get())["record_evidence"]
    for bad in (datetime.datetime.now(datetime.UTC), "2026-01-01", 20260101, None):
        with pytest.raises(TypeError):
            methods.record_evidence(**{**base, "completed_on": bad})
    for name in ("title", "report_ref", "statement"):
        with pytest.raises(TypeError):
            methods.record_evidence(**{**base, name: 5})
        with pytest.raises(ValidationError) as blank:
            methods.record_evidence(**{**base, name: "\u00a0\u3000 "})
        assert name in blank.value.message_dict
    with pytest.raises(ValidationError) as unknown:
        methods.record_evidence(**{**base, "kind": "hearsay"})
    assert "kind" in unknown.value.message_dict
    tomorrow = today() + datetime.timedelta(days=1)
    with pytest.raises(ValidationError) as future:
        methods.record_evidence(**{**base, "completed_on": tomorrow})
    assert "completed_on" in future.value.message_dict
    assert MethodEvidence.objects.count() == 1  # only the one `developing` recorded


def test_the_day_asked_about_is_a_date_and_the_question_is_asked_in_a_transaction(reg):
    for bad in (datetime.datetime.now(datetime.UTC), "2026-01-01", 20260101):
        with pytest.raises(TypeError):
            ask(reg.test, day=bad)
    for bad in (True, "1", 1.0):
        with pytest.raises(TypeError):
            ask(bad)
    with pytest.raises(RuntimeError):
        methods.orderable(reg.test)  # not inside the order's transaction


def test_files_given_as_a_one_shot_iterator_are_read_once_and_attached(reg):
    method = record(reg.keeper, reg.test)
    method.refresh_from_db()
    files = iter([inspect_bytes("report.txt", b"Synthetic report text")])
    evidence = methods.record_evidence(
        actor=reg.keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        kind="verification",
        title="With a file",
        report_ref="R-1",
        completed_on=today(),
        statement="Shows it",
        files=files,
    )
    attachment = Attachment.objects.get()
    assert (attachment.owner_type, attachment.owner_id) == (
        "catalog.methodevidence",
        str(evidence.pk),
    )


def test_evidence_is_refused_for_a_retired_method_and_kept_for_an_approved_one(reg):
    kept = approved(reg)
    add_evidence(reg.keeper, kept, title="Repeated verification")  # the approval stays
    assert Method.objects.get(pk=kept.pk).status == "approved"
    gone = retired(reg, reg.test2)
    with pytest.raises(ValidationError, match="kept as it was"):
        add_evidence(reg.keeper, gone)


# Saves that change nothing --------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "Synthetic method A"},
        {"name": "  Synthetic method A  "},
        {"name": "Synthetic method A\u00a0"},
        {"name": "\u3000Synthetic method A\u2003", "procedure_ref": " SOP-SER-001 rev 2\t"},
        {"summary": None},
        {"summary": "\u00a0"},
        {"summary": ""},
    ],
)
def test_a_save_that_changes_nothing_is_refused_and_leaves_no_trace(reg, changes):
    method = record(reg.keeper, reg.test)
    before = AuditEvent.objects.count()
    with pytest.raises(ValidationError, match=NO_CHANGE):
        methods.update_method(
            actor=reg.keeper,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Same",
            **changes,
        )
    assert Method.objects.get(pk=method.pk).revision == method.revision
    assert AuditEvent.objects.count() == before


def test_a_correction_that_changes_nothing_is_refused(reg):
    method = approved(reg)
    for changes in ({"name": method.name}, {"name": f" {method.name}\u00a0", "summary": None}):
        with pytest.raises(ValidationError, match=NO_CHANGE):
            methods.correct_method(
                actor=reg.keeper,
                method_id=method.pk,
                expected_revision=method.revision,
                reason="Same",
                **changes,
            )
    assert not method.corrections.exists()


def test_a_correction_keeps_only_what_changed_in_the_values_before_and_after(reg):
    method = approved(reg)
    corrected = methods.correct_method(
        actor=reg.keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Typo",
        name=method.name,  # as it is: not a change
        procedure_ref=" SOP-SER-001 rev 3 ",
    )
    correction = corrected.corrections.get()
    assert correction.before == {"procedure_ref": "SOP-SER-001 rev 2"}
    assert correction.after == {"procedure_ref": "SOP-SER-001 rev 3"}
    assert correction.revision == corrected.revision == method.revision + 1


# The approval names the approved method the page showed ---------------------------------------


def test_an_approval_must_say_which_approved_method_the_page_showed(reg):
    method = developing(reg)
    with pytest.raises(TypeError, match="replaces_shown"):
        methods.approve_method(
            actor=reg.approver, method_id=method.pk, expected_revision=method.revision
        )
    assert Method.objects.get(pk=method.pk).status == "development"
    approve(reg.approver, method, replaces=None)
    assert Method.objects.get(pk=method.pk).status == "approved"


def test_an_approval_that_names_the_wrong_approved_method_is_refused(reg):
    first = approved(reg)
    second = developing(reg)
    for wrong in (None, first.pk + 1000):
        with pytest.raises(ValidationError, match="changed while this page was open"):
            approve(reg.approver, second, replaces=wrong)
    assert Method.objects.get(pk=first.pk).status == "approved"
    approve(reg.approver, second, replaces=first.pk)
    assert Method.objects.get(pk=first.pk).status == "retired"


# Who may approve -------------------------------------------------------------------------------


def authored_by(reg, how):
    """A method in development that `reg.keeper2` is one of the authors of, in the way `how`."""
    method = record(reg.keeper, reg.test)
    if how == "edited it in development":
        methods.update_method(
            actor=reg.keeper2,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="Edit",
            name="Edited",
        )
        add_evidence(reg.keeper, method)
    elif how == "recorded its evidence":
        add_evidence(reg.keeper2, method)
    elif how == "withdrew its evidence":
        wrong = add_evidence(reg.keeper, method)
        add_evidence(reg.keeper, method, title="The right report", report_ref="VR-2")
        method.refresh_from_db()
        methods.withdraw_evidence(
            actor=reg.keeper2,
            evidence_id=wrong.pk,
            expected_revision=method.revision,
            reason="Wrong report",
        )
    method.refresh_from_db()
    return method


@pytest.mark.parametrize(
    "how", ["edited it in development", "recorded its evidence", "withdrew its evidence"]
)
def test_nobody_approves_a_method_they_edited_or_whose_evidence_they_recorded_or_withdrew(reg, how):
    method = authored_by(reg, how)
    assert not methods.may_approve(reg.keeper2, method)
    assert not methods.may_approve(reg.keeper, method)  # recorded it
    assert methods.may_approve(reg.approver, method)
    for author in (reg.keeper2, reg.keeper):
        with pytest.raises(PermissionDenied, match="another supervisor or pathologist"):
            approve(author, method)
    assert Method.objects.get(pk=method.pk).status == "development"
    assert approve(reg.approver, method).status == "approved"


def test_the_recorder_does_not_approve_what_they_recorded(reg):
    method = developing(reg)
    with pytest.raises(PermissionDenied, match="another supervisor or pathologist"):
        approve(reg.keeper, method)
    assert approve(reg.keeper2, method).approved_by_id == reg.keeper2.pk  # a second supervisor


@pytest.mark.parametrize("role", ["technologist", "client_services", "billing"])
def test_roles_outside_supervisor_pathologist_and_admin_do_not_approve(reg, make_user, role):
    outsider = make_user(f"outsider-{role}", role)
    method = developing(reg)
    assert not methods.may_approve(outsider, method)
    with pytest.raises(PermissionDenied, match="role does not permit"):
        approve(outsider, method)
    assert Method.objects.get(pk=method.pk).status == "development"


@pytest.mark.parametrize("role", ["admin", "supervisor", "pathologist"])
def test_the_roles_that_approve_do(reg, make_user, role):
    approver = make_user(f"approver-{role}", role)
    method = developing(reg)
    assert methods.may_approve(approver, method)
    assert approve(approver, method).approved_by_id == approver.pk


def test_an_account_that_is_no_longer_active_does_not_approve(reg):
    method = developing(reg)
    reg.approver.is_active = False
    reg.approver.save()
    with pytest.raises(PermissionDenied):
        approve(reg.approver, method)
    assert Method.objects.get(pk=method.pk).status == "development"


@pytest.mark.parametrize("role", ["pathologist", "technologist", "billing"])
def test_only_a_supervisor_records_or_changes_a_method(reg, make_user, role):
    other = make_user(f"other-{role}", role)
    method = developing(reg)
    with pytest.raises(PermissionDenied):
        record(other, reg.test2)
    with pytest.raises(PermissionDenied):
        methods.update_method(
            actor=other,
            method_id=method.pk,
            expected_revision=method.revision,
            reason="r",
            name="X",
        )
    with pytest.raises(PermissionDenied):
        methods.retire_method(
            actor=other, method_id=method.pk, expected_revision=method.revision, reason="r"
        )


# A role taken away while the change waits ---------------------------------------------------------


def approve_as(reg, method):
    return lambda: methods.approve_method(
        actor=reg.approver,
        method_id=method.pk,
        expected_revision=method.revision,
        replaces_shown=None,
    )


def retire_as(reg, method):
    return lambda: methods.retire_method(
        actor=reg.keeper, method_id=method.pk, expected_revision=method.revision, reason="Done"
    )


def edit_as(reg, method):
    return lambda: methods.update_method(
        actor=reg.keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        reason="Edit",
        name="Edited",
    )


def evidence_as(reg, method):
    return lambda: methods.record_evidence(
        actor=reg.keeper,
        method_id=method.pk,
        expected_revision=method.revision,
        kind="other",
        title="More",
        report_ref="R-2",
        completed_on=today(),
        statement="Shows it",
    )


@pytest.mark.parametrize(
    ("make", "role", "who"),
    [
        (approve_as, "pathologist", "approver"),
        (retire_as, "supervisor", "keeper"),
        (edit_as, "supervisor", "keeper"),
        (evidence_as, "supervisor", "keeper"),
    ],
    ids=["approval", "retirement", "edit", "evidence"],
)
def test_a_role_taken_away_while_a_change_waits_refuses_it(reg, make, role, who):
    method = developing(reg)
    person = getattr(reg, who)
    holder = Holder()
    with ThreadPoolExecutor(max_workers=2) as pool:
        removing = other_thread(
            pool, holder(lambda: person.groups.remove(Group.objects.get(name=role)))
        )
        assert holder.held.wait(15)
        waiting = other_thread(pool, make(reg, method))
        assert blocked(waiting)  # queued behind the access change
        holder.release()
        removing.result(15)
        with pytest.raises(PermissionDenied, match="role does not permit"):
            waiting.result(30)
    after = Method.objects.get(pk=method.pk)
    assert after.status == "development" and after.revision == method.revision


# What the audit records ---------------------------------------------------------------------------


def test_audit_payloads_hold_ids_not_names_and_instants_to_the_microsecond(reg, monkeypatch):
    stamp = timezone.now().replace(microsecond=123456)
    monkeypatch.setattr(timezone, "now", lambda: stamp)
    instant = stamp.isoformat()
    assert ".123456" in instant

    method = record(reg.keeper, reg.test, reason="Recorded")
    evidence = add_evidence(reg.keeper, method)
    extra = add_evidence(reg.keeper, method, title="Second report", report_ref="VR-2")
    method.refresh_from_db()
    methods.withdraw_evidence(
        actor=reg.keeper2,
        evidence_id=extra.pk,
        expected_revision=method.revision,
        reason="Superseded",
    )
    methods.update_method(
        actor=reg.keeper,
        method_id=method.pk,
        expected_revision=Method.objects.get(pk=method.pk).revision,
        reason="Edit",
        summary="Principle",
    )
    method.refresh_from_db()
    approved_method = approve(reg.approver, method)
    methods.correct_method(
        actor=reg.keeper,
        method_id=method.pk,
        expected_revision=approved_method.revision,
        reason="Typo",
        procedure_ref="SOP-SER-001 rev 3",
    )
    method.refresh_from_db()
    methods.retire_method(
        actor=reg.keeper, method_id=method.pk, expected_revision=method.revision, reason="Done"
    )

    events = AuditEvent.objects.filter(
        object_type__in=["catalog.method", "catalog.methodevidence"]
    ).order_by("pk")
    actions = [event.action for event in events]
    assert actions.count("method.recorded") == 1 and "method.approved" in actions
    assert {"method.corrected", "method.retired", "methodevidence.withdrawn"} <= set(actions)

    text = repr([(event.before, event.after, event.reason) for event in events])
    for person in (reg.keeper, reg.keeper2, reg.approver, reg.approver2):
        for value in (person.first_name, person.last_name, person.username, person.email):
            assert value not in text, f"{value!r} is in an audit payload"

    approval = events.get(action="method.approved")
    assert approval.after["approved_by"] == reg.approver.pk
    assert isinstance(approval.after["approved_by"], int)
    assert approval.after["approved_at"] == instant
    assert approval.after["approved_on"] == today().isoformat()
    retirement = events.get(action="method.retired")
    assert retirement.after["retired_by"] == reg.keeper.pk
    assert retirement.after["retired_at"] == instant
    recorded = events.get(action="methodevidence.recorded", object_id=str(evidence.pk))
    # recorded_at is the model's default (the clock bound when the model was defined, not the
    # patched one): the payload holds the stored instant to the microsecond.
    stored = MethodEvidence.objects.get(pk=evidence.pk).recorded_at
    assert recorded.after["recorded_at"] == stored.isoformat()
    assert datetime.datetime.fromisoformat(recorded.after["recorded_at"]) == stored
    assert recorded.after["completed_on"] == (today() - datetime.timedelta(days=3)).isoformat()
    withdrawn = events.get(action="methodevidence.withdrawn")
    assert withdrawn.after["withdrawn_at"] == instant and withdrawn.after["withdrawn"] is True
    corrected = events.get(action="method.corrected")
    assert isinstance(corrected.after["correction"], int)
    for event in events:
        for key, value in event.after.items():
            if key.endswith("_at") and value and key != "recorded_at":
                assert datetime.datetime.fromisoformat(value) == stamp, (event.action, key)


def test_the_audit_of_a_method_is_attributed_to_who_acted(reg):
    method = developing(reg)
    approve(reg.approver, method)
    events = AuditEvent.objects.filter(object_type="catalog.method", object_id=str(method.pk))
    assert {event.action: event.actor_id for event in events} == {
        "method.recorded": reg.keeper.pk,
        "method.approved": reg.approver.pk,
    }
    assert Test.objects.get(pk=reg.test.pk).current_revision.method_id == method.pk
