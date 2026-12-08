"""The database rules of sections, specimen types and units.

A record's code never changes once saved, its id never changes, and no record is ever deleted: it
is retired instead, so its id and the history recorded under it keep naming it. catalog.services
refuses a code change earlier, with a message, and nothing in the application changes an id or
deletes; the database refuses all three whatever path makes the change (a save, queryset.update,
raw SQL, MERGE), so a code a test, a specimen or a code map points at keeps meaning the same record
and a record's page keeps finding its audit events. The same rules as the species'
(animals/migrations/0002_database_rules.py); the record's kind is the trigger's argument.
reset_demo, and the test runner's flush, empty the tables with TRUNCATE, which fires no trigger.
"""

from django.db import migrations

TABLES = (
    ("catalog_section", "section"),
    ("catalog_specimentype", "specimen type"),
    ("catalog_unit", "unit"),
)

FUNCTIONS = """
CREATE FUNCTION catalog_identity_is_fixed() RETURNS trigger AS $$
BEGIN
    -- The audit events of a record name it by its id (core_auditevent.object_id), as do the
    -- records that point at it: an id changed would part the record from its history.
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'The id of a % never changes.', TG_ARGV[0]
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'A % code never changes once saved.', TG_ARGV[0]
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_record_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A % is retired, never deleted.', TG_ARGV[0]
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
"""
TRIGGERS = "".join(
    f"""
CREATE TRIGGER {table}_identity_is_fixed
    BEFORE UPDATE OF id, code ON {table}
    FOR EACH ROW EXECUTE FUNCTION catalog_identity_is_fixed('{kind}');
CREATE TRIGGER {table}_is_kept
    BEFORE DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION catalog_record_is_kept('{kind}');
"""
    for table, kind in TABLES
)
DROP = (
    "".join(
        f"""
DROP TRIGGER IF EXISTS {table}_is_kept ON {table};
DROP TRIGGER IF EXISTS {table}_identity_is_fixed ON {table};
"""
        for table, kind in TABLES
    )
    + """
DROP FUNCTION IF EXISTS catalog_record_is_kept();
DROP FUNCTION IF EXISTS catalog_identity_is_fixed();
"""
)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0001_initial")]

    operations = [migrations.RunSQL(FUNCTIONS + TRIGGERS, DROP)]
