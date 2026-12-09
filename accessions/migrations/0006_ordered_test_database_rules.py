"""The database rules of ordered tests.

An order keeps its id, accession, specimen, test, the test revision it was made against, whether
and why it was ordered outside the catalog's rule, and who ordered it and when, for good. Its
specimen is one of its accession's, and its revision is one of its test's. A cancelled order is
kept as it was cancelled. An order that is not cancelled is on a specimen that may take tests
(accepted, or accepted with a deviation), and such a specimen is not rejected or put back to
undecided while it has one: each check reads the other row under a lock (the order reads the
specimen FOR SHARE; a change to the specimen holds its row), so an order and a rejection cannot
both commit unseen by the other. A cancelled accession takes no order and its orders are not
changed: the check reads the accession FOR SHARE. These checks decide from reads, so they refuse
at an isolation stricter than READ COMMITTED, as accessions.orders does. An order is never
deleted. A specimen has at most one order of a test that is not cancelled (the partial unique
index of migration 0005).

Whether the test applies to the animal's species and the specimen's type (and the reason when it
does not), whether it is active, and which status follows which, are the services' rules, checked
under lock; the database holds identity and consistency. accessions.orders refuses these changes
earlier, with a message; the database refuses them whatever path makes the change (a save,
queryset.update, raw SQL). reset_demo, and the test runner's flush, empty the tables with
TRUNCATE, which fires no trigger.

Reversing this migration (dropping the rules) is refused while any record of the accessions app
(an accession, its animals, the numbering settings or counter, a specimen, a rejection reason, an
order) or any audit event of one exists (GUARD, the last operation, so the first run on the way
down), so the app is never left part-way down.
"""

from django.db import migrations

CREATE = """
CREATE FUNCTION accessions_orderedtest_rules() RETURNS trigger AS $$
DECLARE
    holder record;
    held record;
BEGIN
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Orders are saved only at READ COMMITTED isolation.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.status = 'cancelled' THEN
            RAISE EXCEPTION 'A cancelled order is kept as it was cancelled.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF NEW.id IS DISTINCT FROM OLD.id
            OR NEW.accession_id IS DISTINCT FROM OLD.accession_id
            OR NEW.specimen_id IS DISTINCT FROM OLD.specimen_id
            OR NEW.test_id IS DISTINCT FROM OLD.test_id
            OR NEW.test_revision_id IS DISTINCT FROM OLD.test_revision_id
            OR NEW.outside_rule IS DISTINCT FROM OLD.outside_rule
            OR NEW.outside_reason IS DISTINCT FROM OLD.outside_reason
            OR NEW.ordered_at IS DISTINCT FROM OLD.ordered_at
            OR NEW.ordered_by_id IS DISTINCT FROM OLD.ordered_by_id
        THEN
            RAISE EXCEPTION 'An order keeps what was ordered, on which specimen, why it was '
                'ordered outside the catalog''s rule, and who ordered it and when.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    -- The accession as it stands, held until this transaction ends: a cancellation waits for
    -- this order, and an order saved while a cancellation is under way waits for it and reads
    -- the accession cancelled.
    SELECT status INTO holder
    FROM accessions_accession WHERE id = NEW.accession_id FOR SHARE;
    IF holder.status = 'cancelled' THEN
        RAISE EXCEPTION 'A cancelled accession takes no order, and its orders are kept as they '
            'were.' USING ERRCODE = 'check_violation';
    END IF;
    -- The specimen as it stands, held likewise: rejecting it waits for this order, and an order
    -- saved while a rejection is under way waits for it and reads the specimen rejected.
    SELECT accession_id, decision INTO held
    FROM accessions_specimen WHERE id = NEW.specimen_id FOR SHARE;
    IF held.accession_id IS DISTINCT FROM NEW.accession_id THEN
        RAISE EXCEPTION 'An order is on a specimen of its accession.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status <> 'cancelled' AND held.decision NOT IN ('accepted', 'deviation') THEN
        RAISE EXCEPTION 'Tests are ordered only on an accepted specimen.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM catalog_testrevision
        WHERE id = NEW.test_revision_id AND test_id = NEW.test_id
    ) THEN
        RAISE EXCEPTION 'An order keeps a revision of the test it orders.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_orderedtest_rules
    BEFORE INSERT OR UPDATE ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION accessions_orderedtest_rules();

CREATE FUNCTION accessions_orderedtest_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'Orders are kept, never deleted.' USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_orderedtest_is_kept
    BEFORE DELETE ON accessions_orderedtest
    FOR EACH ROW EXECUTE FUNCTION accessions_orderedtest_is_kept();

-- A specimen with an order that is not cancelled stays one that may take tests. The change holds
-- the specimen's row before this runs, so an order being saved (which holds it FOR SHARE) has
-- committed or waits, and the reading below sees it.
CREATE FUNCTION accessions_specimen_keeps_orders() RETURNS trigger AS $$
BEGIN
    IF NEW.decision NOT IN ('accepted', 'deviation') THEN
        IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted')
        THEN
            RAISE EXCEPTION 'Specimens are saved only at READ COMMITTED isolation.'
                USING ERRCODE = 'check_violation';
        END IF;
        IF EXISTS (
            SELECT 1 FROM accessions_orderedtest
            WHERE specimen_id = NEW.id AND status <> 'cancelled'
        ) THEN
            RAISE EXCEPTION 'Tests are ordered on this specimen: cancel them before rejecting '
                'it.' USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER accessions_specimen_keeps_orders
    BEFORE UPDATE ON accessions_specimen
    FOR EACH ROW EXECUTE FUNCTION accessions_specimen_keeps_orders();
"""
DROP = """
DROP TRIGGER IF EXISTS accessions_specimen_keeps_orders ON accessions_specimen;
DROP FUNCTION IF EXISTS accessions_specimen_keeps_orders();
DROP TRIGGER IF EXISTS accessions_orderedtest_is_kept ON accessions_orderedtest;
DROP FUNCTION IF EXISTS accessions_orderedtest_is_kept();
DROP TRIGGER IF EXISTS accessions_orderedtest_rules ON accessions_orderedtest;
DROP FUNCTION IF EXISTS accessions_orderedtest_rules();
"""

# Refuse the reverse while any record of the accessions app is kept, not only this migration's own:
# the app is never left part-way down (the guards of 0002, 0004 and 0005 refuse the same, later).
# First hold every table of the app, in the order its writers take them (a writer under way
# finishes first, and none starts), then look. Plain SQL, self-contained; the last operation, so the first run on
# the way down.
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
        ("accessions", "0005_ordered_tests"),
        ("catalog", "0004_test_catalog_rules"),
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunSQL(CREATE, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, GUARD),
    ]
