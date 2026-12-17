"""Apply group support over the preceding animal-only schema and its own constraints."""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from accessions.bulk_models import BulkReceipt, BulkRow
from accessions.models import Subject
from accessions.tests.migration_helpers import subject_at_specimen_schema
from animals.models import AnimalGroup

# The schema just before groups: every accessions migration apart from the groups item and the
# merge that joins it, and animals before its groups.
PREVIOUS = [
    ("accessions", "0059_merge_0053_add_on_tests_0058_merge"),
    ("animals", "0005_species_and_breed_keep_their_ids"),
]
MANY = ("accessions", "0053_many_animals")
POOLS = ("accessions", "0054_pool_records")
GROUPS = [("accessions", "0052_group_subjects"), ("animals", "0006_animal_groups")]


def subject_columns():
    with connection.cursor() as cursor:
        return {
            col.name
            for col in connection.introspection.get_table_description(cursor, "accessions_subject")
        }


@pytest.mark.django_db(transaction=True)
def test_0051_subjects_keep_every_original_column_and_constraint(cs, rex):
    latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
    try:
        historical = MigrationExecutor(connection).migrate(PREVIOUS).apps
        old = historical.get_model("accessions", "Subject")
        original_columns = subject_columns()
        assert "group_id" not in original_columns
        assert AnimalGroup._meta.db_table not in connection.introspection.table_names()
        original = subject_at_specimen_schema(cs, rex)
        saved = old.objects.values().get(pk=original.pk)
        for invalid in ({"kind": "group"}, {"sex": ""}, {"animal": None}):
            with pytest.raises(IntegrityError), transaction.atomic():
                old.objects.filter(pk=original.pk).update(**invalid)
        MigrationExecutor(connection).migrate(GROUPS)
        assert BulkReceipt._meta.db_table not in connection.introspection.table_names()
        assert BulkRow._meta.db_table not in connection.introspection.table_names()
        assert Subject.objects.values(*original_columns).get(pk=original.pk) == saved
        MigrationExecutor(connection).migrate(latest)
        assert {MANY, POOLS} <= set(MigrationExecutor(connection).loader.applied_migrations)
        assert not BulkReceipt.objects.exists() and not BulkRow.objects.exists()
        assert subject_columns() == original_columns | {
            "group_id",
            "group_snapshot",
            "group_total",
            "group_affected",
            "group_dead",
        }
        assert Subject.objects.values(*original_columns).get(pk=original.pk) == saved
        assert not AnimalGroup.objects.exists()
        row = Subject.objects.get(pk=original.pk)
        assert row.animal_id == rex.pk and not row.is_group
        assert row.group_snapshot is row.group_total is row.group_affected is row.group_dead is None
        for invalid in ({"sex": ""}, {"animal": None}, {"group_total": 1}):
            with pytest.raises(IntegrityError), transaction.atomic():
                Subject.objects.filter(pk=original.pk).update(**invalid)
        with pytest.raises(IntegrityError, match="Accession records or their history exist"):
            MigrationExecutor(connection).migrate(PREVIOUS)
        assert {*GROUPS, MANY, POOLS} <= set(
            MigrationExecutor(connection).loader.applied_migrations
        )
        assert Subject.objects.values(*original_columns).get(pk=original.pk) == saved
    finally:
        MigrationExecutor(connection).migrate(latest)
