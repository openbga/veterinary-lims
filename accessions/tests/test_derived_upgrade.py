"""Guard 0030 before any specimen column, trigger or constraint changes on the way down."""

import pytest
from django.db import IntegrityError, connection

from accessions.models import Specimen
from accessions.tests.test_derived_database import child
from accessions.tests.test_order_upgrade import applied, migrate
from core.models import AuditEvent

pytest_plugins = ["accessions.tests.order_fixtures"]

BEFORE = ("accessions", "0006_ordered_test_database_rules")
DERIVED = ("accessions", "0030_derived_specimens")
# Rule 26: the panels item's 0031 and 0032 follow 0030, and the release reports item's 0050 follows
# them; the last refuses first with the app's own guard, so a refused way down leaves the app whole
# at this leaf.
# The amended reports item (0052) and the official forms item (0057) both follow 0051. Their merge
# carries the same guard, so it refuses first and the app stays whole.
# The add-on tests item (0053) follows 0052; 0059 merges it with 0058 and carries the guard too.
LEAF = "0062_merge_0054_pool_records_0061_merge"


def specimen_schema():
    with connection.cursor() as cursor:
        names = {
            col.name
            for col in connection.introspection.get_table_description(cursor, "accessions_specimen")
        }
        cursor.execute("""
            SELECT tgfoid::regproc::text FROM pg_trigger
            WHERE tgrelid = 'accessions_specimen'::regclass AND tgname = 'accessions_specimen_rules'
            """)
        return names, cursor.fetchone()[0]


@pytest.mark.django_db(transaction=True)
def test_an_empty_database_restores_the_received_specimen_rules_and_upgrades_again():
    new_fields = {"parent_id", "kind", "made_on", "is_demonstration"}
    try:
        migrate([BEFORE])
        fields, function = specimen_schema()
        assert function == "accessions_specimen_rules"
        assert fields.isdisjoint(new_fields)
    finally:
        migrate()
    fields, function = specimen_schema()
    assert function == "accessions_specimen_lineage_rules"
    assert new_fields <= fields


@pytest.mark.django_db(transaction=True)
def test_a_derived_record_refuses_reverse_before_any_change(specimen):
    made = child(specimen)
    before = specimen_schema()
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate([BEFORE])
    assert specimen_schema() == before
    assert applied()[-12:] == [
        "0051_specimen_decided_at_index",
        "0052_amended_reports",
        "0052_group_subjects",
        "0053_add_on_tests",
        "0053_many_animals",
        "0054_pool_records",
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        LEAF,
    ]
    assert Specimen.objects.get(pk=made.pk).parent_id == specimen.pk


@pytest.mark.django_db(transaction=True)
def test_specimen_history_without_any_specimens_refuses_reverse(cs):
    AuditEvent.objects.create(
        actor=cs,
        object_type="accessions.specimen",
        object_id="101",
        action="specimen.derived",
    )
    before = specimen_schema()
    with pytest.raises(IntegrityError, match="manage.py migrate"):
        migrate([BEFORE])
    assert specimen_schema() == before
    assert applied()[-12:] == [
        "0051_specimen_decided_at_index",
        "0052_amended_reports",
        "0052_group_subjects",
        "0053_add_on_tests",
        "0053_many_animals",
        "0054_pool_records",
        "0057_official_forms",
        "0058_merge_0052_amended_reports_0057_official_forms",
        "0059_merge_0053_add_on_tests_0058_merge",
        "0060_merge_0052_group_subjects_0059_merge",
        "0061_merge_0053_many_animals_0060_merge",
        LEAF,
    ]
