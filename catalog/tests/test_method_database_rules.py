"""The database rules of the method register (migration 0016), tried past the services with raw SQL:
what a method is never changes, nothing is deleted, the status only moves forward and is never
written already approved, the day of an approval is the day it is written (to within the UTC date
plus or minus one), an approved method's text changes only with its correction, evidence is
withdrawn but never edited, a revision names its own test's method, one method of a test is
approved, and blank text means the same on every server. Synthetic data only."""

import datetime
import itertools
from datetime import timedelta

import pytest
from django.db import IntegrityError, connection, transaction

from catalog.method_models import is_blank
from catalog.models import TestRevision
from core.blank_text import WHITESPACE_CODE_POINTS

from . import method_helpers as helpers
from .method_helpers import (
    approved,
    column,
    db_today,
    developing,
    made_correction,
    raw,
    raw_correction,
    raw_evidence,
    raw_method,
    retired,
)

reg = helpers.reg
pytestmark = pytest.mark.django_db

REFUSED = IntegrityError


# What a method is ------------------------------------------------------------------------------


def fixed_changes(reg):
    """column: (SQL value, parameters) for each column of a method that never changes."""
    return {
        "id": ("%s", [999999]),
        "test_id": ("%s", [reg.test2.pk]),
        "version": ("%s", [7]),
        "is_demo": ("%s", [True]),
        "created_by_id": ("%s", [reg.keeper2.pk]),
        "created_at": ("created_at - interval '1 day'", []),
    }


@pytest.mark.parametrize(
    "name", ["id", "test_id", "version", "is_demo", "created_by_id", "created_at"]
)
@pytest.mark.parametrize("state", ["development", "approved"])
def test_what_a_method_is_never_changes(reg, name, state):
    method = developing(reg) if state == "development" else approved(reg)
    value, params = fixed_changes(reg)[name]
    with pytest.raises(REFUSED, match="id of a method never changes|never change once saved"):
        raw(f"UPDATE catalog_method SET {name} = {value} WHERE id = %s", [*params, method.pk])
    assert column("catalog_method", "version", method.pk) == 1


def test_a_method_evidence_or_correction_is_never_deleted(reg):
    method = approved(reg)
    method.refresh_from_db()
    evidence_id = method.evidence.get().pk
    correction_id = made_correction(reg, method)
    for table, pk in (
        ("catalog_methodcorrection", correction_id),
        ("catalog_methodevidence", evidence_id),
        ("catalog_method", method.pk),
    ):
        with pytest.raises(REFUSED, match="keeps every record|never changes and is never deleted"):
            raw(f"DELETE FROM {table} WHERE id = %s", [pk])
        assert column(table, "id", pk) == pk


def test_a_method_in_development_is_deleted_no_more_than_an_approved_one(reg):
    method = developing(reg)
    with pytest.raises(REFUSED, match="keeps every record"):
        raw("DELETE FROM catalog_method WHERE id = %s", [method.pk])


@pytest.mark.parametrize("status", ["approved", "retired"])
def test_a_method_is_never_inserted_approved_or_retired(reg, status):
    when = {"approved_on": db_today(), "approved_at": datetime.datetime.now(datetime.UTC)}
    people = {"approved_by_id": reg.approver.pk}
    if status == "retired":
        when = {"retired_on": db_today(), "retired_at": datetime.datetime.now(datetime.UTC)}
        people = {"retired_by_id": reg.keeper.pk, "retired_reason": "Raw retirement"}
    with pytest.raises(REFUSED, match="recorded in development"):
        raw_method(reg, status=status, **when, **people)
    assert raw("SELECT count(*) FROM catalog_method")[0][0] == 0


# The status moves forward only ------------------------------------------------------------------


def test_an_approved_method_never_goes_back_to_development(reg):
    method = approved(reg)
    with pytest.raises(REFUSED, match="never goes back to development"):
        raw(
            "UPDATE catalog_method SET status = 'development', approved_on = NULL, "
            "approved_at = NULL, approved_by_id = NULL WHERE id = %s",
            [method.pk],
        )
    assert column("catalog_method", "status", method.pk) == "approved"


