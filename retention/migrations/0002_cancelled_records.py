"""A cancelled accession keeps prior entries but takes no new events or location corrections."""

from importlib import import_module

from django.db import migrations

# Keep the published trigger and its lock order. Read the status after the
# accession and specimen are locked, including when a cancellation was pending.
records = import_module("retention.migrations.0001_records")
start = records.CREATE.index("CREATE FUNCTION retention_event_link()")
end = records.CREATE.index("CREATE TRIGGER retention_event_check", start)
ORIGINAL = records.CREATE[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION")
CURRENT = ORIGINAL.replace(
    "IF NEW.id <= last_entry.id",
    """IF (NEW.kind <> 'withdrawal' AND EXISTS (
           SELECT 1 FROM accessions_accession a
           JOIN accessions_specimen p ON p.accession_id = a.id
           WHERE p.id = NEW.specimen_id AND a.status = 'cancelled'
       ))
       OR NEW.id <= last_entry.id""",
)


class Migration(migrations.Migration):
    dependencies = [("retention", "0001_records")]
    operations = [migrations.RunSQL(CURRENT, ORIGINAL)]
