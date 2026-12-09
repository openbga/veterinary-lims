"""The database's rules of results (migration 0002) against raw SQL and queryset writes that bypass
the services: identity kept, nothing deleted, revisions append-only and numbered without a gap, a
line's values always those of its latest revision when the transaction commits, the line one of
the order's test revision with its kind, unit and list, the isolation refusal; and the CHECK
constraints of 0001. Each test commits, so the deferred checks run."""

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction

from accessions.order_models import OrderedTest
from catalog.models import ChoiceValue
from results.models import OrderComment, Result, ResultRevision
from results.tests.conftest import enter

pytestmark = pytest.mark.django_db(transaction=True)


def sql(statement, params=()):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(statement, params)


def refused(statement, params=(), match=""):
    with pytest.raises(DatabaseError) as exc:
        sql(statement, params)
    assert match in str(exc.value), str(exc.value)


# A revision copying its result's row as it stands, number 2, reason given.
REVISION_FROM_RESULT = (
    "INSERT INTO results_resultrevision (result_id, number, kind, reason, changed_at, "
    "changed_by_id, value_text, qualifier, value_decimal, not_done_reason, unit_id, "
    "unit_symbol, collected_on, age_days, judgement, interval_revision, interval_low, "
    "interval_high, interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo) "
    "SELECT id, 2, kind, 'Corrected by hand.', changed_at, changed_by_id, value_text, "
    "qualifier, value_decimal, not_done_reason, unit_id, unit_symbol, collected_on, "
    "age_days, judgement, interval_revision, interval_low, interval_high, "
    "interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo "
    "FROM results_result WHERE id = %s"
)


@pytest.fixture
def saved(tech, order, value):
    enter(tech, order, {"ALB": "31.5", "HW": value("POS").pk, "NOTE": "Lipaemic"})
    return Result.objects.get(order=order, component__code="ALB")


def test_a_saved_line_commits_with_its_revision(saved):
    assert saved.revisions.count() == 1


def test_a_value_changed_without_its_revision_is_refused_at_commit(saved):
    refused(
        "UPDATE results_result SET value_text = '99', value_decimal = 99, revision = revision + 1 "
        "WHERE id = %s",
        [saved.pk],
        "latest revision",
    )
    refused(
        "UPDATE results_result SET value_text = '99', value_decimal = 99 WHERE id = %s",
        [saved.pk],
        "next revision",
    )
    assert Result.objects.get(pk=saved.pk).value_text == "31.5"


def test_a_change_with_its_revision_is_accepted(saved, tech):
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE results_result SET value_text = '30.0', value_decimal = 30.0, "
            "revision = 2 WHERE id = %s",
            [saved.pk],
        )
        cursor.execute(
            "INSERT INTO results_resultrevision (result_id, number, kind, reason, changed_at, "
            "changed_by_id, value_text, qualifier, value_decimal, not_done_reason, unit_id, "
            "unit_symbol, collected_on, age_days, judgement, interval_revision, interval_low, "
            "interval_high, interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo) "
            "SELECT id, 2, kind, 'Corrected by hand.', changed_at, changed_by_id, value_text, "
            "qualifier, value_decimal, not_done_reason, unit_id, unit_symbol, collected_on, "
            "age_days, judgement, interval_revision, interval_low, interval_high, "
            "interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo "
            "FROM results_result WHERE id = %s",
            [saved.pk],
        )
    assert Result.objects.get(pk=saved.pk).revision == 2


def test_a_value_written_otherwise_is_a_different_value(saved):
    """31.50 and 31.5 compare equal as numbers; the revision keeps the places typed, so the
    result must hold the same places."""
    with pytest.raises(DatabaseError) as exc:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE results_result SET value_decimal = 31.50, revision = 2 WHERE id = %s",
                [saved.pk],
            )
            head, tail = REVISION_FROM_RESULT.rsplit("value_decimal,", 1)
            cursor.execute(f"{head}31.5,{tail}", [saved.pk])
    assert "records its result" in str(exc.value)


def test_revisions_are_never_changed_or_deleted(saved):
    revision = saved.revisions.get()
    refused("UPDATE results_resultrevision SET reason = 'x' WHERE id = %s", [revision.pk], "never")
    refused("DELETE FROM results_resultrevision WHERE id = %s", [revision.pk], "never")
    with pytest.raises(DatabaseError):
        with transaction.atomic():
            ResultRevision.objects.filter(pk=revision.pk).update(reason="x")


