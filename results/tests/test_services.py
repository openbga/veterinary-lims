"""results.services: entering values of each kind, not done, the comment, changes with a reason,
completion, the order's and the accession's status, who may enter, typed arguments, the claim of
what the page showed, and the audit events."""

from decimal import Decimal

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from accessions.models import Accession, Status
from accessions.order_models import OrderedTest, OrderStatus
from accessions.tests.order_fixtures import cancel, messages
from catalog.choice_lists import update_choice_value
from catalog.models import ChoiceValue, Unit
from catalog.services import update_unit
from core.models import AuditEvent
from results import services
from results.models import Judgement, OrderComment, Result, ResultRevision
from results.selectors import order_history, order_results, value_authors
from results.services import Line, ShownClaim, save_results
from results.tests.conftest import (
    ENTRANTS,
    NOT_ENTRANTS,
    as_lines,
    claim_now,
    complete,
    enter,
    reviewed_through_review,
    write_comment,
)

pytestmark = pytest.mark.django_db


def line_of(order, code):
    return Result.objects.get(order=order, component__code=code)


# --- Entering -----------------------------------------------------------------------------------


def test_each_kind_is_kept_as_typed(tech, order, value):
    saved = enter(
        tech,
        order,
        {"ALB": " 31.5 ", "GLU": "<0.50", "RATIO": "-0", "HW": value("POS").pk, "NOTE": "Lipaemic"},
    )
    assert [r.component.code for r in saved.results] == ["ALB", "GLU", "RATIO", "HW", "NOTE"]
    alb = line_of(order, "ALB")
    assert (alb.value_text, alb.qualifier, alb.value_decimal) == ("31.5", "", Decimal("31.5"))
    assert alb.unit_symbol == "g/L" and alb.revision == 1
    glu = line_of(order, "GLU")
    assert (glu.value_text, glu.qualifier, str(glu.value_decimal)) == ("<0.50", "<", "0.50")
    ratio = line_of(order, "RATIO")
    assert ratio.value_text == "-0" and str(ratio.value_decimal) == "0"
    assert ratio.unit_id is None and ratio.unit_symbol == ""
    hw = line_of(order, "HW")
    assert hw.value_text == "Positive" and hw.choice == value("POS")
    assert hw.judgement == Judgement.NOT_JUDGED and hw.collected_on is None
    assert line_of(order, "NOTE").value_text == "Lipaemic"
    assert ResultRevision.objects.filter(result__order=order, number=1).count() == 5


def test_a_number_is_judged_and_says_when_no_interval_matches(tech, order, specimen):
    enter(tech, order, {"ALB": "31.5"})
    alb = line_of(order, "ALB")
    assert alb.judgement == Judgement.NO_INTERVAL and alb.flag == ""
    assert alb.collected_on == specimen.collection_date
    assert alb.age_days is not None and alb.interval_revision is None


def test_the_first_save_starts_the_order_and_the_accession(tech, order):
    enter(tech, order, {"NOTE": "Haemolysed"})
    order.refresh_from_db()
    assert order.status == OrderStatus.IN_PROGRESS and order.revision == 2
    assert Accession.objects.get(pk=order.accession_id).status == Status.IN_PROGRESS
    actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"result.entered", "orderedtest.results_started", "accession.status_followed"} <= actions


def test_not_done_keeps_its_reason_and_no_value(tech, order):
    enter(tech, order, {"GLU": ("not done", "Insufficient sample volume.")})
    glu = line_of(order, "GLU")
    assert glu.not_done_reason == "Insufficient sample volume."
    assert glu.value_text == "" and glu.value_decimal is None and glu.judgement == "not_judged"


def test_a_value_and_a_reason_for_not_doing_it_are_refused_together(tech, order):
    lines = as_lines(order, {"GLU": "5.1"})
    key = next(iter(lines))
    lines[key] = Line(value="5.1", not_done="No sample")
    with pytest.raises(ValidationError) as exc:
        save_results(
            actor=tech, order_id=order.pk, expected_revision=1, lines=lines, shown=claim_now(order)
        )
    assert services.BOTH in messages(exc)
    assert not Result.objects.exists()


