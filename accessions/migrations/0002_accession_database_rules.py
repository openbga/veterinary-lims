"""The database rules of accessions, their subjects, the numbering settings and the counter.

An accession keeps its id, number, year, sequence and submitting organization for good, and its
number is exactly what accessions.numbering.format_number writes for its year and sequence (with
the prefix it was given). Its site and veterinarian are the submitting organization's. Cancelling
it changes only the cancellation fields; once cancelled it is not changed again, and nothing is
added to it. It is cancelled, never deleted. A subject keeps its id, accession, animal, place and
the copy taken at receipt (species, breed, sex and the basis of the age; only the age worked from
that basis moves, when the collection date is corrected). Its copied species is its animal's, and
its animal is the submitter's or the owner's: the check reads the accession under a row lock, so
an owner correction and a new subject cannot both commit and leave an animal outside both. The
counter only grows (core.numbering), so a number is never given twice.

Which animals an accession has is fixed by accessions.services, not here: the services add
subjects only at receipt, and later items add theirs through services too. Whether a newly chosen
party or animal is active is also the services' rule, checked under lock; the database holds
identity and consistency.

accessions.services refuses these changes earlier, with a message; the database refuses them
whatever path makes the change (a save, queryset.update, raw SQL). reset_demo, and the test
runner's flush, empty the tables with TRUNCATE, which fires no trigger.

Reversing this migration (dropping the rules) is refused while any accession row or audit event of
an accession object exists (GUARD, the last operation, so the first run on the way down).
"""

from django.db import migrations

from core.numbering import counter_rules_sql

COUNTER_CREATE, COUNTER_DROP = counter_rules_sql("accessions_accessioncounter")

