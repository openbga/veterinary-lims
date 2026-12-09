"""The database rule of an accession's collection premises.

When an accession is received with a collection premises, or its collection premises is changed,
the premises is a site of kind premises of the submitting or the owner organization. When its
owner organization is changed, the collection premises it keeps is still the submitter's or the
new owner's. The site is read under a row lock held until the transaction ends (FOR SHARE): a
change of the site's kind or organization waits for the accession, and an accession saved while
such a change is under way waits for it and reads the site as it left it. The check decides from
that read, so it refuses at an isolation stricter than READ COMMITTED, as accessions.services does.

A site later taken out of kind premises, or deactivated, stays the collection premises of the
accessions that name it, as an inactive site stays their submitting site: the rule applies when the
accession names it, and other changes to the accession (a correction of other details, a
cancellation) do not check it again. Whether a newly chosen premises is active is the services'
rule; the database holds consistency. Once the accession is cancelled nothing of it changes
(migration 0002).

Reversing this migration (dropping the rule) is refused while any record of the accessions app or
any audit event of one exists (GUARD, the last operation, so the first run on the way down).
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION accessions_collection_premises_rules() RETURNS trigger AS $$
DECLARE
    place record;
BEGIN
    IF NEW.collection_premises_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'UPDATE'
        AND NEW.collection_premises_id IS NOT DISTINCT FROM OLD.collection_premises_id
        AND NEW.owner_id IS NOT DISTINCT FROM OLD.owner_id
        AND NEW.submitter_id IS NOT DISTINCT FROM OLD.submitter_id THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'An accession''s collection premises is checked only at READ COMMITTED '
            'isolation: the site is read under lock as it stands, which a stricter isolation would '
            'read from an older snapshot.' USING ERRCODE = 'check_violation';
    END IF;
    SELECT client_id, kind INTO place
    FROM clients_clientsite WHERE id = NEW.collection_premises_id FOR SHARE;
    IF place.client_id IS NULL OR (
        place.client_id IS DISTINCT FROM NEW.submitter_id
        AND place.client_id IS DISTINCT FROM NEW.owner_id
    ) THEN
        RAISE EXCEPTION 'The collection premises is a site of the submitting or the owner '
            'organization.' USING ERRCODE = 'check_violation';
    END IF;
    IF (TG_OP = 'INSERT' OR NEW.collection_premises_id IS DISTINCT FROM OLD.collection_premises_id)
        AND place.kind <> 'premises' THEN
        RAISE EXCEPTION 'The collection premises is a site of kind premises.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_collection_premises_rules
    BEFORE INSERT OR UPDATE ON accessions_accession
    FOR EACH ROW EXECUTE FUNCTION accessions_collection_premises_rules();
"""
DROP = """
DROP TRIGGER IF EXISTS accessions_collection_premises_rules ON accessions_accession;
DROP FUNCTION IF EXISTS accessions_collection_premises_rules();
"""

# Refuse reversing while any record of the accessions app is kept: first hold every table of the
# app (a writer under way finishes first, and none starts), then look. Plain SQL, self-contained.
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
        ("accessions", "0020_accession_collection_premises"),
        ("clients", "0003_site_premises_numbers"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