@pytest.mark.parametrize(
    ("typed", "message"),
    [
        ("1e3", "exponent"),
        ("1,5", "thousands"),
        ("٣", "digits 0 to 9"),
        ("+5", "plus sign"),
        ("<", "number after <"),
        ("< ", "number after <"),
        ("<=5", "one < or >"),
        ("≤5", "≤ and ≥"),
        (".5", "zero before the point"),
        ("1 000", "without spaces"),
        ("5.123", "at most 1"),
        ("1" * 13, "12 digits"),
        ("1" * 41, "40 characters"),
        ("NaN", "Enter a number"),
        ("Infinity", "Enter a number"),
    ],
)
def test_numbers_at_the_edges_are_refused_with_what_to_change(tech, order, typed, message):
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"ALB": typed})
    assert any(message in text for text in messages(exc)), messages(exc)
    assert not Result.objects.exists()


@pytest.mark.parametrize(
    ("typed", "number"),
    [("0", "0"), ("-0", "0"), ("-0.0", "0.0"), ("1000", "1000"), ("> 100", "100"), ("0.5", "0.5")],
)
def test_numbers_at_the_edges_that_are_kept(tech, order, typed, number):
    enter(tech, order, {"ALB": typed})
    alb = line_of(order, "ALB")
    assert alb.value_text == typed.strip() and str(alb.value_decimal) == number


def test_a_whole_number_line_refuses_places(tech, order):
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"RATIO": "2.0"})
    assert "whole numbers" in " ".join(messages(exc))


def test_a_choice_from_another_list_or_retired_is_refused(tech, sup, order, value, posneg):
    other = ChoiceValue.objects.create(
        choice_list=posneg, code="WEAK", label="Weak", order=3, is_active=False
    )
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"HW": other.pk})
    assert services.CHOICE_NOT_OFFERED in messages(exc)


# --- Changes ------------------------------------------------------------------------------------


def test_a_change_needs_a_reason_and_keeps_the_earlier_value(tech, sup, order):
    enter(tech, order, {"ALB": "31.5"})
    with pytest.raises(ValidationError) as exc:
        enter(sup, order, {"ALB": "33.0"})
    assert services.REASON_NEEDED in messages(exc)
    enter(sup, order, {"ALB": "33.0"}, reason="Transcription error corrected.")
    alb = line_of(order, "ALB")
    assert alb.value_text == "33.0" and alb.revision == 2 and alb.entered_by == tech
    assert alb.changed_by == sup
    first, second = ResultRevision.objects.filter(result=alb).order_by("number")
    assert first.value_text == "31.5" and first.reason == ""
    assert second.value_text == "33.0" and second.reason == "Transcription error corrected."
    assert value_authors(order) == {tech.pk, sup.pk}
    titles = [entry.title for entry in order_history(order)]
    assert titles.count("Result changed") == 1


def test_the_same_number_written_otherwise_is_no_change(tech, order):
    enter(tech, order, {"GLU": "5.1"})
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"GLU": "5.10"})
    assert services.NOTHING_CHANGED in messages(exc)


def test_a_saved_line_is_not_emptied(tech, order):
    enter(tech, order, {"ALB": "31.5"})
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"ALB": ""}, reason="Removing it.")
    assert services.KEEP_LINE in messages(exc)


def test_a_reason_without_a_change_is_refused(tech, order):
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"ALB": "31.5"}, reason="Why not.")
    assert services.REASON_UNUSED in messages(exc)


def test_the_comment_is_written_then_changed_with_a_reason(tech, order):
    enter(tech, order, {}, comment="Sample slightly lipaemic.")
    assert OrderComment.objects.get(order=order).text == "Sample slightly lipaemic."
    with pytest.raises(ValidationError):
        enter(tech, order, {}, comment="Sample lipaemic.")
    enter(tech, order, {}, comment="Sample lipaemic.", reason="Wording.")
    note = OrderComment.objects.get(order=order)
    assert note.revision == 2
    event = AuditEvent.objects.get(action="ordercomment.changed")
    assert event.before["text"] == "Sample slightly lipaemic." and event.reason == "Wording."


