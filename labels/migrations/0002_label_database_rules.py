"""The database rules of label prints and the label size.

A print and its printed specimens are kept as recorded: never changed, never deleted. A print names
an accession that exists; each printed specimen is a specimen of its print's accession and carries
that specimen's own identifier. A print's specimens are fixed when it is recorded: it names how
many it has (specimen_count); each printed specimen takes the place after one already taken (or
the first), up to that number; and a print refers to its printed specimen in the last place (a foreign key checked when
the transaction commits), so a print is committed only with every place filled, and nothing can be
added to it afterwards. These rows name accessions and specimens without a foreign key
constraint (labels.models), so the rules read those rows without locking them: a specimen and an
accession are never deleted and never change their accession or identifier (the accessions app's
own rules), so what the read finds stays true. Like the accessions app's rules, these refuse at an
isolation stricter than READ COMMITTED. The label size row keeps its id (a check constraint) and is
never deleted.

Whether a specimen may take a label (not rejected, its accession not cancelled), how many copies
and the label size a print uses are labels.services' rules, which refuse earlier with a message;
the database holds identity and consistency. reset_demo, and the test runner's flush, empty the
tables with TRUNCATE, which fires no trigger.

Reversing this migration (dropping the rules) is refused while any record of the labels app or any
audit event of one exists (GUARD, the last operation, so the first run on the way down), so the app
is never left part-way down.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION labels_print_rules() RETURNS trigger AS $$
DECLARE
    held record;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Label prints are kept as recorded: never changed or deleted.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Labels are printed only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_TABLE_NAME = 'labels_labelprint' THEN
        IF NOT EXISTS (SELECT 1 FROM accessions_accession WHERE id = NEW.accession_id) THEN
            RAISE EXCEPTION 'A label print names an accession that exists.'
                USING ERRCODE = 'foreign_key_violation';
        END IF;
    ELSE
        SELECT specimen.accession_id, specimen.code, printed.accession_id AS print_accession_id,
                printed.specimen_count
            INTO held
            FROM accessions_specimen AS specimen, labels_labelprint AS printed
            WHERE specimen.id = NEW.specimen_id AND printed.id = NEW.label_print_id;
        IF NOT FOUND
            OR held.accession_id IS DISTINCT FROM held.print_accession_id
            OR held.code IS DISTINCT FROM NEW.code
        THEN
            RAISE EXCEPTION 'A printed specimen is a specimen of its print''s accession, with that '
                'specimen''s own identifier.' USING ERRCODE = 'foreign_key_violation';
        END IF;
        IF NEW.position > held.specimen_count
            OR (NEW.position > 1 AND NOT EXISTS (
                SELECT 1 FROM labels_printedspecimen
                WHERE label_print_id = NEW.label_print_id AND position = NEW.position - 1
            ))
        THEN
            RAISE EXCEPTION 'A print''s specimens are fixed when it is recorded: each takes the '
                'place after the one before it, up to the number of specimens it names.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER labels_labelprint_rules
    BEFORE INSERT OR UPDATE OR DELETE ON labels_labelprint
    FOR EACH ROW EXECUTE FUNCTION labels_print_rules();
CREATE TRIGGER labels_printedspecimen_rules
    BEFORE INSERT OR UPDATE OR DELETE ON labels_printedspecimen
    FOR EACH ROW EXECUTE FUNCTION labels_print_rules();

ALTER TABLE labels_labelprint ADD CONSTRAINT labelprint_items_complete
    FOREIGN KEY (id, specimen_count) REFERENCES labels_printedspecimen (label_print_id, position)
    DEFERRABLE INITIALLY DEFERRED;

CREATE FUNCTION labels_settings_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'The label size is kept, never deleted.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER labels_labelsettings_is_kept
    BEFORE DELETE ON labels_labelsettings
    FOR EACH ROW EXECUTE FUNCTION labels_settings_is_kept();
"""
DROP = """
ALTER TABLE labels_labelprint DROP CONSTRAINT IF EXISTS labelprint_items_complete;
DROP TRIGGER IF EXISTS labels_labelsettings_is_kept ON labels_labelsettings;
DROP FUNCTION IF EXISTS labels_settings_is_kept();
DROP TRIGGER IF EXISTS labels_printedspecimen_rules ON labels_printedspecimen;
DROP TRIGGER IF EXISTS labels_labelprint_rules ON labels_labelprint;
DROP FUNCTION IF EXISTS labels_print_rules();
"""

# The same refusal as 0001's (any record of the labels app or its history; the label size row as
# 0001 made it is none), taken first on the way down so that the rules are never dropped while
# records are kept.
GUARD = """
DO $$
BEGIN
    LOCK TABLE labels_labelsettings, labels_labelprint, labels_printedspecimen
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM labels_labelsettings
            WHERE NOT (id = 1 AND width_mm = 50.8 AND height_mm = 25.4 AND revision = 1))
        OR EXISTS (SELECT 1 FROM labels_labelprint)
        OR EXISTS (SELECT 1 FROM labels_printedspecimen)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'labels.%')
    THEN
        RAISE EXCEPTION 'Label records or their history exist (the label size, label prints): this '
            'migration is not reversed while they are kept. Nothing of the labels app was changed; '
            'a migration of another app unapplied before this refusal is applied again by running '
            '"manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("labels", "0001_label_size_and_prints"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
