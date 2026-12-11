"""The database rules of an order's panel.

An order keeps the panel revision it was ordered from: once saved it never changes, neither to
another revision nor to none nor from none to one (a test ordered on its own is not later
attributed to a panel). An order that names a panel revision orders one of the tests that revision
lists. A panel revision never changes (catalog 0008), so the check reads it without a lock.

Reversing it is refused while any accessions record or its history exists (GUARD, the app's
check, as for 0030 and 0031).
"""

from django.db import migrations

FUNCTIONS = """
CREATE FUNCTION accessions_orderedtest_panel_rules() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.panel_revision_id IS DISTINCT FROM OLD.panel_revision_id THEN
            RAISE EXCEPTION 'An order keeps the panel it was ordered from.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.panel_revision_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM catalog_panelrevision revision,
            jsonb_array_elements(revision.content -> 'tests') listed
        WHERE revision.id = NEW.panel_revision_id
            AND (listed ->> 'id')::bigint = NEW.test_id
    ) THEN
        RAISE EXCEPTION 'An order from a panel orders one of the tests the panel lists.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER accessions_orderedtest_panel_rules
    BEFORE INSERT OR UPDATE OF panel_revision_id ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION accessions_orderedtest_panel_rules();
"""
DROP = """
DROP TRIGGER IF EXISTS accessions_orderedtest_panel_rules ON accessions_orderedtest;
DROP FUNCTION IF EXISTS accessions_orderedtest_panel_rules();
"""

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
    dependencies = [("accessions", "0031_order_panel")]

    operations = [
        migrations.RunSQL(FUNCTIONS, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