def test_the_comment_is_stored_with_lf_and_compared_after_the_same_normalization(tech, order):
    write_comment(tech, order, "Line one.\r\nLine two.\rLine three.")
    comment = OrderComment.objects.get(order=order)
    assert comment.text == "Line one.\nLine two.\nLine three."
    with pytest.raises(ValidationError) as exc:
        write_comment(tech, order, " Line one.\r\nLine two.\r\nLine three.\r\n", reason="Same.")
    assert services.COMMENT_UNCHANGED in messages(exc)
    with pytest.raises(ValidationError) as exc:
        write_comment(tech, order, "", reason="")
    assert services.COMMENT_REASON_NEEDED in messages(exc)
    write_comment(tech, order, "", reason="Cleared: the note belongs to another order.")
    comment.refresh_from_db()
    assert (comment.text, comment.revision) == ("", 2)


def test_the_comment_is_its_own_record_beside_the_results(tech, sup, order):
    """Writing the comment changes neither the order's revision nor its status; a save against an
    earlier revision of the comment is refused; a first comment takes no reason."""
    with pytest.raises(ValidationError) as exc:
        write_comment(tech, order, "First.", reason="Why not.")
    assert services.COMMENT_REASON_UNUSED in messages(exc)
    write_comment(tech, order, "First.")
    write_comment(sup, order, "Second.", reason="Wording.")
    order.refresh_from_db()
    assert (order.revision, order.status) == (1, OrderStatus.ORDERED)
    with pytest.raises(ValidationError) as exc:
        services.save_comment(
            actor=tech, order_id=order.pk, expected_revision=1, text="Mine.", reason="Mine."
        )
    assert services.COMMENT_CHANGED in messages(exc)
    assert OrderComment.objects.get(order=order).text == "Second."
    cancel(sup, order)
    with pytest.raises(ValidationError) as exc:
        write_comment(tech, order, "Late.", reason="Late.")
    assert services.CANCELLED_ORDER in messages(exc)


@pytest.mark.parametrize(
    "bad",
    [
        {"order_id": "1"},
        {"expected_revision": "0"},
        {"expected_revision": None},
        {"text": 5},
        {"text": None},
        {"reason": b"x"},
    ],
)
def test_comment_arguments_are_typed(tech, order, bad):
    values = {"actor": tech, "order_id": order.pk, "expected_revision": 0, "text": "Seen.", **bad}
    with pytest.raises(ValidationError):
        services.save_comment(**values)
    assert not OrderComment.objects.exists()


# --- Completion ---------------------------------------------------------------------------------


def test_complete_needs_every_line(tech, order, value):
    enter(tech, order, {"ALB": "31.5", "GLU": "5.10"})
    with pytest.raises(ValidationError) as exc:
        complete(tech, order)
    assert "RATIO, HW, NOTE" in " ".join(messages(exc))
    enter(tech, order, {"RATIO": "3", "HW": value("NEG").pk, "NOTE": ("not done", "No time.")})
    done = complete(tech, order)
    assert done.status == OrderStatus.COMPLETE
    with pytest.raises(ValidationError) as exc:
        complete(tech, order)
    assert services.ALREADY_COMPLETE in messages(exc)
    # A change after completion still needs a reason, and the order stays complete.
    enter(tech, order, {"ALB": "30.0"}, reason="Rerun after dilution.")
    assert OrderedTest.objects.get(pk=order.pk).status == OrderStatus.COMPLETE


# --- Refusals -----------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ENTRANTS)
def test_entrants_enter(make_result_user, order, role):
    enter(make_result_user(f"u-{role}", role), order, {"NOTE": "Seen."})


