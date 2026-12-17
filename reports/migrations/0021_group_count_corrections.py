"""Let a group subject's counts be corrected before a final report is released.

reports.0004 keeps every copied subject fact apart from the age unless an open amendment names
it. A group subject (accessions.0052) records its counts at receipt, and the correction service
changes them with a reason. This migration replaces only that subject check, so the database also
accepts a count change while the accession has no final report. The correction service applies
the laboratory's own lock. No row is rewritten, and unapplying restores the reports.0004 function.
"""

from django.db import migrations

from ._amendment_rules import CREATE

START = CREATE.index("CREATE FUNCTION reports_detail_scope() RETURNS trigger AS $$")
END = CREATE.index("$$ LANGUAGE plpgsql;", START) + len("$$ LANGUAGE plpgsql;")
ORIGINAL = CREATE[START:END].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
BEFORE = "        IF NEW.breed_id IS NOT NULL AND NOT EXISTS ("
COUNTS = """        IF current_status IN ('received', 'in_progress', 'preliminary') THEN
            permitted := permitted || ARRAY['group_total', 'group_affected', 'group_dead'];
        END IF;
"""
assert ORIGINAL.count(BEFORE) == 1
COUNTED = ORIGINAL.replace(BEFORE, COUNTS + BEFORE)


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0060_merge_0052_group_subjects_0059_merge"),
        ("reports", "0020_merge_0006_report_recipients_0019_merge"),
    ]

    operations = [migrations.RunSQL(COUNTED, ORIGINAL)]
