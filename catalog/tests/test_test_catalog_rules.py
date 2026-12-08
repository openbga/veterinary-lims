"""The database rules of the test catalog (migration 0004), whatever path makes the change: raw
SQL, queryset.update or a save. Codes never change, nothing is deleted, a component keeps its test,
kind and choice list, a choice value keeps its list, a revision never changes, and a test's current
revision is one of its own that never goes back."""

import pytest
from django.db import IntegrityError, connection, transaction

from catalog.models import ChoiceValue, Component, Test, TestRevision

pytestmark = pytest.mark.django_db


def refused(sql, params=(), match=None):
    with pytest.raises(IntegrityError, match=match), transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(sql, params)


@pytest.mark.parametrize(
    "table", ["catalog_test", "catalog_component", "catalog_choicelist", "catalog_choicevalue"]
)
def test_codes_never_change_and_records_are_never_deleted(table, antibody_test):
    refused(f"UPDATE {table} SET code = 'CHANGED'", match="code never changes once saved")
    refused(f"DELETE FROM {table}", match="retired, never deleted")
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {table} SET code = code, revision = revision + 1")


def test_a_component_keeps_its_test_kind_and_list(antibody_test, keeper, serology, serum):
    from catalog.lab_tests import create_test

    other = create_test(
        actor=keeper, code="OTHER", name="Other", section=serology, specimen_types=[serum]
    )
    choice = antibody_test.components.get(code="RESULT")
    refused(
        "UPDATE catalog_component SET test_id = %s WHERE id = %s",
        [other.pk, choice.pk],
        match="stays with the test",
    )
    refused(
        "UPDATE catalog_component SET kind = 'text', choice_list_id = NULL WHERE id = %s",
        [choice.pk],
        match="result kind never changes",
    )
    refused(
        "UPDATE catalog_component SET choice_list_id = NULL WHERE id = %s",
        [choice.pk],
        match="choice list never changes",
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Component.objects.filter(pk=choice.pk).update(kind="text")


def test_a_choice_value_stays_in_its_list(pos_neg, keeper):
    from catalog.choice_lists import create_choice_list

    other = create_choice_list(actor=keeper, code="OTHER", name="Other")
    refused(
        "UPDATE catalog_choicevalue SET choice_list_id = %s", [other.pk], match="stays in the list"
    )


def test_a_revision_never_changes_and_is_never_deleted(antibody_test):
    revision = antibody_test.current_revision
    refused(
        "UPDATE catalog_testrevision SET content = '{}'::jsonb WHERE id = %s",
        [revision.pk],
        match="never changes and is never deleted",
    )
    refused("UPDATE catalog_testrevision SET reason = 'x'", match="never changes")
    refused("DELETE FROM catalog_testrevision", match="never deleted")
    with pytest.raises(IntegrityError), transaction.atomic():
        TestRevision.objects.filter(pk=revision.pk).update(number=99)
    assert TestRevision.objects.get(pk=revision.pk).content == revision.content


def test_the_current_revision_is_the_tests_own_and_never_goes_back(
    antibody_test, keeper, serology, serum
):
    from catalog.lab_tests import create_test

    other = create_test(
        actor=keeper, code="OTHER", name="Other", section=serology, specimen_types=[serum]
    )
    first = antibody_test.revisions.get(number=1)
    refused(
        "UPDATE catalog_test SET current_revision_id = %s WHERE id = %s",
        [other.current_revision_id, antibody_test.pk],
        match="one of its own revisions",
    )
    refused(
        "UPDATE catalog_test SET current_revision_id = %s WHERE id = %s",
        [first.pk, antibody_test.pk],
        match="never goes back",
    )
    refused(
        "UPDATE catalog_test SET current_revision_id = NULL WHERE id = %s",
        [antibody_test.pk],
        match="keeps a current revision",
    )
    # Other columns change freely, and the current revision stays.
    Test.objects.filter(pk=antibody_test.pk).update(name="Renamed by update")
    assert Test.objects.get(pk=antibody_test.pk).current_revision == antibody_test.current_revision


def test_a_component_has_only_the_details_of_its_kind(antibody_test, mmol, pos_neg):
    insert = (
        "INSERT INTO catalog_component (test_id, code, name, kind, unit_id, decimals,"
        " choice_list_id, \"order\", is_active, revision) VALUES (%s, %s, 'X', %s, %s, %s, %s,"
        " 9, true, 1)"
    )
    test = antibody_test.pk
    refused(insert, [test, "A", "numeric", mmol.pk, None, None], match="component_kind_details")
    refused(insert, [test, "B", "numeric", None, 7, None], match="component_kind_details")
    refused(insert, [test, "C", "choice", None, None, None], match="component_kind_details")
    refused(insert, [test, "D", "choice", mmol.pk, None, pos_neg.pk], match="kind_details")
    refused(insert, [test, "E", "text", None, 1, None], match="component_kind_details")
    refused(insert, [test, "F", "titre", None, None, None], match="component_kind_details")
    refused(insert, [test, "bad code", "text", None, None, None], match="code_format")
    with connection.cursor() as cursor:
        cursor.execute(insert, [test, "G", "numeric", None, 0, None])
    assert Component.objects.filter(test=antibody_test, code="G").exists()


def test_choice_values_need_a_label_and_a_code_unique_in_their_list(pos_neg):
    insert = (
        'INSERT INTO catalog_choicevalue (choice_list_id, code, label, "order", abnormal,'
        " is_active, revision) VALUES (%s, %s, %s, 5, false, true, 1)"
    )
    refused(insert, [pos_neg.pk, "NEW", ""], match="choicevalue_label_given")
    refused(insert, [pos_neg.pk, "NEG", "Other"], match="choicevalue_list_code")
    refused(insert, [pos_neg.pk, "NEW", "NEGATIVE"], match="choicevalue_active_label")
    assert ChoiceValue.objects.filter(choice_list=pos_neg).count() == 2