CREATE = """
CREATE FUNCTION accessions_accession_rules() RETURNS trigger AS $$
DECLARE
    prefix text;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'cancelled' THEN
            RAISE EXCEPTION 'A cancelled accession is kept as it was cancelled.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.id IS DISTINCT FROM OLD.id THEN
            RAISE EXCEPTION 'An accession keeps its id.' USING ERRCODE = 'check_violation';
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
        IF NEW.status = 'cancelled' AND (
            to_jsonb(NEW) - ARRAY['status', 'cancel_reason', 'cancelled_at', 'cancelled_by_id',
                                  'revision']
        ) IS DISTINCT FROM (
            to_jsonb(OLD) - ARRAY['status', 'cancel_reason', 'cancelled_at', 'cancelled_by_id',
                                  'revision']
        ) THEN
            RAISE EXCEPTION 'Cancelling an accession changes nothing but its cancellation.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    -- The number is exactly what accessions.numbering.format_number writes: the prefix, the
    -- year's two digits, a hyphen and the sequence in six digits or more, never padded further.
    prefix := substring(NEW.number from '^[A-Z]{0,4}');
    IF NEW.number IS DISTINCT FROM (
        prefix || lpad((NEW.year % 100)::text, 2, '0') || '-'
        || CASE WHEN NEW.sequence < 1000000 THEN lpad(NEW.sequence::text, 6, '0')
                ELSE NEW.sequence::text END
    ) THEN
        RAISE EXCEPTION 'An accession number shows its year and sequence as they are written.'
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
    -- The owner check below reads the accession's subjects as they stand: only READ COMMITTED
    -- reads a subject committed after this transaction began.
    IF TG_OP = 'UPDATE' AND NEW.owner_id IS DISTINCT FROM OLD.owner_id
        AND current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'An accession''s owner is changed only at READ COMMITTED isolation: its '
            'animals are checked as they stand, which a stricter isolation would read from an '
            'older snapshot.' USING ERRCODE = 'check_violation';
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
DECLARE
    holder record;
BEGIN
    IF TG_OP = 'UPDATE' AND (
        NEW.id IS DISTINCT FROM OLD.id
        OR NEW.accession_id IS DISTINCT FROM OLD.accession_id
        OR NEW.sequence IS DISTINCT FROM OLD.sequence
        OR NEW.kind IS DISTINCT FROM OLD.kind
        OR NEW.animal_id IS DISTINCT FROM OLD.animal_id
        OR NEW.species_id IS DISTINCT FROM OLD.species_id
        OR NEW.breed_id IS DISTINCT FROM OLD.breed_id
        OR NEW.breed_text IS DISTINCT FROM OLD.breed_text
        OR NEW.sex IS DISTINCT FROM OLD.sex
        OR NEW.birth_date IS DISTINCT FROM OLD.birth_date
        OR NEW.estimated_age_value IS DISTINCT FROM OLD.estimated_age_value
        OR NEW.estimated_age_unit IS DISTINCT FROM OLD.estimated_age_unit
        OR NEW.estimated_age_given_on IS DISTINCT FROM OLD.estimated_age_given_on
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
    ) THEN
        RAISE EXCEPTION 'A subject keeps its accession, animal and the copy taken at receipt.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' AND current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'A subject is added only at READ COMMITTED isolation: its accession''s '
            'owner is read under lock as it stands, which a stricter isolation would read from an '
            'older snapshot.' USING ERRCODE = 'check_violation';
    END IF;
    -- The accession as it stands, held until this transaction ends: a correction of its owner
    -- waits for this subject, and a subject added while a correction is under way waits for it
    -- and reads the corrected owner.
    SELECT submitter_id, owner_id, status INTO holder
    FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    IF holder.status = 'cancelled' THEN
        RAISE EXCEPTION 'A cancelled accession is kept as it was cancelled.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.animal_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM animals_animal a
        WHERE a.id = NEW.animal_id
          AND (a.client_id = holder.submitter_id OR a.client_id = holder.owner_id)
    ) THEN
        RAISE EXCEPTION 'An accession''s animals are the submitter''s or the owner''s.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' AND NEW.animal_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM animals_animal WHERE id = NEW.animal_id AND species_id = NEW.species_id
    ) THEN
        RAISE EXCEPTION 'A subject copies its animal''s species.'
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

CREATE FUNCTION accessions_id_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id THEN
        RAISE EXCEPTION 'A row keeps its id.' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_settings_id_is_fixed
    BEFORE UPDATE OF id ON accessions_accessionsettings
    FOR EACH ROW EXECUTE FUNCTION accessions_id_is_fixed();
CREATE TRIGGER accessions_counter_id_is_fixed
    BEFORE UPDATE OF id ON accessions_accessioncounter
    FOR EACH ROW EXECUTE FUNCTION accessions_id_is_fixed();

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
DROP TRIGGER IF EXISTS accessions_counter_id_is_fixed ON accessions_accessioncounter;
DROP TRIGGER IF EXISTS accessions_settings_id_is_fixed ON accessions_accessionsettings;
DROP FUNCTION IF EXISTS accessions_id_is_fixed();
DROP TRIGGER IF EXISTS accessions_subject_rules ON accessions_subject;
DROP FUNCTION IF EXISTS accessions_subject_rules();
DROP TRIGGER IF EXISTS accessions_accession_rules ON accessions_accession;
DROP FUNCTION IF EXISTS accessions_accession_rules();
"""

# Refuse reversing while anything of the app is kept: first hold every table of the app (a writer
# under way finishes first, and none starts), then look. Plain SQL, self-contained.
GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_accession)
        OR EXISTS (SELECT 1 FROM accessions_subject)
        OR EXISTS (SELECT 1 FROM accessions_accessionsettings)
        OR EXISTS (SELECT 1 FROM accessions_accessioncounter)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'accessions.%')
    THEN
        RAISE EXCEPTION 'Accession records or their history exist: this migration is not '
            'reversed while they are kept. Nothing of the accessions app was changed; a migration '
            'of another app unapplied before this refusal is applied again by running '
            '"manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0001_accessions_and_subjects"),
        ("animals", "0004_animal_database_rules"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(COUNTER_CREATE, COUNTER_DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
