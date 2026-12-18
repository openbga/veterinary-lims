"""A critical mark and each call belong to the value revision, never just the order."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import F
from django.utils import timezone

from authorizations.tests.helpers import authorize
from catalog.intervals import NO_UNIT, create_interval, update_interval
from catalog.lab_tests import update_component
from core.models import AuditEvent
from reports.content import read_accession
from reports.tests.conftest import laboratory, release  # noqa: F401
from results import calls
from results.call_selectors import uncalled_results
from results.models import CallLine, Result, ResultCall
from results.tests.conftest import enter, review
from results.tests.test_calculations import calculated  # noqa: F401
from results.tests.test_intervals import interval  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "typed, ordinary, critical",
    [
        ("1.0", "low", ""),
        ("0.9", "low", "low"),
        ("<1.0", "low", "low"),
        ("<1.1", "low", ""),
        (">0.1", "", ""),
        ("8.0", "high", ""),
        ("8.1", "high", "high"),
        (">8.0", "high", "high"),
        (">7.9", "high", ""),
        ("<8.1", "", ""),
    ],
)
def test_exact_and_qualified_crossings(
    tech,
    order,
    interval,  # noqa: F811
    typed,
    ordinary,
    critical,  # noqa: F811
):
    configured = interval("ALB", "2.0", "7.0", critical_low="1.000", critical_high="8.000")
    enter(tech, order, {"ALB": typed})
    result = order.results.get()
    for row in (result, result.revisions.get()):
        assert (row.flag, row.critical_flag) == (ordinary, critical)
        assert (str(row.critical_low), str(row.critical_high)) == ("1.000", "8.000")
        assert (row.interval_id, row.interval_revision) == (configured.pk, 1)
    assert uncalled_results(tech).exists() is bool(critical)


def test_only_an_applicable_same_unit_comparison_can_mark_a_result(
    order,
    tech,
    sup,
    interval,  # noqa: F811
    mmol,
    value,  # noqa: F811
):
    line = order.test.components.get(code="ALB")
    update_component(
        actor=sup,
        component_id=line.pk,
        expected_revision=line.revision,
        unit=mmol,
        reason="Change the unit for later orders.",
    )
    interval("ALB", high="2.0", critical_high="3.00", is_demo=True)
    interval("GLU", low="0.1", critical_low="0.00")
    enter(
        tech,
        order,
        {
            "ALB": "4.1",
            "GLU": ("not done", "Invented reason."),
            "RATIO": "100",
            "HW": value("POS").pk,
            "NOTE": "Synthetic note",
        },
    )
    other = order.results.get(component__code="ALB")
    assert other.judgement == "other_unit" and other.interval_is_demo
    assert str(other.critical_high) == "3.00" and other.interval_unit_symbol == "mmol/L"
    assert not order.results.exclude(critical_flag="").exists()
    assert (
        not order.results.exclude(pk=other.pk)
        .exclude(critical_low=None, critical_high=None)
        .exists()
    )
    assert not uncalled_results(tech).exists()


def test_a_later_limit_never_reclassifies_an_old_value(tech, sup, order, interval):  # noqa: F811
    enter(tech, order, {"RATIO": "10"})
    configured = interval("RATIO", low="1", critical_high="9.00")
    result = order.results.get()
    assert not result.critical_flag and not uncalled_results(tech).exists()
    enter(tech, order, {"RATIO": "11"}, reason="Synthetic correction.")
    update_interval(
        actor=sup,
        interval_id=configured.pk,
        expected_revision=1,
        reason="Check source.",
        source="Corrected invented source",
    )
    first, current = result.revisions.all()
    assert first.critical_high is None and not first.critical_flag
    assert current.critical_flag == "high" and current.flag == ""
    assert current.interval_revision == 1 and str(current.critical_high) == "9.00"
    assert uncalled_results(tech).get().pk == result.pk
    enter(tech, order, {"RATIO": ("not done", "Unavailable.")}, reason="Correct line.")
    assert not uncalled_results(tech).exists()
    assert result.revisions.get(number=2).critical_flag == "high"


@pytest.fixture
def marked(order, tech, interval):  # noqa: F811
    interval("RATIO", low="1", high="9", critical_high="10.00", is_demo=True)
    enter(tech, order, {"RATIO": "11", "NOTE": "Synthetic private value."})
    return order.results.get(component__code="RATIO").revisions.get()


def call_data(tech, marked, **changes):
    return {
        "actor": tech,
        "accession_id": marked.result.order.accession_id,
        "revision_ids": [marked.pk],
        "recipient": "Example Riley Lake",
        "called_at": timezone.now(),
        "method": "phone",
        "read_back": False,
    } | changes


def test_one_call_can_cover_multiple_results_and_never_exposes_personal_details_in_audit(
    tech, sup, order, marked
):
    note = order.results.get(component__code="NOTE").revisions.get()
    data = call_data(tech, marked, revision_ids=[marked.pk, note.pk])
    first = calls.record_call(**data)
    assert first.caller == first.recorded_by == tech and not first.read_back
    assert first.called_at == data["called_at"] <= first.recorded_at
    assert not uncalled_results(tech).exists()
    assert set(first.lines.values_list("revision_id", flat=True)) == {marked.pk, note.pk}
    second = calls.record_call(
        **(
            data
            | {
                "actor": sup,
                "replaces_id": first.pk,
                "read_back": True,
                "reason": "Private correction reason.",
                "revision_ids": [note.pk],
            }
        )
    )
    assert second.recorded_by == sup and second.caller == tech
    assert second.read_back and second.replaces == first
    assert uncalled_results(tech).get() == marked.result
    assert first.lines.count() == 2 and first.recipient == second.recipient
    events = AuditEvent.objects.filter(object_type="results.resultcall")
    assert events.count() == 2
    assert events.get(action="resultcall.recorded").actor == tech
    corrected = events.get(action="resultcall.corrected")
    assert corrected.actor == sup
    for event in events:
        assert event.reason == "" and not event.before
        assert set(event.after) == {"accession", "replaces", "revisions"}
    assert corrected.after["replaces"] == first.pk
    assert corrected.after["revisions"] == [note.pk]


def test_repeated_calls_and_withdrawals_are_independent(tech, marked):
    data = call_data(tech, marked)
    first = calls.record_call(**data)
    second = calls.record_call(**(data | {"method": "in_person", "read_back": True}))
    for call in (first, second):
        values = data | {"replaces_id": call.pk, "withdraw": True, "reason": "Logged in error."}
        withdrawn = calls.record_call(**values)
        assert withdrawn.withdrawn and not withdrawn.lines.exists()
        assert uncalled_results(tech).exists() is (call == second)
        with pytest.raises(ValidationError, match="already been corrected"):
            calls.record_call(**values)
    assert ResultCall.objects.count() == 4


def test_correction_keeps_earlier_value_while_new_revision_reopens_the_queue(tech, order, marked):
    data = call_data(tech, marked)
    first = calls.record_call(**data)
    enter(tech, order, {"RATIO": "12"}, reason="A new value.")
    current = uncalled_results(tech).get()
    assert current.revision == 2
    with pytest.raises(ValidationError, match="corrected before the call time"):
        calls.record_call(**(data | {"called_at": timezone.now()}))
    correction = calls.record_call(
        **(data | {"replaces_id": first.pk, "reason": "Correct read-back.", "read_back": True})
    )
    assert correction.lines.get().revision == marked
    assert uncalled_results(tech).get() == current
    calls.record_call(**call_data(tech, current.revisions.get(number=2)))
    assert not uncalled_results(tech).exists()


@pytest.mark.parametrize("corrected, still_critical", [("12", True), ("5", False)])
def test_a_critical_value_given_before_its_correction_can_still_be_logged(
    tech, sup, order, marked, corrected, still_critical
):
    note = order.results.get(component__code="NOTE").revisions.get()
    given_at = timezone.now()  # the call: after the critical entry, before its correction
    enter(
        sup,
        order,
        {"RATIO": corrected, "NOTE": "Another synthetic note."},
        reason="Corrected after the call.",
    )
    current = marked.result.revisions.get(number=2)
    assert current.changed_at > given_at
    assert uncalled_results(tech).exists() is still_critical
    with pytest.raises(ValidationError, match="corrected before the call time"):
        calls.record_call(**call_data(tech, marked, called_at=timezone.now()))
    with pytest.raises(ValidationError, match="selected result changed"):
        calls.record_call(**call_data(tech, note, called_at=given_at))
    with pytest.raises(ValidationError, match="one revision of each line"):
        calls.record_call(
            **call_data(tech, marked, called_at=given_at, revision_ids=[marked.pk, current.pk])
        )
    assert not ResultCall.objects.exists()
    call = calls.record_call(**call_data(tech, marked, called_at=given_at))
    assert call.lines.get().revision == marked
    # A call about the earlier value never covers the correction.
    waiting = [(row.pk, row.revision) for row in uncalled_results(tech)]
    assert waiting == ([(marked.result_id, 2)] if still_critical else [])


def test_a_calculation_with_an_identical_display_value_gets_a_new_mark(
    tech,
    sup,
    calculated,  # noqa: F811
    dog,  # noqa: F811
    serology,
):
    authorize(sup, tech, serology)  # the calculated test's section
    create_interval(
        actor=sup,
        component=calculated.test.components.get(code="R"),
        species=dog,
        low="0.1",
        critical_high="0.600",
        valid_from=date(2000, 1, 1),
        source="Synthetic ratio",
        unit_shown=NO_UNIT,
    )
    enter(tech, calculated, {"A": "5", "B": "8"})
    result = uncalled_results(tech).get()
    assert result.value_text == "0.62"
    calls.record_call(**call_data(tech, result.revisions.get()))
    enter(tech, calculated, {"A": "4.96"}, reason="Corrected an input.")
    new = uncalled_results(tech).get()
    assert (new.pk, new.revision, new.value_text) == (result.pk, 2, result.value_text)
    assert new.changed_at == new.revisions.get(number=2).changed_at


def test_a_call_is_never_a_review_or_release_gate(
    tech,
    reviewer,
    order,
    complete_order_of,
    interval,  # noqa: F811
    laboratory,  # noqa: F811
):
    interval("ALB", low="0.1", critical_high="1")
    done = complete_order_of(order)
    review(reviewer, done)
    marked = uncalled_results(tech).get()
    assert marked.order.status == "reviewed"
    version = release(reviewer, order.accession).version
    original = (version.content, bytes(version.pdf))
    before = read_accession(order.accession_id).content
    assert "critical" not in version.content.lower()
    call = calls.record_call(**call_data(tech, marked.revisions.get()))
    assert read_accession(order.accession_id).content == before
    version.refresh_from_db()
    assert (version.content, bytes(version.pdf)) == original
    assert call.recipient not in version.content
    order.refresh_from_db()
    assert order.status == "reviewed" and order.revision == marked.order.revision


def test_bad_calls_never_append(tech, marked):
    for changes in (
        {"revision_ids": []},
        {"revision_ids": [True]},
        {"revision_ids": [marked.pk, marked.pk]},
        {"recipient": "\u00a0"},
        {"recipient": "R" * 201},
        {"recipient": "R\x00"},
        {"method": "email"},
        {"called_at": datetime(2026, 1, 1)},
        {"called_at": timezone.now() + timedelta(minutes=1)},
        {"called_at": marked.changed_at - timedelta(minutes=1)},
        {"read_back": None},
        {"read_back": "false"},
        {"reason": "No earlier call."},
        {"withdraw": True},
    ):
        with pytest.raises(ValidationError):
            calls.record_call(**call_data(tech, marked, **changes))
    assert not ResultCall.objects.exists()
    assert uncalled_results(tech).get() == marked.result


def test_wrong_role_and_unrelated_accessions_are_refused(
    tech, cs, order, marked, make_user, clinic, receive, rex
):
    other = receive(animals=[rex])
    with pytest.raises(ValidationError, match="selected result changed"):
        calls.record_call(**call_data(tech, marked, accession_id=other.pk))
    for actor in (cs, make_user("visitor"), make_user("portal", "supervisor", client=clinic)):
        with pytest.raises(PermissionDenied):
            calls.record_call(**call_data(actor, marked))
    call = calls.record_call(**call_data(tech, marked))
    different = make_user("colleague", "technologist")
    with pytest.raises(PermissionDenied):
        calls.record_call(**call_data(different, marked, replaces_id=call.pk, reason="Edit."))
    assert ResultCall.objects.count() == 1


def test_audit_failure_rolls_back_call_and_links(monkeypatch, tech, marked):
    def fail(**kwargs):
        assert CallLine.objects.filter(call=kwargs["obj"]).exists()
        raise RuntimeError("Interrupted audit")

    monkeypatch.setattr(calls, "record_event", fail)
    with pytest.raises(RuntimeError, match="Interrupted audit"):
        calls.record_call(**call_data(tech, marked))
    assert not ResultCall.objects.exists() and not CallLine.objects.exists()
    assert uncalled_results(tech).get() == marked.result


def test_postgres_refuses_changes_partial_links_and_critical_copy_drift(tech, marked, order):
    call = calls.record_call(**call_data(tech, marked))
    note = order.results.get(component__code="NOTE").revisions.get()
    with pytest.raises(IntegrityError, match="kept as recorded"), transaction.atomic():
        ResultCall.objects.filter(pk=call.pk).update(read_back=True)
    with pytest.raises(IntegrityError, match="kept as recorded"), transaction.atomic():
        call.lines.all().delete()
    with pytest.raises(IntegrityError, match="Cannot add results"), transaction.atomic():
        CallLine.objects.create(call=call, revision=note)
    with pytest.raises(IntegrityError, match="all selected"), transaction.atomic():
        ResultCall.objects.create(
            accession=call.accession,
            caller=tech,
            recorded_by=tech,
            recipient="Example",
            method="phone",
            called_at=timezone.now(),
            read_back=True,
            line_count=1,
        )
        with connection.cursor() as cursor:
            cursor.execute("SET CONSTRAINTS results_call_complete IMMEDIATE")
    for values in ({"critical_flag": ""}, {"critical_high": Decimal("10.0")}):
        with pytest.raises(IntegrityError, match="exact critical limits"), transaction.atomic():
            Result.objects.filter(pk=marked.result_id).update(revision=F("revision") + 1, **values)


def test_database_requires_the_given_revision_on_the_same_accession(
    tech, sup, marked, receive, rex, order
):
    other = receive(animals=[rex])
    fields = {
        "caller": tech,
        "recorded_by": tech,
        "recipient": "Example",
        "method": "phone",
        "called_at": timezone.now(),
        "read_back": False,
        "line_count": 1,
    }
    with pytest.raises(IntegrityError, match="a saved result"), transaction.atomic():
        wrong = ResultCall.objects.create(accession=other, **fields)
        CallLine.objects.create(call=wrong, revision=marked)
    original = calls.record_call(**call_data(tech, marked))
    with (
        pytest.raises(IntegrityError, match="keeps the accession and caller"),
        transaction.atomic(),
    ):
        ResultCall.objects.create(
            accession=order.accession,
            replaces=original,
            reason="Wrong caller.",
            **(fields | {"caller": sup, "recorded_by": sup}),
        )
    enter(sup, order, {"RATIO": "13"}, reason="Corrected the value.")
    with pytest.raises(IntegrityError, match="a saved result"), transaction.atomic():
        stale = ResultCall.objects.create(
            accession=order.accession, **(fields | {"called_at": timezone.now()})
        )
        CallLine.objects.create(call=stale, revision=marked)
    assert ResultCall.objects.get() == original
    assert original.lines.get().revision == marked


def test_database_takes_an_earlier_critical_revision_only_before_its_correction(
    tech, sup, order, marked
):
    note = order.results.get(component__code="NOTE").revisions.get()
    given_at = timezone.now()
    enter(
        sup,
        order,
        {"RATIO": "12", "NOTE": "Another synthetic note."},
        reason="Corrected after the call.",
    )
    fields = {
        "accession": order.accession,
        "caller": tech,
        "recorded_by": tech,
        "recipient": "Example",
        "method": "phone",
        "called_at": given_at,
        "read_back": False,
        "line_count": 1,
    }

    def link(revision, **changes):
        return CallLine.objects.create(
            call=ResultCall.objects.create(**(fields | changes)), revision=revision
        )

    with pytest.raises(IntegrityError, match="a saved result"), transaction.atomic():
        link(marked, called_at=timezone.now())  # the correction came before this call
    with pytest.raises(IntegrityError, match="a saved result"), transaction.atomic():
        link(note)  # an earlier value that was never critical
    assert link(marked).call.called_at == given_at
