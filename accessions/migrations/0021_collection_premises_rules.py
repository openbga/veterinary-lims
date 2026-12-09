"""The database rule of an accession's collection premises.

When an accession is received with a collection premises, or its collection premises is changed,
the premises is a site of kind premises of the submitting or the owner organization. When its
owner organization is changed, the collection premises it keeps is still the submitter's or the
new owner's. The site is read under a row lock held until the transaction ends (FOR SHARE): a
change of the site's kind or organization waits for the accession, and an accession saved while
such a change is under way waits for it and reads the site as it left it. The check decides from
that read, so it refuses at an isolation stricter than READ COMMITTED, as accessions.services does.

A site an accession names, as its submitting site or its collection premises, is not moved to
another organization (accessions_named_site_stays, on the sites table): the rule that it belongs
to the accession's organizations holds when the site is written later too. The accession's rule
reads the site FOR SHARE (the submitting site as well as the collection premises), so a move of
the site waits for an accession being written. A collection-premises writer waits for a concurrent
move and checks the committed site. For a submitting site moving into scope, the earlier 0002
rule sees the prior organization and refuses immediately (23514). The writer can retry after the
move commits. The 0021 rules refuse at an isolation stricter than READ COMMITTED.

Installing the rule first holds both tables against writers and checks the accessions already
stored (written at migration 0020, before the rule existed): when one names a site outside its
organizations, the migration stops with a message naming those accessions.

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

# Before the rule is installed: hold both tables against writers (readers and FOR SHARE locks go
# on), until the migration's transaction ends, then check what is stored. Plain SQL,
# self-contained.
CHECK_STORED = """
DO $$
DECLARE
    named text;
BEGIN
    LOCK TABLE accessions_accession IN SHARE ROW EXCLUSIVE MODE;
    LOCK TABLE clients_clientsite IN SHARE ROW EXCLUSIVE MODE;
    SELECT string_agg(number, ', ' ORDER BY number) INTO named FROM (
        SELECT accession.number FROM accessions_accession accession
        LEFT JOIN clients_clientsite premises ON premises.id = accession.collection_premises_id
        LEFT JOIN clients_clientsite site ON site.id = accession.submitter_site_id
        WHERE (accession.collection_premises_id IS NOT NULL
               AND premises.client_id IS DISTINCT FROM accession.submitter_id
               AND premises.client_id IS DISTINCT FROM accession.owner_id)
           OR (accession.submitter_site_id IS NOT NULL
               AND site.client_id IS DISTINCT FROM accession.submitter_id)
        ORDER BY accession.number
        LIMIT 20
    ) outside;
    IF named IS NOT NULL THEN
        RAISE EXCEPTION 'These accessions name a submitting site or a collection premises that is '
            'not a site of their organizations: %. Correct them (Correct details), then run '
            '"manage.py migrate" again.', named USING ERRCODE = 'check_violation';
    END IF;
END;
$$;
"""

CREATE = """
CREATE FUNCTION accessions_collection_premises_rules() RETURNS trigger AS $$
DECLARE
    place record;
BEGIN
    IF TG_OP = 'UPDATE'
        AND NEW.collection_premises_id IS NOT DISTINCT FROM OLD.collection_premises_id
        AND NEW.submitter_site_id IS NOT DISTINCT FROM OLD.submitter_site_id
        AND NEW.owner_id IS NOT DISTINCT FROM OLD.owner_id
        AND NEW.submitter_id IS NOT DISTINCT FROM OLD.submitter_id THEN
        RETURN NEW;
    END IF;
    IF NEW.collection_premises_id IS NULL AND NEW.submitter_site_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'An accession''s collection premises is checked only at READ COMMITTED '
            'isolation: the site is read under lock as it stands, which a stricter isolation would '
            'read from an older snapshot.' USING ERRCODE = 'check_violation';
    END IF;
    -- The submitting site under the same lock (migration 0002 checks it without one): a move of
    -- the site to another organization under way is waited for, and its result seen.
    IF NEW.submitter_site_id IS NOT NULL THEN
        SELECT client_id INTO place
        FROM clients_clientsite WHERE id = NEW.submitter_site_id FOR SHARE;
        IF place.client_id IS DISTINCT FROM NEW.submitter_id THEN
            RAISE EXCEPTION 'The site is a site of the submitting organization.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    IF NEW.collection_premises_id IS NULL THEN
        RETURN NEW;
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

CREATE FUNCTION accessions_named_site_stays() RETURNS trigger AS $$
BEGIN
    IF NEW.client_id IS NOT DISTINCT FROM OLD.client_id THEN
        RETURN NEW;
    END IF;
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'A site''s organization is changed only at READ COMMITTED isolation: the '
            'accessions that name it are read as they stand, which a stricter isolation would '
            'read from an older snapshot.' USING ERRCODE = 'check_violation';
    END IF;
    -- The site's row is locked by this update: an accession that held it FOR SHARE has
    -- committed, and is seen here.
    IF EXISTS (
        SELECT 1 FROM accessions_accession
        WHERE submitter_site_id = NEW.id OR collection_premises_id = NEW.id
    ) THEN
        RAISE EXCEPTION 'An accession names this site: it stays a site of its organization.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_named_site_stays
    BEFORE UPDATE OF client_id ON clients_clientsite
    FOR EACH ROW EXECUTE FUNCTION accessions_named_site_stays();
"""
DROP = """
DROP TRIGGER IF EXISTS accessions_named_site_stays ON clients_clientsite;
DROP FUNCTION IF EXISTS accessions_named_site_stays();
DROP TRIGGER IF EXISTS accessions_collection_premises_rules ON accessions_accession;
DROP FUNCTION IF EXISTS accessions_collection_premises_rules();
"""

# Refuse reversing while any record of the accessions app is kept: first hold every table of the
# app (a writer under way finishes first, and none starts), then look. Plain SQL, self-contained.
GUARD = """
DO $$
BEGIN
    LOCK TABLE accessions_accession, accessions_subject, accessions_accessionsettings,
        accessions_accessioncounter, accessions_rejectionreason, accessions_specimen,
        accessions_orderedtest
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_accession)
        OR EXISTS (SELECT 1 FROM accessions_subject)
        OR EXISTS (SELECT 1 FROM accessions_accessionsettings)
        OR EXISTS (SELECT 1 FROM accessions_accessioncounter)
        OR EXISTS (SELECT 1 FROM accessions_rejectionreason)
        OR EXISTS (SELECT 1 FROM accessions_specimen)
        OR EXISTS (SELECT 1 FROM accessions_orderedtest)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type LIKE 'accessions.%')
    THEN
        RAISE EXCEPTION 'Accession records or their history exist (accessions, their animals, '
            'specimens, ordered tests, rejection reasons, the numbering settings or counter): '
            'this migration is not reversed while they are kept. Nothing of the accessions app '
            'was changed; a migration of another app unapplied before this refusal is applied '
            'again by running "manage.py migrate".' USING ERRCODE = 'check_violation';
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
        migrations.RunSQL(CHECK_STORED, migrations.RunSQL.noop),
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
