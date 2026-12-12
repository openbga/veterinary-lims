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
# The last accessions migration refuses first, so a refused reverse leaves the app whole.
LEAF = "0053_add_on_tests"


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
    assert applied()[-1] == LEAF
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
    assert applied()[-1] == LEAF