@pytest.mark.parametrize("was", ["after approval", "from development"])
@pytest.mark.parametrize(
    "assignment",
    [
        "status = 'development'",
        "status = 'approved'",
        "name = 'Changed'",
        "procedure_ref = 'Changed'",
        "summary = 'Changed'",
        "revision = revision + 1",
        "retired_reason = 'Changed'",
        "retired_by_id = {other}",
        "retired_on = retired_on - 1",
        "retired_at = retired_at - interval '1 hour'",
        "version = 9",
    ],
)
def test_a_retired_method_is_kept_as_it_was(reg, was, assignment):
    if was == "after approval":
        method = retired(reg)
    else:
        method = developing(reg)
        raw(
            "UPDATE catalog_method SET status = 'retired', retired_on = %s, retired_at = now(), "
            "retired_by_id = %s, retired_reason = 'Never approved' WHERE id = %s",
            [db_today(), reg.keeper.pk, method.pk],
        )
    with pytest.raises(REFUSED, match="kept as it was|never change"):
        raw(
            f"UPDATE catalog_method SET {assignment.format(other=reg.keeper2.pk)} WHERE id = %s",
            [method.pk],
        )
    assert column("catalog_method", "status", method.pk) == "retired"


@pytest.mark.parametrize(
    "assignment",
    [
        "approved_by_id = {other}",
        "approved_on = approved_on - 1",
        "approved_at = approved_at - interval '1 hour'",
    ],
)
def test_who_approved_a_method_and_when_never_change(reg, assignment):
    method = approved(reg)
    with pytest.raises(REFUSED, match="never change once recorded"):
        raw(
            f"UPDATE catalog_method SET {assignment.format(other=reg.keeper2.pk)} WHERE id = %s",
            [method.pk],
        )
    # Nor when the method is retired, which is the next rule (approved_* stay with it).
    assert column("catalog_method", "approved_by_id", method.pk) == reg.approver.pk


def test_a_methods_revision_never_goes_back(reg):
    method = developing(reg)
    method.refresh_from_db()
    assert method.revision > 1
    with pytest.raises(REFUSED, match="revision never goes back"):
        raw("UPDATE catalog_method SET revision = 1 WHERE id = %s", [method.pk])


# The day of an act ------------------------------------------------------------------------------

ACTS = {
    "approval": (
        "development",
        "status = 'approved', approved_on = %s, approved_at = now(), approved_by_id = %s",
        "reg.approver",
    ),
    "retirement from development": (
        "development",
        "status = 'retired', retired_on = %s, retired_at = now(), retired_by_id = %s, "
        "retired_reason = 'Raw reason'",
        "reg.keeper",
    ),
    "retirement from approved": (
        "approved",
        "status = 'retired', retired_on = %s, retired_at = now(), retired_by_id = %s, "
        "retired_reason = 'Raw reason'",
        "reg.keeper",
    ),
}


@pytest.mark.parametrize("offset", [-2, -1, 0, 1, 2])
@pytest.mark.parametrize("act", sorted(ACTS))
def test_an_approval_or_retirement_is_dated_within_a_day_of_the_utc_date(reg, act, offset):
    start, assignment, who = ACTS[act]
    method = developing(reg) if start == "development" else approved(reg)
    actor = reg.approver if who == "reg.approver" else reg.keeper
    day = db_today() + timedelta(days=offset)  # the UTC date as the database reads it
    sql = f"UPDATE catalog_method SET {assignment} WHERE id = %s"
    if abs(offset) <= 1:
        raw(sql, [day, actor.pk, method.pk])
        stored = "approved_on" if act == "approval" else "retired_on"
        assert column("catalog_method", stored, method.pk) == day
    else:
        with pytest.raises(REFUSED, match="on the day the (approval|retirement) is recorded"):
            raw(sql, [day, actor.pk, method.pk])
        assert column("catalog_method", "status", method.pk) == start


# Completeness (check constraints) ----------------------------------------------------------------


def test_an_approval_names_who_and_when_and_a_method_in_development_names_neither(reg):
    method = developing(reg)
    with pytest.raises(REFUSED, match="method_approval_complete"):
        raw(  # approved with nobody named
            "UPDATE catalog_method SET status = 'approved', approved_on = %s, "
            "approved_at = now() WHERE id = %s",
            [db_today(), method.pk],
        )
    with pytest.raises(REFUSED, match="method_approval_complete"):
        raw(  # nothing about the day
            "UPDATE catalog_method SET status = 'approved', approved_by_id = %s WHERE id = %s",
            [reg.approver.pk, method.pk],
        )
    with pytest.raises(REFUSED, match="recorded only by its approval"):
        raw(  # in development with an approver: only the approval writes one
            "UPDATE catalog_method SET approved_by_id = %s WHERE id = %s",
            [reg.approver.pk, method.pk],
        )
    assert column("catalog_method", "status", method.pk) == "development"


