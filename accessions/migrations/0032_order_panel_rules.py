"""The database rules of an order's panel.

An order keeps the panel revision it was ordered from: once saved it never changes, neither to
another revision nor to none nor from none to one (a test ordered on its own is not later
attributed to a panel). An order that names a panel revision orders one of the tests that revision
lists. A panel revision never changes (catalog 0008), so the check reads it without a lock.

Reversing it is refused while any order names a panel revision (GUARD, as for 0031): those are
the orders these rules keep.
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
    -- Wait for any transaction writing orders, then look at what it committed: the migration's
    -- transaction keeps the lock, so no order from a panel is written before the column or its
    -- rule goes.
    LOCK TABLE accessions_orderedtest IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM accessions_orderedtest WHERE panel_revision_id IS NOT NULL) THEN
        RAISE EXCEPTION 'Orders placed from a panel exist: this migration is not reversed while '
            'they are kept, since each would lose the panel it came from. Nothing of the '
            'accessions app was changed; a migration of another app unapplied before this '
            'refusal is applied again by running "manage.py migrate".'
            USING ERRCODE = 'check_violation';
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
