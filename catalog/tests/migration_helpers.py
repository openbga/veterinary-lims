"""Use current fixture writers to populate databases from before the method register."""

from contextlib import contextmanager

import pytest
from django.db import connection

from catalog.models import TestRevision


@contextmanager
def predecessor_revisions():
    """While building a historical fixture, provide today's ORM with the nullable column it
    expects on a revision. Only on schemas without the register, simulate the pre-register
    seed, revision and order writers. Restore the schema and writers before any migration or
    check of the stored records. At the current schema always use the installed services."""
    if "catalog_method" in connection.introspection.table_names():
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE catalog_testrevision ADD COLUMN method_id bigint")
    try:
        with pytest.MonkeyPatch.context() as earlier:
            earlier.setattr("catalog.revisions.approved_method_id", lambda test: None)
            earlier.setattr("catalog.demo_methods.seed_methods", lambda ctx: None)
            earlier.setattr("accessions.orders.method_refusals", lambda tests, *, for_order: {})
            yield
        assert not TestRevision.objects.exclude(method=None).exists()
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE catalog_testrevision DROP COLUMN method_id")


def predecessor_revision_rows():
    """All columns of every revision from before the method register."""
    columns = [
        field.attname for field in TestRevision._meta.concrete_fields if field.name != "method"
    ]
    return list(TestRevision.objects.order_by("pk").values(*columns))