RETIREMENTS = {
    "nobody": ("retired_on = %s, retired_at = now(), retired_reason = 'R'", "day"),
    "no time": ("retired_on = %s, retired_by_id = %s, retired_reason = 'R'", "day-who"),
    "no day": ("retired_at = now(), retired_by_id = %s, retired_reason = 'R'", "who"),
    "no reason": ("retired_on = %s, retired_at = now(), retired_by_id = %s", "day-who"),
    "blank reason": (
        "retired_on = %s, retired_at = now(), retired_by_id = %s, retired_reason = chr(160)",
        "day-who",
    ),
}


@pytest.mark.parametrize("case", sorted(RETIREMENTS))
def test_a_retirement_names_who_when_and_why(reg, case):
    method = developing(reg)
    assignment, needs = RETIREMENTS[case]
    params = [db_today()] if "day" in needs else []
    params += [reg.keeper.pk] if "who" in needs else []
    with pytest.raises(REFUSED, match="method_retirement_complete"):
        raw(
            f"UPDATE catalog_method SET status = 'retired', {assignment} WHERE id = %s",
            [*params, method.pk],
        )
    assert column("catalog_method", "status", method.pk) == "development"


def test_a_method_not_retired_names_no_retirement(reg):
    method = developing(reg)
    with pytest.raises(REFUSED, match="method_retirement_complete"):
        raw("UPDATE catalog_method SET retired_reason = 'Early' WHERE id = %s", [method.pk])
    approved_method = approved(reg, reg.test2)
    with pytest.raises(REFUSED, match="method_retirement_complete"):
        raw(
            "UPDATE catalog_method SET retired_on = %s WHERE id = %s",
            [db_today(), approved_method.pk],
        )


def test_a_withdrawal_names_who_when_and_why(reg):
    evidence_id = raw_evidence(reg, developing(reg).pk)
    for assignment, params in (
        ("withdrawn_at = now(), withdrawn_by_id = %s", [reg.keeper.pk]),  # no reason
        ("withdrawn_at = now(), withdrawal_reason = 'Reason'", []),  # nobody
        ("withdrawn_by_id = %s, withdrawal_reason = 'Reason'", [reg.keeper.pk]),  # no time
        ("withdrawal_reason = 'Reason'", []),  # a reason alone
        (
            "withdrawn_at = now(), withdrawn_by_id = %s, withdrawal_reason = chr(8195)",
            [reg.keeper.pk],
        ),  # an em space is no reason
    ):
        with pytest.raises(REFUSED, match="methodevidence_withdrawal_complete"):
            raw(
                f"UPDATE catalog_methodevidence SET {assignment} WHERE id = %s",
                [*params, evidence_id],
            )


def test_a_number_starts_at_one_and_is_used_once_per_test(reg):
    with pytest.raises(REFUSED, match="method_version"):
        raw_method(reg, version=0)
    first = developing(reg)
    with pytest.raises(REFUSED, match="method_test_version"):
        raw_method(reg, version=first.version)
    raw_method(reg, test=reg.test2, version=first.version)  # another test's number 1


# Approved text changes only with a correction ----------------------------------------------------


@pytest.mark.parametrize("name", ["name", "procedure_ref", "summary"])
def test_an_approved_methods_text_changes_only_with_its_correction(reg, name):
    import json

    method = approved(reg)
    method.refresh_from_db()
    change = f"UPDATE catalog_method SET {name} = 'Changed', revision = revision + 1 WHERE id = %s"
    with pytest.raises(REFUSED, match="only through a correction"):
        raw(change, [method.pk])  # no correction row at all
    now = getattr(method, name)
    stated = {"before": json.dumps({name: now}), "after": json.dumps({name: "Changed"})}
    with pytest.raises(REFUSED, match="next revision"):
        raw_correction(reg, method.pk, method.revision + 2, **stated)  # for another revision
    raw_correction(reg, method.pk, method.revision + 1, **stated)
    with pytest.raises(REFUSED, match="goes up by one with each change"):
        raw(  # the revision does not go up by one
            f"UPDATE catalog_method SET {name} = 'Changed', revision = revision + 2 WHERE id = %s",
            [method.pk],
        )
    with pytest.raises(REFUSED, match="only through a correction"):
        raw(f"UPDATE catalog_method SET {name} = 'Changed' WHERE id = %s", [method.pk])
    with pytest.raises(REFUSED, match="only through a correction"):
        raw(  # another value than the correction states
            f"UPDATE catalog_method SET {name} = 'Other', revision = revision + 1 WHERE id = %s",
            [method.pk],
        )
    assert column("catalog_method", name, method.pk) == now
    raw(change, [method.pk])  # its correction states exactly this change
    assert column("catalog_method", name, method.pk) == "Changed"
    assert column("catalog_method", "revision", method.pk) == method.revision + 1


