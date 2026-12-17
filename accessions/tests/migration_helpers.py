"""Setup and reads for migration tests running before accessions 0020."""

from contextlib import contextmanager
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession, OfficialDeclaration, OfficialOrder

BEFORE_FIELDS = [
    field.attname
    for field in Accession._meta.concrete_fields
    if field.name != "collection_premises"
]


@contextmanager
def current_subject_columns():
    """Support the current subject model only while a historical writer is exercised.

    The columns are nullable. Remove only those introduced here, before a migration
    or any assertion about the predecessor schema. Nested uses preserve the outer one.
    """
    table = "accessions_subject"
    later = {
        "amended_name": "varchar(80)",
        "group_id": "bigint",
        "group_snapshot": "jsonb",
        "group_total": "numeric(19,0)",
        "group_affected": "numeric(19,0)",
        "group_dead": "numeric(19,0)",
    }
    with connection.cursor() as cursor:
        present = {c.name for c in connection.introspection.get_table_description(cursor, table)}
        added = [name for name in later if name not in present]
        for name in added:
            cursor.execute(f"ALTER TABLE accessions_subject ADD COLUMN {name} {later[name]}")
    try:
        yield
    finally:
        with connection.cursor() as cursor:
            for name in reversed(added):
                cursor.execute(f"ALTER TABLE accessions_subject DROP COLUMN {name}")


@contextmanager
def current_receipt_columns():
    """Let today's receipt and seed services populate a predecessor database. Restore the
    physical schema before running migrations or testing a guard."""
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE accessions_accession ADD COLUMN collection_premises_id bigint")
    try:
        with current_subject_columns():
            yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE accessions_accession DROP COLUMN collection_premises_id")


def subject_at_specimen_schema(actor, animal):
    """Set up the writer's accession and subject using only the predecessor's columns."""
    apps = (
        MigrationExecutor(connection)
        .loader.project_state([("accessions", "0004_specimen_database_rules")])
        .apps
    )
    now = timezone.now()
    day = laboratory_date(now)
    accession = apps.get_model("accessions", "Accession").objects.create(
        number=f"{day:%y}-000001",
        year=day.year,
        sequence=1,
        submitter_id=animal.client_id,
        bill_to_id=animal.client_id,
        collected_on=day,
        received_at=now,
        received_by_id=actor.pk,
        created_by_id=actor.pk,
        route="courier",
    )
    return apps.get_model("accessions", "Subject").objects.create(
        accession=accession,
        sequence=1,
        animal_id=animal.pk,
        species_id=animal.species_id,
        breed_id=animal.breed_id,
        sex=animal.sex,
        birth_date=animal.birth_date,
    )


def specimen_at_specimen_schema(actor, subject, specimen_type):
    """Record a pending specimen on the subject using only the predecessor's columns (today's
    specimen service also writes the derived specimens item's columns, which 0004 lacks)."""
    apps = (
        MigrationExecutor(connection)
        .loader.project_state([("accessions", "0004_specimen_database_rules")])
        .apps
    )
    number = (
        apps.get_model("accessions", "Accession")
        .objects.values_list("number", flat=True)
        .get(pk=subject.accession_id)
    )
    return apps.get_model("accessions", "Specimen").objects.create(
        accession_id=subject.accession_id,
        subject_id=subject.pk,
        specimen_type_id=specimen_type.pk,
        created_by_id=actor.pk,
        sequence=1,
        code=f"{number}-1",
        coolant_state="cold",
    )


@contextmanager
def order_panel_column():
    """Let today's order and seed services write into a predecessor database that lacks accessions
    0031 (an order's panel, the panels item): add the column while the block runs, when it is
    missing, and drop it again before the caller migrates or tests a guard."""
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, "accessions_orderedtest"
            )
        }
    if "panel_revision_id" in columns:
        with current_subject_columns():
            yield
        return
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE accessions_orderedtest ADD COLUMN panel_revision_id bigint")
    try:
        with current_subject_columns(), before_official_forms():
            yield
    finally:
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE accessions_orderedtest DROP COLUMN panel_revision_id")


@contextmanager
def before_official_forms():
    """Read empty form sets when seeding a schema with no form tables.

    The existing demo makes an accession correction. It predates this feature,
    which changes neither the seed nor the correction, and cannot have forms.
    Keep the actual correction, checks, history, and all database writes.
    """
    missing = {OfficialDeclaration._meta.db_table, OfficialOrder._meta.db_table}
    assert missing.isdisjoint(connection.introspection.table_names())
    with (
        patch.object(
            OfficialDeclaration.objects, "filter", return_value=OfficialDeclaration.objects.none()
        ),
        patch.object(OfficialOrder.objects, "filter", return_value=OfficialOrder.objects.none()),
    ):
        yield
