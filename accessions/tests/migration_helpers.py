"""Setup and reads for migration tests running before accessions 0020."""

from contextlib import contextmanager

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accessions.days import laboratory_date
from accessions.models import Accession

BEFORE_FIELDS = [
    field.attname
    for field in Accession._meta.concrete_fields
    if field.name != "collection_premises"
]


@contextmanager
def current_receipt_columns():
    """Let today's receipt and seed services populate a predecessor database. Restore the
    physical schema before running migrations or testing a guard."""
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE accessions_accession ADD COLUMN collection_premises_id bigint")
    try:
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