def test_the_text_of_a_method_in_development_changes_freely(reg):
    method = developing(reg)
    raw(
        "UPDATE catalog_method SET name = 'First', procedure_ref = 'SOP-X', summary = 'S' "
        "WHERE id = %s",
        [method.pk],
    )
    raw(
        "UPDATE catalog_method SET name = 'Second', revision = revision + 1 WHERE id = %s",
        [method.pk],
    )
    assert column("catalog_method", "name", method.pk) == "Second"


def test_a_correction_never_changes(reg):
    method = approved(reg)
    correction = made_correction(reg, method)
    for assignment in ("reason = 'Other'", "revision = 99", "corrected_by_id = %s"):
        params = [reg.keeper2.pk] if "%s" in assignment else []
        with pytest.raises(REFUSED, match="never changes and is never deleted"):
            raw(
                f"UPDATE catalog_methodcorrection SET {assignment} WHERE id = %s",
                [*params, correction],
            )


# Evidence ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("id", 999999),
        ("method_id", "other"),
        ("kind", "other"),
        ("title", "Changed"),
        ("report_ref", "Changed"),
        ("completed_on", "2000-01-01"),
        ("statement", "Changed"),
        ("recorded_at", "2000-01-01T00:00:00+00"),
        ("recorded_by_id", "other-user"),
    ],
)
def test_an_evidence_record_never_changes_except_by_withdrawal(reg, name, value):
    method = developing(reg)
    other = developing(reg, reg.test2)
    evidence_id = raw_evidence(reg, method.pk)
    value = {"other": other.pk, "other-user": reg.keeper2.pk}.get(value, value)
    with pytest.raises(REFUSED, match="never changes once saved"):
        raw(f"UPDATE catalog_methodevidence SET {name} = %s WHERE id = %s", [value, evidence_id])


def test_an_evidence_record_is_withdrawn_once_and_the_withdrawal_never_changes(reg):
    evidence_id = raw_evidence(reg, developing(reg).pk)
    raw(
        "UPDATE catalog_methodevidence SET withdrawn_at = now(), withdrawn_by_id = %s, "
        "withdrawal_reason = 'Superseded' WHERE id = %s",
        [reg.keeper.pk, evidence_id],
    )
    for assignment in (
        "withdrawal_reason = 'Another reason'",
        "withdrawn_at = NULL, withdrawn_by_id = NULL, withdrawal_reason = ''",
        "withdrawn_by_id = {other}",
        "withdrawn_at = withdrawn_at + interval '1 second'",
        "title = 'Changed'",
    ):
        with pytest.raises(REFUSED, match="never change"):
            raw(
                "UPDATE catalog_methodevidence SET "
                f"{assignment.format(other=reg.keeper2.pk)} WHERE id = %s",
                [evidence_id],
            )
    assert column("catalog_methodevidence", "withdrawal_reason", evidence_id) == "Superseded"


@pytest.mark.parametrize(
    ("offset", "accepted"), [(-30, True), (0, True), (1, True), (2, False), (30, False)]
)
def test_an_evidence_report_is_not_completed_later_than_the_utc_date_plus_one(
    reg, offset, accepted
):
    method = developing(reg)
    day = db_today() + timedelta(days=offset)
    if accepted:
        raw_evidence(reg, method.pk, completed_on=day)
    else:
        with pytest.raises(REFUSED, match="not completed in the future"):
            raw_evidence(reg, method.pk, completed_on=day)


# A revision names its own test's method ----------------------------------------------------------


def test_a_test_revision_names_only_a_method_of_its_own_test(reg):
    own = approved(reg)
    foreign = developing(reg, reg.test2)

    def revision(number, method):
        with transaction.atomic():
            return TestRevision.objects.create(
                test=reg.test, number=number, content={}, created_by=reg.keeper, method=method
            )

    with pytest.raises(REFUSED, match="names a method of its own test"):
        revision(90, foreign)
    assert not TestRevision.objects.filter(number=90).exists()
    with transaction.atomic():  # rolled back: the test's pointer would be behind its newest
        assert revision(91, own).method_id == own.pk
        assert revision(92, None).method_id is None
        transaction.set_rollback(True)


