"""Verify only a newly issued version. Historical copies and their hashes stay untouched.

The migration number leaves room for parallel report changes. An older builder which
knows nothing about form identifiers must fail the release as a whole.
"""

from django.db import migrations

RULES = """
CREATE FUNCTION reports_official_identifiers() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM accessions_orderedtest o
        JOIN accessions_officialorder issued ON issued.order_id = o.id
        WHERE o.accession_id = NEW.accession_id
    ) AND position('"official_form"' in NEW.content) = 0 THEN
        RETURN NEW;
    END IF;
    IF EXISTS (
        WITH expected AS (
            SELECT to_jsonb(o.id) AS id, to_jsonb(s.sequence) AS animal,
                jsonb_build_object(
                    'number', r.content #> '{test,official_form,number}',
                    'edition', r.content #> '{test,official_form,edition}',
                    'serial', d.serial
                ) AS form
            FROM accessions_orderedtest o
            JOIN accessions_officialorder issued ON issued.order_id = o.id
            JOIN accessions_officialdeclaration d ON d.id = issued.declaration_id
            JOIN accessions_subject s ON s.id = d.subject_id
            JOIN catalog_testrevision r ON r.id = d.test_revision_id
            WHERE o.accession_id = NEW.accession_id
        ), printed AS (
            SELECT t -> 'order' AS id, specimen -> 'animal' AS animal,
                t -> 'official_form' AS form, count(*) OVER (PARTITION BY t -> 'order') AS copies
            FROM jsonb_array_elements(NEW.content::jsonb -> 'specimens') specimen,
                 jsonb_array_elements(specimen -> 'tests') t
            WHERE t ? 'official_form'
        )
        SELECT 1 FROM expected e FULL JOIN printed p USING (id, animal, form)
        WHERE e.id IS NULL OR p.id IS NULL OR p.copies <> 1
    ) THEN
        RAISE EXCEPTION 'A report keeps each official order''s issued form and animal.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER reports_official_identifiers AFTER INSERT ON reports_reportversion
    FOR EACH ROW EXECUTE FUNCTION reports_official_identifiers();
"""

DROP = """
DO $$
BEGIN
    LOCK TABLE accessions_officialdeclaration, accessions_officialorder IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_officialdeclaration)
        OR EXISTS (SELECT 1 FROM accessions_officialorder)
    THEN
        RAISE EXCEPTION 'Official paperwork exists. Keep the report rules and run manage.py migrate.'
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
DROP TRIGGER reports_official_identifiers ON reports_reportversion;
DROP FUNCTION reports_official_identifiers();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("reports", "0002_report_rules"),
        ("accessions", "0057_official_forms"),
    ]
    operations = [migrations.RunSQL(RULES, DROP)]
