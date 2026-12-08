"""The database rules of specimens and rejection reasons.

A specimen keeps its id, accession, place, identifier and who recorded it and when, for good. Its
identifier is its accession's number, a hyphen and its place (accessions.numbering
.format_specimen_code), and a new specimen takes a place after every place already given on its
accession, so with no deletion a place is never given twice. Its animal is one of its accession's.
A cancelled accession takes no specimen and its specimens are not changed: the check reads the
accession under a row lock, so a cancellation and a new or changed specimen cannot both commit
unseen by the other. These checks decide from reads, so they refuse at an isolation stricter than
READ COMMITTED, as accessions.specimens does. A rejection reason keeps its id and code. Neither is
ever deleted.

Whether a newly chosen type or reason is active, and that a decided specimen is not put back to
pending, are the services' rules, checked under lock; the database holds identity and consistency.
accessions.specimens refuses these changes earlier, with a message; the database refuses them
whatever path makes the change (a save, queryset.update, raw SQL). reset_demo, and the test
runner's flush, empty the tables with TRUNCATE, which fires no trigger.

Reversing this migration (dropping the rules) is refused while any record of the accessions app
(an accession, its animals, the numbering settings or counter, a specimen, a rejection reason) or
any audit event of one exists (GUARD, the last operation, so the first run on the way down), so the
app is never left part-way down.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION accessions_specimen_rules() RETURNS trigger AS $$
DECLARE
    holder record;
    last_place integer;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Specimens are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND (
        NEW.id IS DISTINCT FROM OLD.id
        OR NEW.accession_id IS DISTINCT FROM OLD.accession_id
        OR NEW.sequence IS DISTINCT FROM OLD.sequence
        OR NEW.code IS DISTINCT FROM OLD.code
        OR NEW.created_at IS DISTINCT FROM OLD.created_at
        OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
    ) THEN
        RAISE EXCEPTION 'A specimen keeps its accession, place, identifier and who recorded it.'
            USING ERRCODE = 'check_violation';
    END IF;
    -- The accession as it stands, held until this transaction ends: a cancellation waits for
    -- this specimen, and a specimen saved while a cancellation is under way waits for it and
    -- reads the accession cancelled.
    SELECT number, status INTO holder
    FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    IF holder.status = 'cancelled' THEN
        RAISE EXCEPTION 'A cancelled accession takes no specimen, and its specimens are kept as '
            'they were.' USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM accessions_subject
        WHERE id = NEW.subject_id AND accession_id = NEW.accession_id
    ) THEN
        RAISE EXCEPTION 'A specimen is of one of its accession''s animals.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.code IS DISTINCT FROM holder.number || '-' || NEW.sequence::text THEN
            RAISE EXCEPTION 'A specimen identifier is its accession''s number, a hyphen and its '
                'place.' USING ERRCODE = 'check_violation';
        END IF;
        SELECT max(sequence) INTO last_place
        FROM accessions_specimen WHERE accession_id = NEW.accession_id;
        IF last_place IS NOT NULL AND NEW.sequence <= last_place THEN
            RAISE EXCEPTION 'A specimen takes a place after every place given on its accession.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_specimen_rules
    BEFORE INSERT OR UPDATE ON accessions_specimen
    FOR EACH ROW EXECUTE FUNCTION accessions_specimen_rules();

CREATE FUNCTION accessions_rejectionreason_rules() RETURNS trigger AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.code IS DISTINCT FROM OLD.code THEN
        RAISE EXCEPTION 'A rejection reason keeps its id and code.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_rejectionreason_rules
    BEFORE UPDATE ON accessions_rejectionreason
    FOR EACH ROW EXECUTE FUNCTION accessions_rejectionreason_rules();

CREATE FUNCTION accessions_specimen_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Specimens and rejection reasons are kept, never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_specimen_is_kept
    BEFORE DELETE ON accessions_specimen
    FOR EACH ROW EXECUTE FUNCTION accessions_specimen_is_kept();
CREATE TRIGGER accessions_rejectionreason_is_kept
    BEFORE DELETE ON accessions_rejectionreason
    FOR EACH ROW EXECUTE FUNCTION accessions_specimen_is_kept();
"""
DROP = """
DROP TRIGGER IF EXISTS accessions_rejectionreason_is_kept ON accessions_rejectionreason;
DROP TRIGGER IF EXISTS accessions_specimen_is_kept ON accessions_specimen;
DROP FUNCTION IF EXISTS accessions_specimen_is_kept();
DROP TRIGGER IF EXISTS accessions_rejectionreason_rules ON accessions_rejectionreason;
DROP FUNCTION IF EXISTS accessions_rejectionreason_rules();
DROP TRIGGER IF EXISTS accessions_specimen_rules ON accessions_specimen;
DROP FUNCTION IF EXISTS accessions_specimen_rules();
"""

# Refuse the reverse while any record of the accessions app is kept, not only this migration's own:
# the app is never left part-way down (0002's guard refuses the same, later). First hold every
# table of the app, in the order its writers take them (a writer under way finishes first, and
# none starts), then look. Plain SQL, self-contained; the last operation, so the first run on the
# way down.
GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter, accessions_rejectionreason, accessions_specimen
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_accession)
        OR EXISTS (SELECT 1 FROM accessions_subject)
        OR EXISTS (SELECT 1 FROM accessions_accessionsettings)
        OR EXISTS (SELECT 1 FROM accessions_accessioncounter)
        OR EXISTS (SELECT 1 FROM accessions_rejectionreason)
        OR EXISTS (SELECT 1 FROM accessions_specimen)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'accessions.%')
    THEN
        RAISE EXCEPTION 'Accession records or their history exist (accessions, their animals, '
            'specimens, rejection reasons, the numbering settings or counter): this migration is '
            'not reversed while they are kept. Nothing of the accessions app was changed; a '
            'migration of another app unapplied before this refusal is applied again by running '
            '"manage.py migrate".' USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("accessions", "0003_specimens_and_rejection_reasons"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