def test_a_revision_beyond_its_result_or_with_a_gap_is_refused(saved):
    insert = (
        "INSERT INTO results_resultrevision (result_id, number, kind, reason, changed_at, "
        "changed_by_id, value_text, qualifier, value_decimal, not_done_reason, unit_id, "
        "unit_symbol, collected_on, age_days, judgement, interval_revision, interval_low, "
        "interval_high, interval_unit_symbol, interval_is_demo, flag, choice_id, is_demo) "
        "SELECT id, %s, kind, 'A change.', changed_at, changed_by_id, value_text, qualifier, "
        "value_decimal, not_done_reason, unit_id, unit_symbol, collected_on, age_days, "
        "judgement, interval_revision, interval_low, interval_high, interval_unit_symbol, "
        "interval_is_demo, flag, choice_id, is_demo FROM results_result WHERE id = %s"
    )
    refused(insert, [3, saved.pk], "without a gap")
    refused(insert, [2, saved.pk], "records its result")


def test_a_revision_records_the_write_it_follows_and_the_next_change_waits_for_it(
    order, tech, pathologist
):
    """Within one transaction: a first revision by another person or with other values is
    refused when written, and a result changes again only once its last revision is kept."""
    insert = (
        "INSERT INTO results_result (order_id, component_id, kind, value_text, qualifier, "
        "not_done_reason, unit_symbol, judgement, interval_unit_symbol, interval_is_demo, flag, "
        "revision, entered_at, entered_by_id, changed_at, changed_by_id, is_demo) "
        "SELECT %s, %s, 'text', 'Clear', '', '', '', 'not_judged', '', false, '', 1, now(), %s, "
        "now(), %s, false RETURNING id"
    )
    note = order.test.components.get(code="NOTE").pk
    with pytest.raises(DatabaseError, match="only once the revision of its last change"):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(insert, [order.pk, note, tech.pk, tech.pk])
            [result_id] = cursor.fetchone()
            cursor.execute(
                "UPDATE results_result SET value_text = 'Cloudy', revision = 2 WHERE id = %s",
                [result_id],
            )
    first = REVISION_FROM_RESULT.replace("SELECT id, 2,", "SELECT id, 1,")
    for replaced in ("changed_by_id, value_text,", "value_text, qualifier,"):
        head, tail = first.rsplit(replaced, 1)
        changed = (
            f"{pathologist.pk}, value_text,"
            if replaced.startswith("changed_by")
            else "'Cloudy', qualifier,"
        )
        with pytest.raises(DatabaseError, match="records its result"):
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(insert, [order.pk, note, tech.pk, tech.pk])
                [result_id] = cursor.fetchone()
                cursor.execute(f"{head}{changed}{tail}", [result_id])
    assert not Result.objects.filter(order=order).exists()


@pytest.mark.parametrize(
    ("assignment", "match"),
    [
        ("value_decimal = 31.4999999", "the number its text writes"),
        ("value_text = '31.5 '", "plain decimal"),
        ("value_text = '<31.5'", "qualifier written before it"),
        ("value_text = '+31.5'", "plain decimal"),
        ("unit_symbol = 'mg/dL'", "unit's symbol"),
    ],
)
def test_a_number_agrees_with_its_text_and_its_unit_symbol(saved, assignment, match):
    refused(
        f"UPDATE results_result SET {assignment}, revision = revision + 1 WHERE id = %s",
        [saved.pk],
        match,
    )


def test_a_choice_keeps_its_value_label_when_chosen_and_a_later_label_leaves_it(
    saved, order, value, sup
):
    from catalog.choice_lists import update_choice_value

    hw = Result.objects.get(order=order, component__code="HW")
    refused(
        "UPDATE results_result SET value_text = 'Negative', revision = revision + 1 WHERE id = %s",
        [hw.pk],
        "value's label",
    )
    pos = value("POS")
    update_choice_value(
        actor=sup,
        choice_value_id=pos.pk,
        expected_revision=pos.revision,
        reason="Clarify the synthetic label.",
        label="Reactive",
    )
    hw.refresh_from_db()
    assert hw.value_text == "Positive"


def test_results_are_never_deleted_and_keep_their_identity(saved, order, tech):
    refused("DELETE FROM results_result WHERE id = %s", [saved.pk], "never deleted")
    other = Result.objects.exclude(pk=saved.pk).filter(order=order).first()
    for column, value in (
        ("component_id", other.component_id),
        ("kind", "text"),
        ("entered_by_id", tech.pk + 1000),
    ):
        refused(
            f"UPDATE results_result SET {column} = %s, revision = revision + 1 WHERE id = %s",
            [value, saved.pk],
        )