# One approved method per test --------------------------------------------------------------------


def test_two_methods_of_one_test_are_never_approved_together(reg):
    first = approved(reg)
    second_id = raw_method(reg, version=2)
    raw_evidence(reg, second_id)
    with pytest.raises(REFUSED, match="method_one_approved"):
        raw(
            "UPDATE catalog_method SET status = 'approved', approved_on = %s, approved_at = now(), "
            "approved_by_id = %s WHERE id = %s",
            [db_today(), reg.approver.pk, second_id],
        )
    assert column("catalog_method", "status", second_id) == "development"
    assert column("catalog_method", "status", first.pk) == "approved"
    # Another test's approved method does not count, nor does a retired one of the same test.
    approved(reg, reg.test2)
    retired(reg, reg.test2)
    approved(reg, reg.test2)
    assert raw("SELECT count(*) FROM catalog_method WHERE status = 'approved'")[0][0] == 2


# Blank text, the same on every server -----------------------------------------------------------

TEXT_COLUMNS = (
    ("method", "name", "method_stated"),
    ("method", "procedure_ref", "method_stated"),
    ("evidence", "title", "methodevidence_stated"),
    ("evidence", "report_ref", "methodevidence_stated"),
    ("evidence", "statement", "methodevidence_stated"),
    ("correction", "reason", "methodcorrection_reason"),
)


versions = itertools.count(1)


def insert_text(reg, table, name, value):
    if table == "method":
        return raw_method(reg, version=next(versions), **{name: value})
    method_id = raw_method(reg, version=next(versions))
    if table == "evidence":
        return raw_evidence(reg, method_id, **{name: value})
    return raw_correction(reg, method_id, 5, past_rules=True, **{name: value})  # the constraint


@pytest.mark.parametrize(("table", "name", "constraint"), TEXT_COLUMNS)
def test_text_that_is_only_a_no_break_space_is_blank_on_every_server(reg, table, name, constraint):
    with pytest.raises(REFUSED, match=constraint):
        insert_text(reg, table, name, "\u00a0")
    with pytest.raises(REFUSED, match=constraint):
        insert_text(reg, table, name, " \t \u3000 \u2003")
    with pytest.raises(REFUSED, match=constraint):
        insert_text(reg, table, name, "")
    insert_text(reg, table, name, " Given ")  # text that says something is accepted


def test_every_whitespace_code_point_is_blank_to_the_database_as_it_is_to_python(reg):
    from_python = {code for code in range(0x110000) if chr(code).isspace()}
    assert from_python == set(WHITESPACE_CODE_POINTS)  # one list, in the model and the database
    accepted = []
    for number, code in enumerate(sorted(from_python), start=1):
        assert is_blank(chr(code) * 2)
        try:
            raw_method(reg, name=chr(code) * 2, version=number)
        except REFUSED:
            continue
        accepted.append(hex(code))
    assert not accepted, f"the database accepts these as a name: {accepted}"
    for code in (0x200B, 0x200C, 0x2060, 0xFEFF, 0x180E, ord("a")):  # not whitespace to Python
        assert not is_blank(chr(code))
        raw_method(reg, name=chr(code), version=100 + code % 1000 + len(hex(code)))


def test_no_rule_of_the_register_reads_the_servers_locale():
    """The blank-text rule names its code points: no check constraint or trigger function
    of the register uses a class that follows the server's locale, or a bare comparison with ''."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid IN ('catalog_method'::regclass, 'catalog_methodevidence'::regclass, "
            "'catalog_methodcorrection'::regclass) AND contype = 'c'"
        )
        sources = dict(cursor.fetchall())
        cursor.execute(
            "SELECT proname, prosrc FROM pg_proc WHERE proname LIKE 'catalog\\_method\\_%'"
        )
        sources.update(cursor.fetchall())
    assert any("stated" in name for name in sources)
    assert any(name.startswith("catalog_method_") for name in sources)
    for name, source in sources.items():
        for forbidden in (
            "\\s",
            "\\S",
            "[[:space:]]",
            "[[:blank:]]",
            "<> ''",
            "!= ''",
            "btrim",
            "trim(",
        ):
            assert forbidden not in source, f"{name} uses {forbidden}"
    regexes = [source for name, source in sources.items() if "stated" in name or "reason" in name]
    assert all("\\u00a0" in source.lower() for source in regexes), regexes
