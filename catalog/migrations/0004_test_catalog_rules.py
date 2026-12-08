"""The database rules of the test catalog.

As for sections, specimen types and units (0002, whose two functions these triggers reuse): a
test's, a component's, a choice list's and a choice value's code never changes once saved, and none
of them is ever deleted. A component also stays with its test and keeps its result kind and choice
list, and a choice value stays in its list, so a result or an interval that points at one keeps
meaning the same line in every revision of its test.

A test's, a component's, a choice list's and a choice value's id never changes either (the same
function as 0002's), so its audit events and the records that point at it keep naming it. A test
revision is append-only: once written it is never changed or deleted, so an order or a result made
against it reads what it was made against. A test's current revision is one of its own and never
goes back to an earlier one, or to none; and when a transaction commits, every test it touched
points at its newest revision (a deferred constraint trigger, checked at commit, so the service may
write the revision and then the pointer).

Unapplying this migration, or 0003, is refused while any row of the test catalog's tables or any
audit event of a test, component, choice list or value exists (REFUSE_WHILE_KEPT): the tables would
go but the history would stay, and tables made again number their rows from 1. An empty database
unapplies cleanly.

catalog.lab_tests and catalog.choice_lists refuse these changes earlier, with a message; the
database refuses them whatever path makes the change (a save, queryset.update, raw SQL). reset_demo,
and the test runner's flush, empty the tables with TRUNCATE, which fires no trigger.
"""

from django.db import migrations

TABLES = (
    "catalog_test",
    "catalog_test_species",
    "catalog_test_specimen_types",
    "catalog_testrevision",
    "catalog_component",
    "catalog_choicelist",
    "catalog_choicevalue",
)
OBJECT_TYPES = ("catalog.test", "catalog.component", "catalog.choicelist", "catalog.choicevalue")


def refuse_while_kept(migration):
    """A DO block that refuses to unapply `migration` while the test catalog holds any row or any
    audit event of one. Written out as SQL text here, and copied into 0003, so neither migration
    reads application code."""
    rows = "\n        OR ".join(f"EXISTS (SELECT 1 FROM {table})" for table in TABLES)
    kinds = ", ".join(f"'{kind}'" for kind in OBJECT_TYPES)
    tables = ", ".join(TABLES)
    return f"""
DO $$
BEGIN
    -- Wait for any transaction writing to these tables, then count what it committed: without
    -- the lock, a test or list added in a transaction still open would not be seen here, the
    -- triggers would be dropped once it ends, and its committed record would be left without its
    -- rules. (Its audit event is written in the same transaction as its row, so holding these
    -- tables holds it too.) The migration's transaction keeps the lock until it ends, so nothing
    -- is written between this check and the drop.
    LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE;
    IF {rows}
        OR EXISTS (SELECT 1 FROM core_auditevent WHERE object_type IN ({kinds}))
    THEN
        RAISE EXCEPTION '{migration} cannot be unapplied: the database holds tests, components, '
            'choice lists or values, or the recorded history of one. Dropping them would keep '
            'that history and attach it to new records with the same ids. Run '
            '"manage.py migrate catalog" to apply the catalog migrations again.'
            USING ERRCODE = 'object_in_use';
    END IF;
END
$$;
"""


KEPT = (
    ("catalog_test", "test"),
    ("catalog_component", "component"),
    ("catalog_choicelist", "choice list"),
    ("catalog_choicevalue", "choice value"),
)

FUNCTIONS = """
CREATE FUNCTION catalog_component_bindings_are_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.test_id IS DISTINCT FROM OLD.test_id THEN
        RAISE EXCEPTION 'A component stays with the test it was added to.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind IS DISTINCT FROM OLD.kind THEN
        RAISE EXCEPTION 'A component''s result kind never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.choice_list_id IS DISTINCT FROM OLD.choice_list_id THEN
        RAISE EXCEPTION 'A component''s choice list never changes once saved.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_choicevalue_list_is_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.choice_list_id IS DISTINCT FROM OLD.choice_list_id THEN
        RAISE EXCEPTION 'A choice value stays in the list it was added to.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_testrevision_is_kept() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A test revision never changes and is never deleted.'
        USING ERRCODE = 'check_violation';
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_test_points_at_newest() RETURNS trigger AS $$
DECLARE
    the_test bigint;
    pointer bigint;
    newest bigint;
BEGIN
    IF TG_TABLE_NAME = 'catalog_test' THEN
        the_test := NEW.id;
    ELSE
        the_test := NEW.test_id;
    END IF;
    SELECT current_revision_id INTO pointer FROM catalog_test WHERE id = the_test;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    SELECT id INTO newest FROM catalog_testrevision
        WHERE test_id = the_test ORDER BY number DESC LIMIT 1;
    IF pointer IS DISTINCT FROM newest THEN
        RAISE EXCEPTION 'A test''s current revision is its newest revision.'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE FUNCTION catalog_test_current_revision() RETURNS trigger AS $$
DECLARE
    revision_test bigint;
    revision_number integer;
    previous_number integer;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.current_revision_id IS NOT DISTINCT FROM OLD.current_revision_id
    THEN
        RETURN NEW;
    END IF;
    IF NEW.current_revision_id IS NULL THEN
        IF TG_OP = 'UPDATE' THEN
            RAISE EXCEPTION 'A test keeps a current revision once it has one.'
                USING ERRCODE = 'check_violation';
        END IF;
        RETURN NEW;
    END IF;
    SELECT test_id, number INTO revision_test, revision_number
        FROM catalog_testrevision WHERE id = NEW.current_revision_id;
    IF revision_test IS DISTINCT FROM NEW.id THEN
        RAISE EXCEPTION 'A test''s current revision is one of its own revisions.'
            USING ERRCODE = 'check_violation';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.current_revision_id IS NOT NULL THEN
        SELECT number INTO previous_number
            FROM catalog_testrevision WHERE id = OLD.current_revision_id;
        IF revision_number <= previous_number THEN
            RAISE EXCEPTION 'A test''s current revision never goes back to an earlier one.'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""
TRIGGERS = (
    "".join(
        f"""