@pytest.mark.parametrize("role", NOT_ENTRANTS)
def test_others_are_refused_before_anything(make_user, order, role):
    with pytest.raises(PermissionDenied):
        enter(make_user(f"u-{role}", role), order, {"NOTE": "Seen."})
    with pytest.raises(PermissionDenied):
        save_results(actor=None, order_id=order.pk, expected_revision=1, lines={}, shown=None)


def test_a_cancelled_order_takes_no_results(tech, cs, order):
    cancel(cs, order)
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"NOTE": "Seen."})
    assert services.CANCELLED_ORDER in messages(exc)


def test_a_reviewed_order_takes_no_results(tech, order):
    reviewed_through_review(order, tech)  # Ruled (26): reviewed as the review item reviews
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"NOTE": "Seen."})
    assert services.REVIEWED in messages(exc)


def test_a_stale_page_saves_nothing(tech, order):
    enter(tech, order, {"NOTE": "Seen."})
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"ALB": "31.5"}, expected_revision=1)
    assert services.ORDER_CHANGED in messages(exc)


def test_a_corrected_unit_since_the_page_was_drawn_saves_nothing(tech, sup, order, grams):
    shown = claim_now(order)
    update_unit(actor=sup, unit_id=grams.pk, expected_revision=1, reason="Symbol.", symbol="g/dL")
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"ALB": "31.5"}, shown=shown)
    assert any("g/dL" in text for text in messages(exc))
    assert not Result.objects.exists()


def test_a_corrected_value_since_the_page_was_drawn_saves_nothing(tech, sup, order, value):
    shown = claim_now(order)
    pos = value("POS")
    update_choice_value(
        actor=sup, choice_value_id=pos.pk, expected_revision=1, reason="Wording.", label="Reactive"
    )
    with pytest.raises(ValidationError) as exc:
        enter(tech, order, {"HW": pos.pk}, shown=shown)
    assert any("Reactive" in text for text in messages(exc))


def test_the_claim_is_required_for_a_number_with_a_unit_and_a_choice(tech, order, value):
    for code, typed in (("ALB", "31.5"), ("HW", value("POS").pk)):
        with pytest.raises(ValidationError) as exc:
            enter(tech, order, {code: typed}, shown=ShownClaim({}, {}))
        assert services.SHOWN_MISSING in messages(exc)
    enter(tech, order, {"RATIO": "3", "NOTE": "Seen."}, shown=ShownClaim({}, {}))


@pytest.mark.parametrize(
    "bad",
    [
        {"order_id": "1"},
        {"order_id": True},
        {"expected_revision": "1"},
        {"expected_revision": 1.0},
        {"lines": [(1, Line("1"))]},
        {"lines": {"1": Line("1")}},
        {"lines": {1: ("1", "")}},
        {"shown": {"units": {}, "values": {}}},
        {"shown": ShownClaim({"1": 1}, {})},
        {"reason": b"x"},
    ],
)
def test_arguments_are_typed(tech, order, bad):
    values = {
        "actor": tech,
        "order_id": order.pk,
        "expected_revision": 1,
        "lines": {},
        "shown": ShownClaim({}, {}),
        **bad,
    }
    with pytest.raises(ValidationError):
        save_results(**values)


def test_a_float_is_never_a_number(tech, order):
    with pytest.raises(ValidationError):
        enter(tech, order, {"ALB": 31.5})


def test_results_read_in_print_order(tech, order):
    enter(tech, order, {"NOTE": "Seen.", "ALB": "31.5"})
    lines = order_results(OrderedTest.objects.select_related("test_revision").get(pk=order.pk))
    assert [line.component.code for line in lines] == ["ALB", "GLU", "RATIO", "HW", "NOTE"]
    assert [line.result is not None for line in lines] == [True, False, False, False, True]


def test_units_keep_their_symbol_when_saved(tech, sup, order, grams):
    enter(tech, order, {"ALB": "31.5"})
    update_unit(actor=sup, unit_id=grams.pk, expected_revision=1, reason="Symbol.", symbol="G/L")
    assert line_of(order, "ALB").unit_symbol == "g/L"
    assert Unit.objects.get(pk=grams.pk).symbol == "G/L"