def test_a_line_must_be_one_of_the_order_revision(saved, order, chem):
    other_component = chem.components.first()
    refused(
        "INSERT INTO results_result (order_id, component_id, kind, value_text, qualifier, "
        "not_done_reason, unit_symbol, judgement, interval_unit_symbol, interval_is_demo, flag, "
        "revision, entered_at, entered_by_id, changed_at, changed_by_id, is_demo) "
        "SELECT order_id, %s, 'text', 'x', '', '', '', 'not_judged', '', false, '', 1, "
        "entered_at, entered_by_id, entered_at, entered_by_id, false FROM results_result "
        "WHERE id = %s",
        [other_component.pk, saved.pk],
        "component of the order",
    )


def test_a_number_in_another_unit_or_a_choice_of_another_list_is_refused(saved, order, mmol):
    refused(
        "UPDATE results_result SET unit_id = %s, revision = revision + 1 WHERE id = %s",
        [mmol.pk, saved.pk],
        "unit",
    )
    hw = Result.objects.get(order=order, component__code="HW")
    from catalog.models import ChoiceList

    stranger = ChoiceList.objects.create(code="OTHER", name="Other list")
    value = ChoiceValue.objects.create(choice_list=stranger, code="X", label="X", order=1)
    refused(
        "UPDATE results_result SET choice_id = %s, revision = revision + 1 WHERE id = %s",
        [value.pk, hw.pk],
        "list",
    )


@pytest.mark.parametrize(
    ("code", "assignment", "constraint"),
    [
        ("ALB", "not_done_reason = 'No sample'", "value_or_not_done"),
        # On the text line: on a number, the trigger's check of its text refuses first.
        ("NOTE", "value_text = ' '", "value_or_not_done"),
        ("NOTE", "qualifier = '='", "qualifier_value"),
        ("ALB", "flag = 'low'", "flag_when_judged"),
        (
            "ALB",
            "value_decimal = NULL, unit_id = NULL, unit_symbol = '', collected_on = NULL, "
            "age_days = NULL, judgement = 'not_judged'",
            "value_of_its_kind",
        ),
        ("NOTE", "unit_symbol = 'g/L'", "unit_with_number"),
        ("ALB", "judgement = 'judged'", "judged_with_interval"),
    ],
)
def test_checks_hold_whatever_writes(saved, order, code, assignment, constraint):
    line = Result.objects.get(order=order, component__code=code)
    with pytest.raises(IntegrityError) as exc:
        sql(
            f"UPDATE results_result SET {assignment}, revision = revision + 1 WHERE id = %s",
            [line.pk],
        )
    assert constraint in str(exc.value)


def test_a_blank_reason_in_any_script_is_blank(saved):
    """U+00A0 and U+3000 are blank on every server (core.blank_text's pattern, not \\s)."""
    for blank in (" ", "　", "  "):
        with pytest.raises(IntegrityError):
            sql(
                "UPDATE results_result SET value_text = '', value_decimal = NULL, unit_id = NULL, "
                "unit_symbol = '', collected_on = NULL, age_days = NULL, "
                "judgement = 'not_judged', not_done_reason = %s, revision = revision + 1 "
                "WHERE id = %s",
                [blank, saved.pk],
            )


def test_the_comment_is_kept_and_numbered(tech, order):
    enter(tech, order, {}, comment="Lipaemic.")
    note = OrderComment.objects.get(order=order)
    refused("DELETE FROM results_ordercomment WHERE id = %s", [note.pk], "never deleted")
    refused("UPDATE results_ordercomment SET text = 'x' WHERE id = %s", [note.pk], "next revision")
    other = OrderedTest.objects.exclude(pk=order.pk).first()
    if other is not None:
        refused(
            "UPDATE results_ordercomment SET order_id = %s, revision = 2 WHERE id = %s",
            [other.pk, note.pk],
        )


@pytest.mark.parametrize("level", ["REPEATABLE READ", "SERIALIZABLE"])
def test_a_stricter_isolation_is_refused(saved, level):
    with pytest.raises(DatabaseError) as exc:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f"SET TRANSACTION ISOLATION LEVEL {level}")
            cursor.execute(
                "INSERT INTO results_resultrevision SELECT * FROM results_resultrevision "
                "WHERE false"
            )
            cursor.execute(
                "UPDATE results_result SET revision = revision + 1 WHERE id = %s", [saved.pk]
            )
    assert "READ COMMITTED" in str(exc.value)
