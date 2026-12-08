"""The database rules of accessions, their subjects, the numbering settings and the counter.

An accession keeps its number, year, sequence and submitting organization for good, and its number
agrees with its year and sequence. Its site and veterinarian are the submitting organization's.
Once cancelled it is not changed again, and nothing is added to it. It is cancelled, never
deleted. A subject keeps its accession, animal, place and copied species, breed and sex (a
corrected collection date may move only its age), and its animal is the submitter's or the
owner's. The counter only grows (core.numbering), so a number is never given twice.

accessions.services refuses these changes earlier, with a message; the database refuses them
whatever path makes the change (a save, queryset.update, raw SQL). reset_demo, and the test
runner's flush, empty the tables with TRUNCATE, which fires no trigger.
"""

from django.db import migrations

from core.numbering import counter_rules_sql

COUNTER_CREATE, COUNTER_DROP = counter_rules_sql("accessions_accessioncounter")

CREATE = """
CREATE FUNCTION accessions_accession_rules() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'cancelled' THEN
            RAISE EXCEPTION 'A cancelled accession is kept as it was cancelled.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.number IS DISTINCT FROM OLD.number
            OR NEW.year IS DISTINCT FROM OLD.year
            OR NEW.sequence IS DISTINCT FROM OLD.sequence THEN
            RAISE EXCEPTION 'An accession number never changes.' USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.submitter_id IS DISTINCT FROM OLD.submitter_id THEN
            RAISE EXCEPTION 'An accession keeps its submitting organization.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    -- A number of another shape is refused by the accession_number_format check.
    IF NEW.number ~ '^[A-Z]{0,4}[0-9]{2}-[0-9]{6,}$' AND (
        split_part(NEW.number, '-', 2)::bigint IS DISTINCT FROM NEW.sequence
        OR right(split_part(NEW.number, '-', 1), 2)
            IS DISTINCT FROM lpad((NEW.year % 100)::text, 2, '0')
    ) THEN
        RAISE EXCEPTION 'An accession number shows its year and sequence.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.submitter_site_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clients_clientsite
        WHERE id = NEW.submitter_site_id AND client_id = NEW.submitter_id
    ) THEN
        RAISE EXCEPTION 'The submitting site is one of the submitting organization''s sites.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.veterinarian_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM clients_clientcontact
        WHERE id = NEW.veterinarian_id AND client_id = NEW.submitter_id
    ) THEN
        RAISE EXCEPTION 'The submitting veterinarian is a contact of the submitting organization.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.owner_id IS DISTINCT FROM OLD.owner_id AND EXISTS (
        SELECT 1 FROM accessions_subject s
        JOIN animals_animal a ON a.id = s.animal_id
        WHERE s.accession_id = NEW.id
          AND a.client_id IS DISTINCT FROM NEW.submitter_id
          AND a.client_id IS DISTINCT FROM NEW.owner_id
    ) THEN
        RAISE EXCEPTION 'An accession''s animals are the submitter''s or the owner''s.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_accession_rules
    BEFORE INSERT OR UPDATE ON accessions_accession
    FOR EACH ROW EXECUTE FUNCTION accessions_accession_rules();

CREATE FUNCTION accessions_subject_rules() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND (
        NEW.accession_id IS DISTINCT FROM OLD.accession_id
        OR NEW.sequence IS DISTINCT FROM OLD.sequence
        OR NEW.kind IS DISTINCT FROM OLD.kind
        OR NEW.animal_id IS DISTINCT FROM OLD.animal_id
        OR NEW.species_id IS DISTINCT FROM OLD.species_id
        OR NEW.breed_id IS DISTINCT FROM OLD.breed_id
        OR NEW.breed_text IS DISTINCT FROM OLD.breed_text
        OR NEW.sex IS DISTINCT FROM OLD.sex
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
    ) THEN
        RAISE EXCEPTION 'A subject keeps its accession, animal and the copy taken at receipt.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
        SELECT 1 FROM accessions_accession WHERE id = NEW.accession_id AND status = 'cancelled'
    ) THEN
        RAISE EXCEPTION 'A cancelled accession is kept as it was cancelled.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.animal_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM animals_animal a
        JOIN accessions_accession c ON c.id = NEW.accession_id
        WHERE a.id = NEW.animal_id
          AND (a.client_id = c.submitter_id OR a.client_id = c.owner_id)
    ) THEN
        RAISE EXCEPTION 'An accession''s animals are the submitter''s or the owner''s.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.breed_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM animals_breed WHERE id = NEW.breed_id AND species_id = NEW.species_id
    ) THEN
        RAISE EXCEPTION 'A subject''s breed is one of its species'' breeds.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_subject_rules
    BEFORE INSERT OR UPDATE ON accessions_subject
    FOR EACH ROW EXECUTE FUNCTION accessions_subject_rules();

CREATE FUNCTION accessions_record_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'An accession, its subjects and the numbering settings are kept, never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_accession_is_kept
    BEFORE DELETE ON accessions_accession
    FOR EACH ROW EXECUTE FUNCTION accessions_record_is_kept();
CREATE TRIGGER accessions_subject_is_kept
    BEFORE DELETE ON accessions_subject
    FOR EACH ROW EXECUTE FUNCTION accessions_record_is_kept();
CREATE TRIGGER accessions_settings_is_kept
    BEFORE DELETE ON accessions_accessionsettings
    FOR EACH ROW EXECUTE FUNCTION accessions_record_is_kept();
"""
DROP = """
DROP TRIGGER IF EXISTS accessions_settings_is_kept ON accessions_accessionsettings;
DROP TRIGGER IF EXISTS accessions_subject_is_kept ON accessions_subject;
DROP TRIGGER IF EXISTS accessions_accession_is_kept ON accessions_accession;
DROP FUNCTION IF EXISTS accessions_record_is_kept();
DROP TRIGGER IF EXISTS accessions_subject_rules ON accessions_subject;
DROP FUNCTION IF EXISTS accessions_subject_rules();
DROP TRIGGER IF EXISTS accessions_accession_rules ON accessions_accession;
DROP FUNCTION IF EXISTS accessions_accession_rules();
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0001_accessions_and_subjects"),
        ("animals", "0004_animal_database_rules"),
    ]

    operations = [migrations.RunSQL(CREATE, DROP), migrations.RunSQL(COUNTER_CREATE, COUNTER_DROP)]
