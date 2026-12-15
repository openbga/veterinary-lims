"""The database rules of panels.

As for tests (0004, whose two shared functions from 0002 these triggers reuse): a panel's id and
code never change once saved, and a panel is never deleted, so its audit events and the orders
that name one of its revisions keep naming it. A panel revision is append-only: once written it is
never changed or deleted, so an order placed from a panel shows the panel as it stood then. A
panel's current revision is one of its own and never goes back to an earlier one, or to none; and
when a transaction commits, every panel it touched points at its newest revision (a deferred
constraint trigger, checked at commit, so the service may write the revision and then the
pointer).

Which tests a panel orders and which species it is offered for change with the panel (rows of its
two lists are replaced on a change, as a test's species are): what an order kept is its revision.
That a newly chosen test or species is active is the service's rule (catalog.panels), not the
database's.

Unapplying this migration is refused while any panel or its history exists (REFUSE_WHILE_KEPT,
the same check as 0007's). An empty database unapplies cleanly. reset_demo and the test runner's
flush empty the tables with TRUNCATE, which fires no trigger.
"""

from django.db import migrations

FUNCTIONS = """
CREATE FUNCTION catalog_panelrevision_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A panel revision never changes and is never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_panel_points_at_newest() RETURNS trigger AS $$
DECLARE
    the_panel bigint;
    pointer bigint;
    newest bigint;
BEGIN
    IF TG_TABLE_NAME = 'catalog_panel' THEN
        the_panel := NEW.id;
    ELSE
        the_panel := NEW.panel_id;
    END IF;
    SELECT current_revision_id INTO pointer FROM catalog_panel WHERE id = the_panel;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT id INTO newest FROM catalog_panelrevision
        WHERE panel_id = the_panel ORDER BY number DESC LIMIT 1;
    IF pointer IS DISTINCT FROM newest THEN
        RAISE EXCEPTION 'A panel''s current revision is its newest revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_panel_current_revision() RETURNS trigger AS $$
DECLARE
    revision_panel bigint;
    revision_number integer;
    previous_number integer;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.current_revision_id IS NOT DISTINCT FROM OLD.current_revision_id
    THEN
        RETURN NEW;
    END IF;
    IF NEW.current_revision_id IS NULL THEN
        IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION 'A panel keeps a current revision once it has one.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT panel_id, number INTO revision_panel, revision_number
        FROM catalog_panelrevision WHERE id = NEW.current_revision_id;
    IF revision_panel IS DISTINCT FROM NEW.id THEN
        RAISE EXCEPTION 'A panel''s current revision is one of its own revisions.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.current_revision_id IS NOT NULL THEN
        SELECT number INTO previous_number
            FROM catalog_panelrevision WHERE id = OLD.current_revision_id;
        IF revision_number <= previous_number THEN
            RAISE EXCEPTION 'A panel''s current revision never goes back to an earlier one.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
TRIGGERS = """
CREATE TRIGGER catalog_panel_identity_is_fixed
    BEFORE UPDATE OF id, code ON catalog_panel
    FOR EACH ROW EXECUTE FUNCTION catalog_identity_is_fixed('panel');
CREATE TRIGGER catalog_panel_is_kept
    BEFORE DELETE ON catalog_panel
    FOR EACH ROW EXECUTE FUNCTION catalog_record_is_kept('panel');
CREATE TRIGGER catalog_panelrevision_is_kept
    BEFORE UPDATE OR DELETE ON catalog_panelrevision
    FOR EACH ROW EXECUTE FUNCTION catalog_panelrevision_is_kept();
CREATE TRIGGER catalog_panel_current_revision
    BEFORE INSERT OR UPDATE OF current_revision_id ON catalog_panel
    FOR EACH ROW EXECUTE FUNCTION catalog_panel_current_revision();
CREATE CONSTRAINT TRIGGER catalog_panel_points_at_newest
    AFTER INSERT OR UPDATE OF current_revision_id ON catalog_panel
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION catalog_panel_points_at_newest();
CREATE CONSTRAINT TRIGGER catalog_panelrevision_points_at_newest
    AFTER INSERT ON catalog_panelrevision
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION catalog_panel_points_at_newest();
"""
DROP = """
DROP TRIGGER IF EXISTS catalog_panelrevision_points_at_newest ON catalog_panelrevision;
DROP TRIGGER IF EXISTS catalog_panel_points_at_newest ON catalog_panel;
DROP TRIGGER IF EXISTS catalog_panel_current_revision ON catalog_panel;
DROP TRIGGER IF EXISTS catalog_panelrevision_is_kept ON catalog_panelrevision;
DROP TRIGGER IF EXISTS catalog_panel_is_kept ON catalog_panel;
DROP TRIGGER IF EXISTS catalog_panel_identity_is_fixed ON catalog_panel;
DROP FUNCTION IF EXISTS catalog_panel_current_revision();
DROP FUNCTION IF EXISTS catalog_panel_points_at_newest();
DROP FUNCTION IF EXISTS catalog_panelrevision_is_kept();
"""

# Plain SQL, self-contained, the last operation (so on the reverse it runs first).
REFUSE_WHILE_KEPT = """
DO $$
BEGIN
    LOCK TABLE catalog_panel, catalog_panel_tests, catalog_panel_species, catalog_panelrevision
        IN ACCESS EXCLUSIVE MODE;
    IF EXISTS (SELECT 1 FROM catalog_panel)
        OR EXISTS (SELECT 1 FROM catalog_panel_tests)
        OR EXISTS (SELECT 1 FROM catalog_panel_species)
        OR EXISTS (SELECT 1 FROM catalog_panelrevision)
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type = 'catalog.panel')
    THEN
        RAISE EXCEPTION 'catalog.0008_panel_rules cannot be unapplied: the database holds panels '
            'or the recorded history of one. Run "manage.py migrate catalog" to apply the catalog '
            'migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""


class Migration(migrations.Migration):
    dependencies = [("catalog", "0007_panels")]

    operations = [
        migrations.RunSQL(FUNCTIONS + TRIGGERS, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