CREATE TRIGGER {table}_identity_is_fixed
    BEFORE UPDATE OF id, code ON {table}
    FOR EACH ROW EXECUTE FUNCTION catalog_identity_is_fixed('{kind}');
CREATE TRIGGER {table}_is_kept
    BEFORE DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION catalog_record_is_kept('{kind}');
"""
        for table, kind in KEPT
    )
    + """
CREATE TRIGGER catalog_component_bindings_are_fixed
    BEFORE UPDATE OF test_id, kind, choice_list_id ON catalog_component
    FOR EACH ROW EXECUTE FUNCTION catalog_component_bindings_are_fixed();
CREATE TRIGGER catalog_choicevalue_list_is_fixed
    BEFORE UPDATE OF choice_list_id ON catalog_choicevalue
    FOR EACH ROW EXECUTE FUNCTION catalog_choicevalue_list_is_fixed();
CREATE TRIGGER catalog_testrevision_is_kept
    BEFORE UPDATE OR DELETE ON catalog_testrevision
    FOR EACH ROW EXECUTE FUNCTION catalog_testrevision_is_kept();
CREATE TRIGGER catalog_test_current_revision
    BEFORE INSERT OR UPDATE OF current_revision_id ON catalog_test
    FOR EACH ROW EXECUTE FUNCTION catalog_test_current_revision();
CREATE CONSTRAINT TRIGGER catalog_test_points_at_newest
    AFTER INSERT OR UPDATE OF current_revision_id ON catalog_test
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION catalog_test_points_at_newest();
CREATE CONSTRAINT TRIGGER catalog_testrevision_points_at_newest
    AFTER INSERT ON catalog_testrevision
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION catalog_test_points_at_newest();
"""
)
DROP = (
    """
DROP TRIGGER IF EXISTS catalog_testrevision_points_at_newest ON catalog_testrevision;
DROP TRIGGER IF EXISTS catalog_test_points_at_newest ON catalog_test;
DROP TRIGGER IF EXISTS catalog_test_current_revision ON catalog_test;
DROP TRIGGER IF EXISTS catalog_testrevision_is_kept ON catalog_testrevision;
DROP TRIGGER IF EXISTS catalog_choicevalue_list_is_fixed ON catalog_choicevalue;
DROP TRIGGER IF EXISTS catalog_component_bindings_are_fixed ON catalog_component;
"""
    + "".join(
        f"""
DROP TRIGGER IF EXISTS {table}_is_kept ON {table};
DROP TRIGGER IF EXISTS {table}_identity_is_fixed ON {table};
"""
        for table, kind in KEPT
    )
    + """
DROP FUNCTION IF EXISTS catalog_test_current_revision();
DROP FUNCTION IF EXISTS catalog_test_points_at_newest();
DROP FUNCTION IF EXISTS catalog_testrevision_is_kept();
DROP FUNCTION IF EXISTS catalog_choicevalue_list_is_fixed();
DROP FUNCTION IF EXISTS catalog_component_bindings_are_fixed();
"""
)


# Plain SQL on purpose, as in 0001: nothing here depends on application code that may change later.
# The last operation, so on the reverse it runs first, before any trigger is dropped.
REFUSE_WHILE_KEPT = refuse_while_kept("catalog.0004_test_catalog_rules")


class Migration(migrations.Migration):
    dependencies = [("catalog", "0003_test_catalog")]

    operations = [
        migrations.RunSQL(FUNCTIONS + TRIGGERS, DROP),
        migrations.RunSQL(migrations.RunSQL.noop, REFUSE_WHILE_KEPT),
    ]
